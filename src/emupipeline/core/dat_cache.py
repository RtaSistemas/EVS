"""
Cache do DAT em SQLite (EVS-WO-001, T10; decisão D6).

Substitui o cache em `pickle` ao lado do DAT. Carregar um pickle executa código:
quem pudesse escrever ao lado do DAT rodaria o que quisesse. Aqui só há dados.

- Arquivo: `<base_dir>/.cache/dat-cache.db` (não fica ao lado do DAT).
- Chave: SHA-256 do conteúdo **inteiro** do DAT. Mudou um byte no meio de um
  DAT grande → outro cache; mesmo conteúdo com outra data → mesmo cache.
- Guarda os jogos já lidos do XML (a parte lenta). Os índices de busca são
  montados de novo em memória (rápido).
- Esquema por `PRAGMA user_version`; um cache de esquema desconhecido é
  descartado e refeito, nunca vira erro.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing
from typing import TYPE_CHECKING, Any

from emupipeline.core.dat_parser import DatRom

if TYPE_CHECKING:
    from pathlib import Path

CACHE_SCHEMA = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dat (
    sha256          TEXT PRIMARY KEY,
    file_name       TEXT NOT NULL,
    header_version  TEXT NOT NULL,
    created         TEXT NOT NULL,
    games           INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS dat_game (
    dat_sha256   TEXT NOT NULL REFERENCES dat(sha256) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    parent       TEXT NOT NULL,
    description  TEXT NOT NULL,
    driver       TEXT NOT NULL,
    roms         TEXT NOT NULL,   -- JSON: lista de DatRom
    PRIMARY KEY (dat_sha256, name)
);
"""

_ROM_FIELDS = ("name", "size", "crc32", "sha1", "md5", "kind", "status", "merge")


def file_sha256(path: Path) -> str:
    """SHA-256 do conteúdo inteiro (blocos de 1 MB)."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _connect(db: Path) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db, timeout=30)
    conn.execute("PRAGMA foreign_keys = ON")
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version not in (0, CACHE_SCHEMA):
        # Esquema de outra versão do programa: o cache é só cache, refaz.
        conn.executescript("DROP TABLE IF EXISTS dat_game; DROP TABLE IF EXISTS dat;")
    conn.executescript(_SCHEMA)
    conn.execute(f"PRAGMA user_version = {CACHE_SCHEMA}")
    return conn


def load(db: Path, sha256: str) -> list[dict[str, Any]] | None:
    """Jogos do DAT com este SHA-256, ou None se não há cache."""
    if not db.exists():
        return None
    try:
        with closing(_connect(db)) as conn:
            if conn.execute("SELECT 1 FROM dat WHERE sha256 = ?", (sha256,)).fetchone() is None:
                return None
            rows = conn.execute(
                "SELECT name, parent, description, driver, roms FROM dat_game WHERE dat_sha256 = ?",
                (sha256,),
            ).fetchall()
    except sqlite3.Error:
        return None
    return [
        {
            "name": name,
            "parent": parent,
            "description": description,
            "driver": driver,
            "roms": tuple(DatRom(**r) for r in json.loads(roms)),
        }
        for name, parent, description, driver, roms in rows
    ]


def save(db: Path, sha256: str, *, file_name: str, header_version: str, games: list[Any]) -> None:
    """Grava (ou troca) o cache de um DAT. `games` são GameInfo."""
    with closing(_connect(db)) as conn, conn:
        conn.execute("DELETE FROM dat WHERE sha256 = ?", (sha256,))
        conn.execute(
            "INSERT INTO dat (sha256, file_name, header_version, created, games) "
            "VALUES (?, ?, ?, ?, ?)",
            (sha256, file_name, header_version, time.strftime("%Y-%m-%dT%H:%M:%S"), len(games)),
        )
        conn.executemany(
            "INSERT INTO dat_game (dat_sha256, name, parent, description, driver, roms) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    sha256,
                    g.name,
                    g.parent,
                    g.description,
                    g.driver,
                    json.dumps([{f: getattr(r, f) for f in _ROM_FIELDS} for r in g.roms]),
                )
                for g in games
            ],
        )
