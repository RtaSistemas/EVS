"""
SQLite database of the catalog.

One file (`catalog.db`), no server. You can copy it between computers.

Tables
------
device    a device or a disk with a name from the user (pc, portable, hd-1…)
volume    a root folder that was scanned on a device (identified by the UUID of the disk)
scan      each scan of a volume
file      each file, with size, mtime, type, and hashes
member    files in a zip/7z
file_ref  files named by .cue/.gdi/.m3u
dat       imported DATs
dat_game  games of each DAT
dat_rom   expected files of each game, with hashes

Views
-----
content_unit   each piece of contents to identify: members of compressed files and loose files
               (not the .m3u lists)
unit_match     units that agree with a file of a DAT (by SHA1 or CRC32+size)
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2

# Migrations: version → SQL that changes the previous version to it.
_MIGRATIONS: dict[int, str] = {
    # Index that connects tracks to the CUE/GDI/M3U: without it each scan was quadratic (10 thousand
    # files: 10 s; 60 thousand: minutes).
    2: "CREATE INDEX IF NOT EXISTS file_ref_path ON file_ref(ref_relpath);",
}

_SCHEMA = """
CREATE TABLE device (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    created_at  REAL NOT NULL
);

CREATE TABLE volume (
    id            INTEGER PRIMARY KEY,
    device_id     INTEGER NOT NULL REFERENCES device(id) ON DELETE CASCADE,
    key           TEXT NOT NULL,          -- "uuid:<UUID>:<folder on the disk>" or "path:<path>"
    uuid          TEXT,
    label         TEXT,
    fs_type       TEXT,
    root          TEXT NOT NULL,          -- absolute path in the last scan
    system_forced TEXT,                   -- fixed system (--system) or NULL
    last_scan_id  INTEGER,
    UNIQUE (device_id, key)
);

CREATE TABLE scan (
    id            INTEGER PRIMARY KEY,
    volume_id     INTEGER NOT NULL REFERENCES volume(id) ON DELETE CASCADE,
    started_at    REAL NOT NULL,
    finished_at   REAL,
    status        TEXT NOT NULL,          -- running | done | failed | cancelled
    files_seen    INTEGER DEFAULT 0,
    files_new     INTEGER DEFAULT 0,
    files_changed INTEGER DEFAULT 0,
    files_removed INTEGER DEFAULT 0,
    bytes_hashed  INTEGER DEFAULT 0,
    errors        INTEGER DEFAULT 0
);

CREATE TABLE file (
    id             INTEGER PRIMARY KEY,
    volume_id      INTEGER NOT NULL REFERENCES volume(id) ON DELETE CASCADE,
    relpath        TEXT NOT NULL,         -- relative to the root of the volume, with "/" (path_to_db)
    system         TEXT,
    size           INTEGER NOT NULL,
    mtime_ns       INTEGER NOT NULL,
    kind           TEXT NOT NULL,         -- archive | chd | index | playlist | opaque | raw
    crc32          TEXT,
    sha1           TEXT,
    fingerprint    TEXT,                  -- quick fingerprint (no match with a DAT)
    hash_quality   TEXT NOT NULL,         -- full | header | quick | none
    group_relpath  TEXT,                  -- .cue/.gdi/.m3u that uses this file
    last_seen_scan INTEGER NOT NULL,
    error          TEXT,
    UNIQUE (volume_id, relpath)
);
CREATE INDEX file_sha1 ON file(sha1);
CREATE INDEX file_crc ON file(crc32, size);
CREATE INDEX file_fingerprint ON file(fingerprint);
CREATE INDEX file_system ON file(volume_id, system);

CREATE TABLE member (
    id       INTEGER PRIMARY KEY,
    file_id  INTEGER NOT NULL REFERENCES file(id) ON DELETE CASCADE,
    name     TEXT NOT NULL,
    size     INTEGER NOT NULL,
    crc32    TEXT,
    sha1     TEXT
);
CREATE INDEX member_file ON member(file_id);
CREATE INDEX member_crc ON member(crc32, size);
CREATE INDEX member_sha1 ON member(sha1);

CREATE TABLE file_ref (
    file_id      INTEGER NOT NULL REFERENCES file(id) ON DELETE CASCADE,
    ref_relpath  TEXT NOT NULL
);
CREATE INDEX file_ref_file ON file_ref(file_id);
CREATE INDEX file_ref_path ON file_ref(ref_relpath);

