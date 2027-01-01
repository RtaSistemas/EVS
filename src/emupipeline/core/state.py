"""
Local state of the computer in SQLite: `<base_dir>/.emupipeline/state.db` (decision D6).

The program makes what is here, and it is valid only for this computer:

- `trash_dirs`: where the kept files of each run are (one folder for each folder of files);
- `dat_cache` / `dat_cache_game` (T10): index of the DAT, without pickle.
- `image_measures` (WO-003 T8): measures of the triage by contents (SHA-256) and version of
  ImageMagick.
- `produced` (WO-005 T2): what each step already made (core/done.py), to not do it again.
- `archives_ok`: zips of ROMs that were read and are good (core/archives.py), to not read them
  again.

What is not here, and why:

- the configuration (`settings.db`, core/settings.py): it has its own history and goes from one
  computer to another with `emupipeline config export/import` (D23).
- `catalog.db`: inventory of ROMs, made to be copied between computers.
- the manifest of each folder of kept files (`manifest.jsonl`): it stays on the same disk as the
  files, thus a restore operates also without this database.

Schema with a version in `PRAGMA user_version`. A database newer than the code is refused (the same
policy as the catalog).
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
_PRODUCED_SINCE = 3  # version that made `produced`: from there, `peek` answers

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
    # New measures of the triage; the old ones are only a cache and are made again.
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
    """The state database cannot be used (example: version newer than the code)."""


def state_path(base_dir: Path) -> Path:
    """Path of the state database of this computer."""
    return Path(base_dir) / ".emupipeline" / "state.db"


@contextmanager
def connect(base_dir: Path) -> Iterator[sqlite3.Connection]:
    """Short connection, already migrated; commit at the end without an error. Thread-safe."""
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
    Read-only connection, without a migration and without the lock of the process (quick queries).

    Database from before the table `produced`: return None (what it does not have was not done); the
    write (`connect`) migrates it later. A database that has it answers, also without the newer
    tables: "nothing done" would make the upscale enlarge again. Newer than the program:
    `StateError`.
    """
    path = state_path(base_dir)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30)) as conn:
        yield conn if _version(conn, path) >= _PRODUCED_SINCE else None


@contextmanager
def read_only(base_dir: Path) -> Iterator[sqlite3.Connection]:
    """
    Read-only connection for any known schema: it does not migrate and does not start the WAL.

    For a caller that only reads what exists (audit and simulate write nothing). Database newer than
    the program: `StateError`. The caller checks if the table exists in the version.
    """
    path = state_path(base_dir)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30)) as conn:
        _version(conn, path)
        yield conn


def _use_wal(conn: sqlite3.Connection, *, wait_s: float = 30.0) -> None:
    """
    Start the WAL mode (it is recorded in the file).

    In a new database that more than one process opens at the same time, the change of mode answers
    "database is locked" and does not wait for the timeout: try again until `wait_s`.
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
    Bring the database to the version of the code, between processes.

    The migration runs in a BEGIN IMMEDIATE transaction (write lock of SQLite) and reads
    user_version again in it: if a different process migrated first, this connection does not make
    the table again. An error in the middle cancels all of it.
    """
    if _version(conn, path) == SCHEMA_VERSION:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for version in range(_version(conn, path) + 1, SCHEMA_VERSION + 1):
            conn.execute(_MIGRATIONS[version])  # one command only: executescript would do a COMMIT
            conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _version(conn: sqlite3.Connection, path: Path) -> int:
    """user_version of the database; newer than the code raises StateError."""
    # fetchall: the command ends and does not hold the read (the BEGIN IMMEDIATE would give BUSY).
    ((current,),) = conn.execute("PRAGMA user_version").fetchall()
    if current > SCHEMA_VERSION:
        raise StateError(
            f"A newer version of EmuPipeline made {path} (schema {current}; this program "
            f"reads up to {SCHEMA_VERSION})."
        )
    return int(current)
