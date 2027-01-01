"""
No write without space (failure report, item 3).

The steps that write in place (D22) keep the previous file next to the new one, thus each file uses
more space until you delete the kept files. Before the write, `BaseProcessor.replace_in_place` calls
`require()`. If the reserve (`RESERVE`) would not be left after the write, it raises
`NotEnoughSpace` and nothing changes. The system never gets to zero free bytes (which stops ES-DE,
Steam, and the panel itself).

With more than one file in progress (`run_parallel`), each one reserves what it will write
(`reserve`), and the others subtract it: eight videos of 4 GB with 10 GB free do not all pass the
check and fill the disk together.
"""

from __future__ import annotations

import errno
import itertools
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core.progress import human_size

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

# Space that must be left after the write. Fixed: it is the margin of the system, not of the step.
RESERVE = 1024**3

# Writes in progress, for each volume (st_dev): {token: (estimated bytes, temporary file)}. Only in
# this process. The free space already subtracts what the temporary file has, thus each write counts
# only what is left (estimated − written).
_pending: dict[int, dict[int, tuple[int, Path | None]]] = {}
_pending_lock = threading.Lock()
_tokens = itertools.count()


class NotEnoughSpace(OSError):
    """There is no space to write with the reserve. The steps treat it as an error of the file."""


def disk_full(exc: BaseException) -> str | None:
    """The sentence for the user if `exc` is a full disk (from the system or SQLite); if not, None."""
    if isinstance(exc, sqlite3.Error):
        # Without space for its auxiliary files, SQLite tells only "disk I/O error" (10).
        code = getattr(exc, "sqlite_errorcode", 0) & 0xFF  # pragma: no mutate — 1: not the disk
        full = code in (sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR)
    else:
        full = isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT)
    if not full:
        return None
    return (
        f"the disk is full (or defective): {exc}. Make disk space free; emupipeline trash "
        "purge deletes the old kept files"
    )


def _nearest_existing(path: Path) -> Path:
    """`path`, or the nearest folder above it that exists."""
    folder = Path(path)
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return folder


def free_bytes(path: Path) -> int:
    """Free space of the volume of `path` (of the nearest folder that exists)."""
    return shutil.disk_usage(_nearest_existing(path)).free


def require(folder: Path, need: int) -> None:
    """
    Make sure that `need` bytes fit in `folder` with the reserve.

    Raises:
        NotEnoughSpace: with the necessary space, the reserve, the free space, and the place.
    """
    _check(folder, need, 0)


def _check(folder: Path, need: int, others: int) -> None:
    """Raise NotEnoughSpace if `need` and what `others` reserved use the reserve."""
    free = free_bytes(folder)
    if free - others - need < RESERVE:
        held = f" ({human_size(others)} already reserved for other files)" if others else ""
        raise NotEnoughSpace(
            f"no disk space: {human_size(need)} necessary (plus a reserve of "
            f"{human_size(RESERVE)}) and {human_size(free)} free in {folder}{held}"
        )


def _device(folder: Path) -> int:
    """Volume (st_dev) of the nearest folder that exists."""
    return _nearest_existing(folder).stat().st_dev


def _still_to_write(need: int, writing: Path | None) -> int:
    """What is left to write: the estimate minus the size of the temporary file (never negative)."""
    if writing is None:
        return need
    try:
        written = writing.stat().st_size
    except OSError:
        written = 0
    return max(0, need - written)


def _held(dev: int) -> int:
    return sum(_still_to_write(need, path) for need, path in _pending.get(dev, {}).values())


def reserved_bytes(folder: Path) -> int:
    """How much the writes in progress will still write to the volume of `folder`."""
    with _pending_lock:
        return _held(_device(folder))


@contextmanager
def reserve(folder: Path, need: int, *, writing: Path | None = None) -> Iterator[None]:
    """
    Check and reserve `need` bytes in `folder` while the block writes.

    `writing`: the temporary file of the write. What it has already goes out of the reservation (the
    free space already subtracts it; to count it again would stop the batch without a reason).

    Raises:
        NotEnoughSpace: it does not fit with the reserve, and with what the other writes of this
            process will still write to the same volume.
    """
    dev = _device(folder)
    with _pending_lock:
        _check(folder, need, _held(dev))
        token = next(_tokens)
        _pending.setdefault(dev, {})[token] = (need, writing)
    try:
        yield
    finally:
        with _pending_lock:
            del _pending[dev][token]
            if not _pending[dev]:
                del _pending[dev]


def estimate(files: Iterable[Path], factor: Callable[[Path], float]) -> dict[int, tuple[int, Path]]:
    """For each volume (st_dev): the space that `files` need (size × factor) and a folder on it."""
    totals: dict[int, tuple[int, Path]] = {}
    for path in files:
        try:
            stat = path.stat()
        except OSError:
            continue
        need, where = totals.get(stat.st_dev, (0, path.parent))
        totals[stat.st_dev] = (need + int(stat.st_size * factor(path)), where)
    return totals
