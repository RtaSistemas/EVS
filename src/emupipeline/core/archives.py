"""
Zips and 7z of ROMs: what they contain, and if the contents are complete.

igir trusts the CRC in the index of the zip and copies a damaged file as a good one (the DAT of
FBNeo has only the CRC). Here the contents are read and checked, one time for each file. The good
ones are recorded in the state database, and are read again only if the size or the date changes.
"""

from __future__ import annotations

import os
import subprocess
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from emupipeline.core import state
from emupipeline.core.exec import run as run_program
from emupipeline.tools.locate import binary_path

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

EXTENSIONS = frozenset({".zip", ".7z"})

_BAD_ZIP = (zipfile.BadZipFile, zlib.error, EOFError)


def entries(path: Path) -> frozenset[tuple[str, str]] | None:
    """Name and CRC32 of each file in the zip, from the index (None: not a readable zip)."""
    try:
        with zipfile.ZipFile(path) as zf:
            return frozenset((i.filename, f"{i.CRC:08x}") for i in zf.infolist() if not i.is_dir())
    except (*_BAD_ZIP, OSError):
        return None


def crcs(path: Path) -> frozenset[str] | None:
    """Only the CRC32 values (see `entries`)."""
    inside = entries(path)
    return None if inside is None else frozenset(crc for _, crc in inside)


def problem(path: Path) -> str | None:
    """Read the full contents: what is incorrect, or None if it is good."""
    try:
        if path.suffix.lower() == ".7z":
            return _problem_7z(path)
        with zipfile.ZipFile(path) as zf:
            if not zf.infolist():
                return "empty"
            broken = zf.testzip()
    except NotImplementedError:
        return None  # compression that Python does not read (example: zstd): it is not possible to tell that it is bad
    except _BAD_ZIP:
        return "damaged: it does not open fully"
    except (
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:  # RuntimeError: with a password
        return f"cannot read it: {exc}"
    return f"damaged: {broken} is not correct" if broken else None


def _problem_7z(path: Path) -> str | None:
    result = run_program([str(binary_path("7zz")), "t", "-p", "-bd", str(path)], timeout=None)
    return "damaged: it does not open fully" if result.returncode else None


def can_check(path: Path) -> bool:
    """Is this file readable here? (7z needs 7-Zip)."""
    suffix = path.suffix.lower()
    return suffix == ".zip" or (suffix == ".7z" and binary_path("7zz") is not None)


def problems(  # noqa: PLR0913 — named options
    paths: Iterable[Path],
    base_dir: Path,
    *,
    threads: int,
    remember: bool,
    cancelled: Callable[[], bool] = lambda: False,
    on_file: Callable[[int, int], None] = lambda done, total: None,
) -> dict[Path, str]:
    """
    The files with a problem, with the reason.

    `remember`: record the good ones, to not read them again (off in a simulation). `on_file`: how
    many were read, of how many. If it is canceled, return what it found until then.
    """
    stamps = {p: _stamp(p) for p in paths}
    known = _known(base_dir)
    waiting = [p for p, stamp in stamps.items() if known.get(os.fsencode(p)) != stamp]
    bad: dict[Path, str] = {}
    good: list[tuple[bytes, int, int]] = []  # bytes: a latin-1 name does not fit in text

    def check(path: Path) -> tuple[Path, str | None] | None:
        return None if cancelled() else (path, problem(path))

    with ThreadPoolExecutor(threads) as pool:
        for i, result in enumerate(pool.map(check, waiting), 1):
            if result is None:
                break
            path, why = result
            if why is not None:
                bad[path] = why
            else:
                good.append((os.fsencode(path), *stamps[path]))
            on_file(i, len(waiting))
    if remember and good:
        with state.connect(base_dir) as conn:
            conn.executemany("INSERT OR REPLACE INTO archives_ok VALUES (?, ?, ?)", good)
    return bad


def _stamp(path: Path) -> tuple[int, int]:
    try:
        info = path.stat()
    except OSError:
        return (-1, -1)  # pragma: no mutate — it went away: any impossible value is correct
    return (info.st_size, info.st_mtime_ns)


def _known(base_dir: Path) -> dict[bytes, tuple[int, int]]:
    """What was read and was good. It does not make the database."""
    if not state.state_path(base_dir).exists():
        return {}
    with state.read_only(base_dir) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'archives_ok'").fetchall():
            return {}  # database from before this table
        rows = conn.execute("SELECT path, size, mtime_ns FROM archives_ok").fetchall()
    return {path: (size, mtime) for path, size, mtime in rows}