CREATE TABLE dat (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL UNIQUE,    -- one DAT for each name; a new version replaces it
    version      TEXT,
    description  TEXT,
    system       TEXT,
    source_path  TEXT NOT NULL,
    sha256       TEXT NOT NULL,
    imported_at  REAL NOT NULL,
    games        INTEGER NOT NULL,
    roms         INTEGER NOT NULL
);

CREATE TABLE dat_game (
    id           INTEGER PRIMARY KEY,
    dat_id       INTEGER NOT NULL REFERENCES dat(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    description  TEXT,
    cloneof      TEXT,
    is_bios      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX dat_game_dat ON dat_game(dat_id, name);

CREATE TABLE dat_rom (
    id       INTEGER PRIMARY KEY,
    game_id  INTEGER NOT NULL REFERENCES dat_game(id) ON DELETE CASCADE,
    name     TEXT NOT NULL,
    size     INTEGER,
    crc32    TEXT,
    sha1     TEXT,
    md5      TEXT,
    kind     TEXT NOT NULL,               -- rom | disk
    status   TEXT NOT NULL
);
CREATE INDEX dat_rom_game ON dat_rom(game_id);
CREATE INDEX dat_rom_crc ON dat_rom(crc32, size);
CREATE INDEX dat_rom_sha1 ON dat_rom(sha1);

CREATE VIEW content_unit AS
    SELECT f.id AS file_id, f.volume_id, f.system, f.relpath,
           m.name AS name, m.size AS size, m.crc32 AS crc32, m.sha1 AS sha1
      FROM member m JOIN file f ON f.id = m.file_id
    UNION ALL
    SELECT f.id, f.volume_id, f.system, f.relpath,
           f.relpath, f.size, f.crc32, f.sha1
      FROM file f
     WHERE f.kind <> 'playlist'
       AND NOT EXISTS (SELECT 1 FROM member m WHERE m.file_id = f.id);

CREATE VIEW unit_match AS
    SELECT u.*, r.id AS dat_rom_id
      FROM content_unit u JOIN dat_rom r ON r.sha1 = u.sha1
     WHERE u.sha1 IS NOT NULL
    UNION
    SELECT u.*, r.id
      FROM content_unit u JOIN dat_rom r ON r.crc32 = u.crc32 AND r.size = u.size
     WHERE u.crc32 IS NOT NULL;
"""


def path_to_db(path: str) -> str | bytes:
    """
    Path (or name) as the catalog keeps it: text, or the bytes of the name if it is not UTF-8.

    A name in latin-1 on an old disk comes from the system as a surrogate (\\udce9), which SQLite
    refuses. The original bytes go as a BLOB in the same column: no loss, and no confusion with a
    name that contains "\\xe9". The next scan makes the same bytes and finds the same row (UNIQUE
    and "=" compare a BLOB with a BLOB).
    """
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return os.fsencode(path)
    return path


def path_from_db(value: str | bytes) -> str:
    """The opposite of `path_to_db`: a BLOB becomes the name of the system again (with surrogates)."""
    return os.fsdecode(value) if isinstance(value, bytes) else value


class CatalogError(RuntimeError):
    """Problem with the file of the catalog."""


def configured_db_path(cfg: Any) -> Path:
    """The catalog of the configuration: `paths.catalog_db` or `<base_dir>/output/catalog.db`."""
    configured = cfg.get("paths", "catalog_db")
    return Path(str(configured)) if configured else Path(cfg.base_dir) / "output" / "catalog.db"


def connect(path: str | Path, *, create: bool = True) -> sqlite3.Connection:
    """
    Open the catalog and make the tables if the file is new.

    Raises:
        CatalogError: the file does not exist (with create=False), is not a catalog, or was made by
            a newer version of EmuPipeline.
    """
    path = Path(path)
    if not path.exists():
        if not create:
            raise CatalogError(f"Cannot find the catalog: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA synchronous = NORMAL")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise CatalogError(f"{path} is not a valid SQLite database: {exc}") from exc

    if version == 0:
        tables = conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
        if tables:
            conn.close()
            raise CatalogError(
                f"{path} is a SQLite database, but it is not an EmuPipeline catalog."
            )
        with conn:
            conn.executescript(_SCHEMA)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif version < SCHEMA_VERSION:
        with conn:
            for step in range(version + 1, SCHEMA_VERSION + 1):
                conn.executescript(_MIGRATIONS[step])
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif version > SCHEMA_VERSION:
        conn.close()
        raise CatalogError(
            f"A newer version of EmuPipeline made {path} (schema {version}; this version "
            f"reads up to {SCHEMA_VERSION})."
        )
    return conn
