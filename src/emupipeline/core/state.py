"""
Estado local da máquina em SQLite: `<base_dir>/.emupipeline/state.db` (decisão D6).

O que fica aqui é produzido pelo programa e vale só para esta máquina:

- `trash_dirs`: onde ficaram os originais de cada execução (uma pasta por pasta de arquivos);
- `dat_cache` / `dat_cache_game` (T10): índice do DAT, sem pickle.
- `image_measures` (WO-003 T8): medidas da triagem por conteúdo (SHA-256) e versão do ImageMagick.
- `produced` (WO-005 T2): o que cada step já produziu (core/done.py), para não refazer.
- `archives_ok`: zips de ROMs já lidos e bons (core/archives.py), para não ler de novo.

O que fica fora daqui, e por quê:

- a configuração (`settings.db`, core/settings.py): tem histórico próprio e vai de uma
  máquina para outra por `emupipeline config export/import` (D23).
- `catalog.db`: inventário de ROMs, feito para ser copiado entre máquinas.
- manifesto de cada pasta de originais (`manifest.jsonl`): fica no mesmo disco dos arquivos,
  para a restauração funcionar mesmo sem este banco.

Esquema versionado por `PRAGMA user_version`. Um banco mais novo que o código é
recusado (mesma política do catálogo).
"""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

SCHEMA_VERSION = 6
_PRODUCED_SINCE = 3  # versão que criou `produced`: dali em diante `peek` responde

_MIGRATIONS: dict[int, str] = {
    1: """
        CREATE TABLE IF NOT EXISTS trash_dirs (
            run_id     TEXT NOT NULL,
            trash_dir  TEXT NOT NULL,
            created    TEXT NOT NULL,
            PRIMARY KEY (run_id, trash_dir)
        )
    """,
    2: """
        CREATE TABLE IF NOT EXISTS image_facts (
            sha256     TEXT NOT NULL,
            magick     TEXT NOT NULL,
            format     TEXT NOT NULL,
            width      INTEGER NOT NULL,
            height     INTEGER NOT NULL,
            colors     INTEGER NOT NULL,
            mean       REAL NOT NULL,
            stddev     REAL NOT NULL,
            sharpness  REAL NOT NULL,
            dhash      TEXT NOT NULL,
            PRIMARY KEY (sha256, magick)
        )
    """,
    3: """
        CREATE TABLE IF NOT EXISTS produced (
            step       TEXT NOT NULL,
            sha256     TEXT NOT NULL,
            settings   TEXT NOT NULL,
            PRIMARY KEY (step, sha256, settings)
        )
    """,
    4: """
        CREATE TABLE IF NOT EXISTS archives_ok (
            path       TEXT PRIMARY KEY,
            size       INTEGER NOT NULL,
            mtime_ns   INTEGER NOT NULL
        )
    """,
    # Medidas novas da triagem; as antigas são só cache e são refeitas.
    5: "DROP TABLE IF EXISTS image_facts",
    6: """
        CREATE TABLE IF NOT EXISTS image_measures (
            sha256     TEXT NOT NULL,
            magick     TEXT NOT NULL,
            format     TEXT NOT NULL,
            width      INTEGER NOT NULL,
            height     INTEGER NOT NULL,
            colors     INTEGER NOT NULL,
            stddev     REAL NOT NULL,
            contrast   REAL NOT NULL,
            sharpness  REAL NOT NULL,
            hard_edges INTEGER NOT NULL,
            look       BLOB NOT NULL,
            PRIMARY KEY (sha256, magick)
        )
    """,
}

_lock = threading.Lock()


class StateError(RuntimeError):
    """O banco de estado não pode ser usado (ex.: versão mais nova que o código)."""


def state_path(base_dir: Path) -> Path:
    """Caminho do banco de estado desta máquina."""
    return Path(base_dir) / ".emupipeline" / "state.db"


@contextmanager
def connect(base_dir: Path) -> Iterator[sqlite3.Connection]:
    """Conexão curta, já migrada; commit ao sair sem erro. Thread-safe."""
    path = state_path(base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock, closing(sqlite3.connect(path, timeout=30)) as conn:
        _use_wal(conn)
        _migrate(conn, path)
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


@contextmanager
def peek(base_dir: Path) -> Iterator[sqlite3.Connection | None]:
    """
    Conexão só de leitura, sem migrar e sem a trava do processo (consultas rápidas).

    Banco de antes da tabela `produced`: devolve None (o que ele não tem, não foi feito);
    quem grava (`connect`) migra depois. Um banco que já a tem responde, mesmo sem as tabelas
    mais novas: "nada feito" faria o upscale ampliar de novo. Mais novo que o programa:
    `StateError`.
    """
    path = state_path(base_dir)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30)) as conn:
        yield conn if _version(conn, path) >= _PRODUCED_SINCE else None


@contextmanager
def read_only(base_dir: Path) -> Iterator[sqlite3.Connection]:
    """
    Conexão só de leitura em qualquer esquema conhecido: não migra nem liga o WAL.

    Para quem só lê o que já existe (auditar e simular não gravam nada). Banco mais
    novo que o programa: `StateError`. Quem lê confere se a tabela existe na versão.
    """
    path = state_path(base_dir)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30)) as conn:
        _version(conn, path)
        yield conn


def _use_wal(conn: sqlite3.Connection, *, wait_s: float = 30.0) -> None:
    """
    Liga o modo WAL (fica gravado no arquivo).

    Num banco novo aberto por vários processos ao mesmo tempo, a troca de modo
    responde "database is locked" sem esperar pelo timeout: tenta de novo até `wait_s`.
    """
    deadline = time.monotonic() + wait_s
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL").fetchall()
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def _migrate(conn: sqlite3.Connection, path: Path) -> None:
    """
    Leva o banco à versão do código, entre processos.

    A migração roda numa transação BEGIN IMMEDIATE (trava de escrita do SQLite) e
    relê user_version lá dentro: outro processo que migrou antes não faz esta
    conexão criar a tabela de novo. Erro no meio desfaz tudo.
    """
    if _version(conn, path) == SCHEMA_VERSION:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for version in range(_version(conn, path) + 1, SCHEMA_VERSION + 1):
            conn.execute(_MIGRATIONS[version])  # um comando só: executescript faria COMMIT
            conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _version(conn: sqlite3.Connection, path: Path) -> int:
    """user_version do banco; mais novo que o código levanta StateError."""
    # fetchall: o comando termina e não segura a leitura (o BEGIN IMMEDIATE daria BUSY).
    ((current,),) = conn.execute("PRAGMA user_version").fetchall()
    if current > SCHEMA_VERSION:
        raise StateError(
            f"{path} foi criado por uma versão mais nova do EmuPipeline "
            f"(esquema {current}, este programa conhece até {SCHEMA_VERSION})."
        )
    return int(current)
