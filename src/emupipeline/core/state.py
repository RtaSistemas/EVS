"""
Estado local da máquina em SQLite: `<base_dir>/.emupipeline/state.db` (decisão D6).

O que fica aqui é produzido pelo programa e vale só para esta máquina:

- `trash_dirs`: onde ficaram os originais de cada execução (uma pasta por pasta de arquivos);
- `dat_cache` / `dat_cache_game` (T10): índice do DAT, sem pickle.
- `image_facts` (WO-003 T8): medidas da triagem por conteúdo (SHA-256) e versão do ImageMagick.
- `produced` (WO-005 T2): o que cada step já produziu (core/done.py), para não refazer.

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
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

SCHEMA_VERSION = 3

_MIGRATIONS: dict[int, str] = {
    1: """
        CREATE TABLE trash_dirs (
            run_id     TEXT NOT NULL,
            trash_dir  TEXT NOT NULL,
            created    TEXT NOT NULL,
            PRIMARY KEY (run_id, trash_dir)
        );
    """,
    2: """
        CREATE TABLE image_facts (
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
        );
    """,
    3: """
        CREATE TABLE produced (
            step       TEXT NOT NULL,
            sha256     TEXT NOT NULL,
            settings   TEXT NOT NULL,
            PRIMARY KEY (step, sha256, settings)
        );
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
        conn.execute("PRAGMA journal_mode=WAL")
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

    Banco de esquema mais velho: devolve None (o que ele não tem, não foi feito); quem
    grava (`connect`) migra depois. Banco mais novo que o programa: `StateError`.
    """
    path = state_path(base_dir)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30)) as conn:
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if current > SCHEMA_VERSION:
            raise StateError(
                f"{path} foi criado por uma versão mais nova do EmuPipeline "
                f"(esquema {current}, este programa conhece até {SCHEMA_VERSION})."
            )
        yield conn if current == SCHEMA_VERSION else None


def _migrate(conn: sqlite3.Connection, path: Path) -> None:
    current = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if current > SCHEMA_VERSION:
        raise StateError(
            f"{path} foi criado por uma versão mais nova do EmuPipeline "
            f"(esquema {current}, este programa conhece até {SCHEMA_VERSION})."
        )
    for version in range(current + 1, SCHEMA_VERSION + 1):
        conn.executescript(_MIGRATIONS[version])
        conn.execute(f"PRAGMA user_version = {version}")
    conn.commit()
