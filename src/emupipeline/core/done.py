"""
What each step already made (EVS-WO-005 T2).

With the work in place (one folder for each type of media), the next run finds the previous result
and would process it again (a 2× enlargement would become 4×). This module keeps, for each step, the
SHA-256 of each output file and the key of the settings. A file with the same contents and the same
settings is skipped. A file that the user changed, or a new configuration, runs again.

The key is the contents, not the path: a move or a new name does not process the file again. A
question never makes the database (simulate and audit write nothing).

Inheritance: when a different step writes the file in place (preset after upscale, WebP after
normalize), the new contents inherit the records of the previous ones (`inherit`, called by
`BaseProcessor.replace_in_place`). Without it, the upscale saw a "new" picture and enlarged it
again. Without a key, `is_done` asks if the file comes from a result of the step with any settings.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from emupipeline.core import state
from emupipeline.core.hashing import file_sha256, text_sha256

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


def settings_key(settings: Mapping[str, Any]) -> str:
    """Short key of the settings that change the result (the sequence has no effect; a Path becomes
    text)."""
    return text_sha256(json.dumps(settings, sort_keys=True, default=str))[:16]


def is_done(base_dir: Path, step: str, path: Path, key: str | None) -> bool:
    """
    Is `path` a result of `step` with these settings? It does not make the database.

    `key=None`: with any settings (the upscale never enlarges what it enlarged before).
    """
    if not path.is_file() or not state.state_path(base_dir).exists():
        return False
    digest = file_sha256(path)  # outside the connection: the hash is the slow part
    with state.peek(base_dir) as conn:
        if conn is None:
            return False
        if key is None:
            row = conn.execute(
                "SELECT 1 FROM produced WHERE step = ? AND sha256 = ?", (step, digest)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT 1 FROM produced WHERE step = ? AND sha256 = ? AND settings = ?",
                (step, digest, key),
            ).fetchone()
    return row is not None


def mark_done(base_dir: Path, step: str, path: Path, key: str) -> None:
    """Record `path` as a result of `step` with these settings."""
    if not step.strip():
        raise ValueError("empty step: give the step that made the file")
    digest = file_sha256(path)  # outside the lock: the other threads continue during the hash
    with state.connect(base_dir) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO produced (step, sha256, settings) VALUES (?, ?, ?)",
            (step, digest, key),
        )


def tracked_sha256(base_dir: Path, path: Path) -> str | None:
    """SHA-256 of `path` if there can be records of it; if not, None, without a read.

    Without a database, or with a database without a record (the folder of kept files makes it at
    the first discard; optimize never records), there is nothing to inherit: a video of some GB is
    not read to find nothing. The query is a `SELECT 1 … LIMIT 1`.
    """
    if not state.state_path(base_dir).exists():
        return None
    with state.peek(base_dir) as conn:
        if conn is None or conn.execute("SELECT 1 FROM produced LIMIT 1").fetchone() is None:
            return None
    return file_sha256(path)


def has_records(base_dir: Path, sha256: str) -> bool:
    """Do the contents `sha256` have a record of a step? It reads no file and does not make the
    database."""
    if not state.state_path(base_dir).exists():
        return False
    with state.peek(base_dir) as conn:
        if conn is None:
            return False
        row = conn.execute("SELECT 1 FROM produced WHERE sha256 = ? LIMIT 1", (sha256,)).fetchone()
    return row is not None


def inherit(base_dir: Path, parent_sha256: str, child: Path) -> None:
    """
    `child` (the new contents of a file written in place) inherits the records of the previous one.

    All the steps and settings of the contents `parent_sha256` become valid for `child`. Without a
    database, there is nothing to inherit and nothing is made.
    """
    if not state.state_path(base_dir).exists():
        return
    digest = file_sha256(child)  # outside the lock
    with state.connect(base_dir) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO produced (step, sha256, settings) "
            "SELECT step, ?, settings FROM produced WHERE sha256 = ?",
            (digest, parent_sha256),
        )
