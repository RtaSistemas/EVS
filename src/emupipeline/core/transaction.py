"""
Transactions for write operations.

Two mechanisms:

  StagingTransaction  → more than one file written in a staging folder, then an atomic commit moves
                        all of them to the destination. Failure = automatic rollback, and the
                        destination does not change.

  atomic_write()      → context manager for one file, simpler when only one file is made.

Limit: an atomic rename operates only on the same file system. Between devices (example: staging in
/tmp, destination in /mnt/external) it uses a copy, a check, and a delete.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import stat
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core.hashing import file_sha256

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable


# Start of the name of each partial file of the program (atomic_write, write in two phases).
PARTIAL_PREFIX = ".emupipeline-partial-"
# Longest file name (bytes) on Linux (ext4, btrfs, xfs…).
NAME_MAX = 255
_MAX_SUFFIX = 32


# Staging folder (mkdtemp: 8 characters). ".txn_": the name until 5.0.
_STAGING_NAME = re.compile(r"\.(?:emupipeline-txn-|txn_)[a-z0-9_]{8}")


class StagingTransaction:
    """
    Manage the staging of a set of files.

    Use:
        with StagingTransaction(dest_dir) as txn:
            tmp = txn.stage_path("video.mp4")
            # write to tmp
            txn.commit()
        # Without commit(), or with an exception → automatic rollback
    """

    def __init__(
        self,
        dest_dir: Path,
        verify_nonempty: bool = True,
        *,
        discard_existing: Callable[[Path], object] | None = None,
    ) -> None:
        """`discard_existing`: keeps the different file that is already at the destination."""
        self._dest_dir = dest_dir
        self._discard = discard_existing
        self._verify = verify_nonempty
        self._staging: Path | None = None
        self._staged: list[tuple[Path, Path]] = []  # (staged, final)
        self._committed = False

    def __enter__(self) -> StagingTransaction:
        self._dest_dir.mkdir(parents=True, exist_ok=True)
        # What a stopped run left (kill, power failure): there is only one at a time (runlock).
        for old in self._dest_dir.iterdir():
            if _STAGING_NAME.fullmatch(old.name) and old.is_dir() and not old.is_symlink():
                shutil.rmtree(old, ignore_errors=True)
        self._staging = Path(tempfile.mkdtemp(prefix=".emupipeline-txn-", dir=self._dest_dir))
        return self

    def __exit__(self, exc_type: type | None, *_: object) -> None:
        if not self._committed:
            self.rollback()
        # Return None: it does not hide exceptions.

    def stage_path(self, filename: str) -> Path:
        """Return a path in the staging folder for the write."""
        if self._staging is None:
            raise RuntimeError("invalid internal state: self._staging is None")
        staged = self._staging / filename
        final = self._dest_dir / filename
        self._staged.append((staged, final))
        return staged

    def commit(self) -> None:
        """Move all the staged files to their destination."""
        if self._staging is None:
            raise RuntimeError("invalid internal state: self._staging is None")

        for staged, final in self._staged:
            if not staged.exists():
                continue
            if self._verify and staged.stat().st_size == 0:
                raise ValueError(f"The staged file is empty, the commit stops: {staged.name}")
            if self._discard is not None and final.is_file():
                if file_sha256(final) == file_sha256(staged):
                    continue
                self._discard(final)
            try:
                staged.replace(final)  # atomic on the same file system
            except OSError:
                shutil.copy2(staged, final)  # cross-device fallback
                staged.unlink()

        self._committed = True
        self._cleanup()

    def rollback(self) -> None:
        self._cleanup()

    def _cleanup(self) -> None:
        if self._staging and self._staging.exists():
            shutil.rmtree(self._staging, ignore_errors=True)
        self._staging = None


def partial_path(dest: Path, tag: str = "") -> Path:
    """
    Partial file of this program for `dest`, in the same folder.

    Hidden, and with a prefix that only the program uses (`PARTIAL_PREFIX`): only these names are
    deleted by remove_stale_partials. The final extension stays at the end (the tools select the
    format from it); `tag` comes before it.

    The name fits in NAME_MAX bytes: if necessary, the original name is cut (in bytes, without a cut
    character). An extension of more than `_MAX_SUFFIX` bytes is not an extension: it becomes a part
    of the name. `%` becomes `_` (ImageMagick expands `%d` in a name: the partial file of `50%d
    off.png` would go to `500 off.png`).
    """
    stem, suffix = dest.stem, dest.suffix
    if len(os.fsencode(suffix)) > _MAX_SUFFIX:
        stem, suffix = dest.name, ""
    stem, suffix = stem.replace("%", "_"), suffix.replace("%", "_")
    budget = NAME_MAX - len(os.fsencode(f"{PARTIAL_PREFIX}{tag}{suffix}"))
    while len(os.fsencode(stem)) > budget:
        stem = stem[:-1]
    return dest.with_name(f"{PARTIAL_PREFIX}{stem}{tag}{suffix}")


def _create_temp(dest_path: Path) -> Path:
    """Make the temporary file next to `dest_path` with the mode of the umask (mkstemp would give
    0600)."""
    while True:
        tmp = partial_path(dest_path, f"-{secrets.token_hex(4)}")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except FileExistsError:  # pragma: no cover — 2^32 names: only with a collision
            continue
        os.close(fd)
        return tmp


@contextmanager
def atomic_write(
    dest_path: Path, *, discard_existing: Callable[[Path], object] | None = None
) -> Generator[Path, None, None]:
    """
    Context manager for the atomic write of one file.

    Use:
        with atomic_write(output / "result.mp4") as tmp:
            run_ffmpeg(..., output=str(tmp))
        # dest_path exists only after an end without an exception

    To replace a file of the user is a discard (WO-001 T2): give `discard_existing` (example:
    `self.discard` of the step), and the old file goes to the folder of kept files immediately
    before the change. Without it, the old one is overwritten.
    """
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _create_temp(dest_path)
    try:
        yield tmp
        # The contents on the disk before the change: the previous file is already out (folder of
        # kept files), and without this a power failure would leave a file of 0 bytes in its place.
        with tmp.open("rb") as fh:
            os.fsync(fh.fileno())
        # A replacement does not change the permissions of the file (the new one starts with the
        # umask).
        with suppress(FileNotFoundError):
            tmp.chmod(stat.S_IMODE(dest_path.stat().st_mode))
        if discard_existing is not None and (dest_path.exists() or dest_path.is_symlink()):
            discard_existing(dest_path)
        tmp.replace(dest_path)  # atomic on the same file system
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _legacy_partial(name: str, dests: Iterable[Path]) -> bool:
    """
    Is `name` a partial file of the previous version for one of these destinations?

    Only for one version (5.x; remove it later). Before PARTIAL_PREFIX, atomic_write used
    `.tmp_<stem>_<8 of mkstemp><ext>` and the step convert_webp (compress) `<stem>.partial<ext>`. A
    kill left these files there (and `game.partial.chd` was in ES-DE). Only the exact name of a
    destination that the step writes now: a similar file of the user (`Other.partial.sav`) stays.
    """
    for dest in dests:
        if name == f"{dest.stem}.partial{dest.suffix}":
            return True
        head, tail = f".tmp_{dest.stem}_", dest.suffix
        middle = name[len(head) : len(name) - len(tail)]
        if (
            name.startswith(head)
            and name.endswith(tail)
            and len(name) == len(head) + 8 + len(tail)
            and all(c in _MKSTEMP_CHARS for c in middle)
        ):
            return True
    return False


# Letters of the random name of tempfile.mkstemp (atomic_write of the previous version).
_MKSTEMP_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_")


def remove_stale_partials(
    folder: Path, *, max_age_s: float = 3600.0, legacy_dests: Iterable[Path] = ()
) -> int:
    """
    Delete partial files of this program that a stopped process left.

    Only names that start with `PARTIAL_PREFIX` (atomic_write and write in two phases), and only in
    `folder`, not in its subfolders: the step gives the folders that it writes to. A file that
    changed less than `max_age_s` ago can be of a different run in progress, and it stays. A
    symbolic link and a folder stay.

    `legacy_dests`: the files that the step writes to `folder`; their partial files with the name of
    the previous version are also deleted (see `_legacy_partial`).
    """
    import time

    try:
        entries = list(os.scandir(folder))
    except (FileNotFoundError, NotADirectoryError):
        return 0
    dests = [d for d in legacy_dests if d.parent == folder]
    now = time.time()
    removed = 0
    for entry in entries:
        if not entry.name.startswith(PARTIAL_PREFIX) and not _legacy_partial(entry.name, dests):
            continue
        try:
            if (
                entry.is_file(follow_symlinks=False)
                and now - entry.stat(follow_symlinks=False).st_mtime > max_age_s
            ):
                Path(entry.path).unlink()
                removed += 1
        except OSError:
            continue
    return removed
