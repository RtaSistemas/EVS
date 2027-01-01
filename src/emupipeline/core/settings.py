"""
Settings database: each save is a version (EVS-WO-006, D23).

It is in `$XDG_CONFIG_HOME/emupipeline/settings.db` (`~/.config/...`), or where
`EMUPIPELINE_SETTINGS` points. The panel and `emupipeline config` write here;
`core.config.load_config()` reads the newest version.

- Nothing incorrect is saved: `save()` goes through `core.config.parse` (the same schema and the
  same path guards) and refuses with `InvalidSettings`, field by field.
- A restore saves the data of an old version again (the history only grows).
- `expected=`: the panel tells which version it read; if a different save came first, `Conflict`.
- A question does not make the database: without a file, there is no configuration.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.config_schema import ConfigError

if TYPE_CHECKING:
    from collections.abc import Iterator

# Format of the database (PRAGMA user_version). A database newer than the code is refused.
DB_VERSION = 1

InvalidSettings = ConfigError  # the same error as at the load, with `errors` for each field


class SettingsError(Exception):
    """The settings database cannot be used (newer version, no data…)."""


class Conflict(SettingsError):
    """A different save came before, after the version that the caller read."""


@dataclass(frozen=True)
class Revision:
    """A saved version."""

    id: int
    saved_at: str
    source: str
    data: dict[str, Any]
    notes: tuple[str, ...] = ()


def settings_path() -> Path:
    """`EMUPIPELINE_SETTINGS`, or `$XDG_CONFIG_HOME/emupipeline/settings.db`."""
    env = os.environ.get("EMUPIPELINE_SETTINGS")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg).expanduser() / "emupipeline" / "settings.db"


def schema_version() -> int:
    """Version of the format of the data that `save()` writes."""
    from emupipeline.core.config import SCHEMA_VERSION

    return SCHEMA_VERSION


def _check_version(conn: sqlite3.Connection, path: Path) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > DB_VERSION:
        raise SettingsError(
            f"{path} is from a newer version of EmuPipeline (database {version}; this program "
            f"reads up to {DB_VERSION}). Update the program."
        )


@contextmanager
def reading() -> Iterator[sqlite3.Connection | None]:
    """Read-only connection, or None if the database does not exist (the favorites also use it)."""
    path = settings_path()
    if not path.exists():
        yield None
        return
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        _check_version(conn, path)
        yield conn
    finally:
        conn.close()


@contextmanager
def writing() -> Iterator[sqlite3.Connection]:
    """Connection in a transaction: it writes all or nothing, one at a time."""
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")  # one write at a time
        _check_version(conn, path)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS revision ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " saved_at TEXT NOT NULL,"
            " source TEXT NOT NULL,"
            " data TEXT NOT NULL,"
            " notes TEXT NOT NULL)"
        )
        conn.execute(f"PRAGMA user_version = {DB_VERSION}")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        # If the BEGIN itself failed there is no transaction: ROLLBACK would hide the cause.
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _row(row: tuple[Any, ...]) -> Revision:
    return Revision(row[0], row[1], row[2], json.loads(row[3]), tuple(json.loads(row[4])))


_COLUMNS = "SELECT id, saved_at, source, data, notes FROM revision"


def _has_table(conn: sqlite3.Connection) -> bool:
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'revision'"
    ).fetchone()
    return found is not None


def current() -> Revision | None:
    """The newest version, or None if nothing was saved."""
    with reading() as conn:
        if conn is None or not _has_table(conn):
            return None
        row = conn.execute(f"{_COLUMNS} ORDER BY id DESC LIMIT 1").fetchone()
        return _row(row) if row else None


def get(revision_id: int) -> Revision:
    """A version by its number; KeyError if it does not exist."""
    with reading() as conn:
        row = None
        if conn is not None and _has_table(conn):
            row = conn.execute(f"{_COLUMNS} WHERE id = ?", (revision_id,)).fetchone()
    if row is None:
        raise KeyError(f"version {revision_id} does not exist")
    return _row(row)


def history(limit: int = 50) -> list[Revision]:
    """The versions, from the newest to the oldest."""
    with reading() as conn:
        if conn is None or not _has_table(conn):
            return []
        rows = conn.execute(f"{_COLUMNS} ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_row(r) for r in rows]


def save(data: dict[str, Any], *, source: str, expected: int | None = None) -> Revision:
    """
    Validate and save a new version.

    Data without `schema_version` are from the current version. `expected`: the version that the
    caller read (0 = none); if the newest one is different, `Conflict`.

    Raises:
        InvalidSettings: a field was refused (nothing is saved).
        Conflict: a different save came first.
    """
    from emupipeline.core.config import parse

    raw = dict(data)
    raw.setdefault("schema_version", schema_version())
    _schema, migrated, notes = parse(raw, "configuration")
    return _store(migrated, source=source, notes=notes, expected=expected)


def _store(
    data: dict[str, Any], *, source: str, notes: list[str], expected: int | None
) -> Revision:
    saved_at = datetime.now(UTC).isoformat(timespec="seconds")
    with writing() as conn:
        if expected is not None:
            row = conn.execute("SELECT MAX(id) FROM revision").fetchone()
            latest = row[0] or 0
            if latest != expected:
                raise Conflict(
                    f"the configuration changed (version {latest}) after you read version "
                    f"{expected}. Load it again and save again."
                )
        cur = conn.execute(
            "INSERT INTO revision (saved_at, source, data, notes) VALUES (?, ?, ?, ?)",
            (saved_at, source, _text(data), _text(notes)),
        )
        new_id = int(cur.lastrowid or 0)  # pragma: no mutate — after an INSERT it is never None
    return get(new_id)


def _text(value: Any) -> str:
    """Readable JSON (accents as they are); Path and similar types become text."""
    return json.dumps(
        value,
        ensure_ascii=False,  # pragma: no mutate — None is false as False is
        default=str,
    )


def restore(revision_id: int) -> Revision:
    """Save the data of an old version again (it becomes the newest)."""
    old = get(revision_id)
    return save(old.data, source=f"restored from version {revision_id}")


def import_file(path: Path) -> Revision:
    """
    Import a file: exported JSON or the old config.yaml (which does not change).

    A file without `schema_version` has the oldest format (version 0), as always.
    """
    from emupipeline.core.config import parse, read_file

    path = Path(path)
    _schema, migrated, notes = parse(read_file(path), path.name)
    return _store(migrated, source=f"imported from {path}", notes=notes, expected=None)


def export_json(dest: Path) -> Path:
    """Write the newest version to a JSON file (backup, different computer)."""
    rev = current()
    if rev is None:
        raise SettingsError("nothing to export: there is no saved configuration yet")
    dest = Path(dest)
    dest.write_text(json.dumps(rev.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return dest
