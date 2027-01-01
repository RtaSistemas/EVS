"""
Cache of the DAT in SQLite (EVS-WO-001, T10; decision D6).

Replaces the `pickle` cache next to the DAT. A pickle runs code when it is loaded: a person who
could write next to the DAT could run anything. Here there is only data.

- File: `<base_dir>/.cache/dat-cache.db` (not next to the DAT).
- Key: SHA-256 of the **full** contents of the DAT. One changed byte in the middle of a large DAT →
  a different cache; the same contents with a different date → the same cache.
- It keeps the games that were read from the XML (the slow part). The search indexes are made again
  in memory (quick).
- Schema in `PRAGMA user_version`; a cache with an unknown schema is discarded and made again, and
  is never an error.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from typing import TYPE_CHECKING, Any

from emupipeline.core.dat_parser import DatRom

if TYPE_CHECKING:
    from pathlib import Path

CACHE_SCHEMA = 2  # 2: year, manufacturer, and BIOS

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
    roms         TEXT NOT NULL,   -- JSON: list of DatRom
    year         TEXT NOT NULL,
    manufacturer TEXT NOT NULL,
    is_bios      INTEGER NOT NULL,
    PRIMARY KEY (dat_sha256, name)
);
"""

_ROM_FIELDS = ("name", "size", "crc32", "sha1", "md5", "kind", "status", "merge")


def _connect(db: Path) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db, timeout=30)
    conn.execute("PRAGMA foreign_keys = ON")
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version not in (0, CACHE_SCHEMA):
        # Schema of a different version of the program: a cache is only a cache, make it again.
        conn.executescript("DROP TABLE IF EXISTS dat_game; DROP TABLE IF EXISTS dat;")
    conn.executescript(_SCHEMA)
    conn.execute(f"PRAGMA user_version = {CACHE_SCHEMA}")
    return conn


def load(db: Path, sha256: str) -> list[dict[str, Any]] | None:
    """Games of the DAT with this SHA-256, or None if there is no cache."""
    if not db.exists():
        return None
    try:
        with closing(_connect(db)) as conn:
            if conn.execute("SELECT 1 FROM dat WHERE sha256 = ?", (sha256,)).fetchone() is None:
                return None
            rows = conn.execute(
                # In the sequence of the write (the one of the XML): the sequence decides which game
                # wins a repeated title, and the cache gives the same result as the XML.
                "SELECT name, parent, description, driver, roms, year, manufacturer, is_bios "
                "FROM dat_game "
                "WHERE dat_sha256 = ? ORDER BY rowid",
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
            "year": year,
            "manufacturer": manufacturer,
            "is_bios": bool(is_bios),
        }
        for name, parent, description, driver, roms, year, manufacturer, is_bios in rows
    ]


def save(db: Path, sha256: str, *, file_name: str, header_version: str, games: list[Any]) -> None:
    """Write (or replace) the cache of a DAT. `games` are GameInfo."""
    with closing(_connect(db)) as conn, conn:
        conn.execute("DELETE FROM dat WHERE sha256 = ?", (sha256,))
        conn.execute(
            "INSERT INTO dat (sha256, file_name, header_version, created, games) "
            "VALUES (?, ?, ?, ?, ?)",
            (sha256, file_name, header_version, time.strftime("%Y-%m-%dT%H:%M:%S"), len(games)),
        )
        conn.executemany(
            "INSERT INTO dat_game (dat_sha256, name, parent, description, driver, roms, "
            "year, manufacturer, is_bios) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    sha256,
                    g.name,
                    g.parent,
                    g.description,
                    g.driver,
                    json.dumps([{f: getattr(r, f) for f in _ROM_FIELDS} for r in g.roms]),
                    g.year,
                    g.manufacturer,
                    int(g.is_bios),
                )
                for g in games
            ],
        )
