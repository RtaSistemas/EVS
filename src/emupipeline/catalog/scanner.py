"""
Scan of a folder of ROMs for the catalog.

It only reads the files of the user. It only writes to catalog.db.

Incremental scan: a file with the same size and the same date of change as the last time is not read
again. In the second scan of a large disk, almost nothing is read again.

Files that went away after the last full scan are removed from the catalog. An interrupted scan
(Ctrl+C) removes nothing. A scan that found no file in a volume that had files (network folder that
is not mounted) also removes nothing.

One scan of a catalog at a time (`flock` on `<catalog.db>.lock`): two at the same time, from the
terminal and from the panel, deleted the rows of each other.
"""

from __future__ import annotations

import fcntl
import os
import posixpath
import re
import stat
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any

from emupipeline.catalog.db import path_from_db, path_to_db
from emupipeline.catalog.identify import (
    DEFAULT_IGNORE_DIRS,
    DEFAULT_IGNORE_EXTS,
    INDEX_EXTS,
    FileReport,
    identify,
    is_cartridge_image,
    kind_of,
    read_index_refs,
)
from emupipeline.catalog.systems import (
    detect_roms_root,
    roms_folder_inside,
    system_for_folder,
)
from emupipeline.catalog.volume import VolumeInfo, volume_info
from emupipeline.core.progress import printable

if TYPE_CHECKING:
    import logging
    import sqlite3
    from collections.abc import Callable, Iterable, Iterator

MIB = 1024 * 1024
COMMIT_EVERY = 200
PROGRESS_EVERY = 500
# And one line each minute or more: large files take time, and the panel stops a command that has no
# output for a long time (web/idle.py).
PROGRESS_EVERY_S = 60.0


BROKEN_LINK = "the target does not exist"


def _inside_any(path: Path, trees: list[Path]) -> bool:
    return any(path.is_relative_to(t) for t in trees)


class ScanError(RuntimeError):
    """The scan cannot start (the folder does not exist, empty name of the device…)."""


def _db_file(conn: sqlite3.Connection) -> str:
    """Path of the file of the main database ("" for a database in memory)."""
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main":
            return str(row[2] or "")
    return ""  # pragma: no mutate — sqlite always lists "main"


@contextmanager
def scan_lock(conn: sqlite3.Connection) -> Iterator[None]:
    """
    Hold `<catalog.db>.lock` during the scan (database in memory: nothing to lock).

    Raises:
        ScanError: a different scan of this catalog is in progress.
    """
    db = _db_file(conn)
    if not db:
        yield
        return
    fd = os.open(f"{db}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ScanError(
                "A different scan of this catalog is in progress (in the terminal or in the "
                "panel). Wait until it stops, then try again."
            ) from None
        yield
    finally:
        os.close(fd)  # the close releases the flock


def name_matcher(patterns: Iterable[str]) -> Callable[[str], bool]:
    """
    Function that tells if a name matches one of the patterns (uppercase has no effect).

    Only `*` (anything) and `?` (one character) are wildcards. Square brackets are text: `*[BIOS]*`
    is a name that contains "[BIOS]", not "any B, I, O, or S", which would skip almost all. A name
    without a wildcard matches only itself, as before.
    """
    parts = []
    for pattern in patterns:
        escaped = re.escape(pattern.lower()).replace(r"\*", ".*").replace(r"\?", ".")
        parts.append(f"(?:{escaped})")
    if not parts:
        return lambda name: False
    rx = re.compile("|".join(parts), re.DOTALL)
    return lambda name: rx.fullmatch(name.lower()) is not None


@dataclass
class ScanOptions:
    """Parameters of a scan."""

    device: str
    root: Path
    system: str | None = None  # forces one system for all the files
    force_full: bool = False  # full hash also for large files
    rescan: bool = False  # reads all the files again, also the ones without a change
    threads: int = 1
    detect_root: bool = True  # finds Emulation/roms or roms in the given folder
    full_hash_max_mb: int = 1024
    aliases: dict[str, str] = field(default_factory=dict)
    ignore_dirs: frozenset[str] = DEFAULT_IGNORE_DIRS
    ignore_exts: frozenset[str] = DEFAULT_IGNORE_EXTS
    ignore_files: tuple[str, ...] = ()  # patterns of file names (`*(Beta)*`)
    dry_run: bool = False


@dataclass
class ScanReport:
    """Result of a scan."""

    device: str
    root: Path
    dry_run: bool
    status: str = "done"  # done | cancelled
    volume_key: str | None = None
    scan_id: int | None = None
    seen: int = 0
    new: int = 0
    changed: int = 0
    unchanged: int = 0
    removed: int = 0
    retried: int = 0  # they had an error in the previous scan
    errors: int = 0
    hashed_bytes: int = 0
    total_bytes: int = 0
    by_system: Counter[str] = field(default_factory=Counter)
    by_kind: Counter[str] = field(default_factory=Counter)
    error_samples: list[str] = field(default_factory=list)
    walk_errors: int = 0  # folders that were not readable
    ignored_by: Counter[str] = field(default_factory=Counter)  # extension or reason → files
    skipped_dirs: Counter[str] = field(default_factory=Counter)  # name of the folder → how many
    unfollowed: list[tuple[str, str]] = field(default_factory=list)  # link → reason

    @property
    def ignored(self) -> int:
        """Files that the scan did not read, for any reason."""
        return sum(self.ignored_by.values())


@dataclass(frozen=True, slots=True)
class _Entry:
    path: Path
    relpath: str
    size: int
    mtime_ns: int
    system: str | None


class Scanner:
    """Scan a folder and update the catalog."""

    def __init__(
        self,
        conn: sqlite3.Connection | None,
        options: ScanOptions,
        logger: logging.Logger,
    ) -> None:
        if not options.device.strip():
            raise ScanError("Give a name to the device (--device).")
        if not options.dry_run and conn is None:
            raise ScanError("A real scan needs an open catalog.")
        self.conn = conn
        self.opts = options
        self.log = logger

    # ── walk ──────────────────────────────────────────────────────────

    def _system_for(self, relpath: str) -> str | None:
        """System of the folder; a name that is not UTF-8 is read as cp1252/latin-1 (systems)."""
        if self.opts.system:
            system = system_for_folder(self.opts.system, self.opts.aliases)
        else:
            parts = relpath.split("/")
            if len(parts) < 2:
                return None
            system = system_for_folder(parts[0], self.opts.aliases)
        return printable(system)

    def walk(self, root: Path, report: ScanReport) -> Iterator[_Entry]:
        """
        Candidate files in `root`, without the ignored folders and extensions.

        What is left out goes to the report. Links are followed (games on the SD card), but not the
        ones to a folder that this scan reads already: a loop, or the same game two times.
        """
        trees = [root.resolve()]
        skip_dir = name_matcher(self.opts.ignore_dirs)
        skip_file = name_matcher(self.opts.ignore_files)

        def unreadable(exc: OSError) -> None:
            # Folder that was not readable (bad SD card, permission): it counts as an error, and the
            # end of the scan does not remove its contents from the catalog.
            report.walk_errors += 1
            self._note_error(report, f"{exc.filename}: {exc.strerror or exc}")

        for dirpath, dirnames, filenames in os.walk(root, onerror=unreadable, followlinks=True):
            here = Path(dirpath)
            entered = []
            for name in sorted(dirnames):
                if name.startswith(".") or skip_dir(name):
                    report.skipped_dirs[printable(name)] += 1
                elif self._follow(here / name, trees, root, report):
                    entered.append(name)
            dirnames[:] = entered
            tracks = self._cue_tracks(here, filenames)
            for name in sorted(filenames):
                path = here / name
                if reason := self._ignored(name, tracks, skip_file):
                    report.ignored_by[reason] += 1
                    continue
                st = self._stat(path, trees, root, report)
                if st is None:
                    continue
                # A name in latin-1 from an old copy also goes in (db.path_to_db).
                relpath = path.relative_to(root).as_posix()
                yield _Entry(path, relpath, st.st_size, st.st_mtime_ns, self._system_for(relpath))

    def _stat(
        self, path: Path, trees: list[Path], root: Path, report: ScanReport
    ) -> os.stat_result | None:
        """The stat of a file to read; None (and the reason in the report) if it is left out."""
        try:
            st = path.stat()
        except OSError as exc:
            if path.is_symlink():
                report.unfollowed.append((path.relative_to(root).as_posix(), BROKEN_LINK))
            else:
                self._note_error(report, f"{path}: {exc}")
            return None
        if not stat.S_ISREG(st.st_mode):
            # FIFO, socket, device: the read of a FIFO would not end.
            report.ignored_by["special"] += 1
            return None
        if path.is_symlink() and _inside_any(path.resolve(), trees):
            report.ignored_by["duplicate links"] += 1
            return None
        return st

    def _ignored(self, name: str, tracks: set[str], skip_file: Callable[[str], bool]) -> str | None:
        """Why the file is left out (extension or rule); None: it is read."""
        if name.startswith("."):
            return "hidden"
        if skip_file(name):
            return "catalog.ignore_files"
        ext = PurePath(name).suffix.lower()
        if ext not in self.opts.ignore_exts or is_cartridge_image(name):
            return None
        return None if name.casefold() in tracks else ext

    @staticmethod
    def _cue_tracks(folder: Path, filenames: list[str]) -> set[str]:
        """Tracks named by the CUE/GDI of the folder: their .ogg or .wav is a part of the game."""
        tracks: set[str] = set()
        for name in filenames:
            if PurePath(name).suffix.lower() in INDEX_EXTS and (folder / name).is_file():
                with suppress(OSError):  # the CUE itself gives an error when it is identified
                    refs = read_index_refs(folder / name)
                    tracks.update(PurePath(r).name.casefold() for r in refs)
        return tracks

    @staticmethod
    def _follow(path: Path, trees: list[Path], root: Path, report: ScanReport) -> bool:
        """Go into this folder? For a link, only if it does not go to what is already read."""
        if not path.is_symlink():
            return True
        target = path.resolve()
        if _inside_any(target, trees) or any(t.is_relative_to(target) for t in trees):
            why = f"it points to a folder that this scan reads already: {target}"
            report.unfollowed.append((path.relative_to(root).as_posix(), why))
            return False
        trees.append(target)
        return True

    # ── run ───────────────────────────────────────────────────────────────

    def run(self) -> ScanReport:
        """
        Do the scan.

        Raises:
            ScanError: the folder does not exist.
        """
        root = self.opts.root.expanduser().resolve()
        if not root.is_dir():
            raise ScanError(f"Cannot find the folder: {root}")
        asked = root
        if self.opts.detect_root and not self.opts.system:
            root = self._detect(asked)

        report = ScanReport(device=self.opts.device, root=root, dry_run=self.opts.dry_run)
        if self.opts.dry_run:
            for entry in self.walk(root, report):
                self._count(report, entry)
            return report

        if self.conn is None:
            raise RuntimeError("invalid internal state: self.conn is None")
        with scan_lock(self.conn):
            volume_id = self._prepare_volume(root, report)
            if root != asked:
                self._forget_parent(self.conn, asked)
            try:
                self._scan(root, volume_id, report)
            except KeyboardInterrupt:
                report.status = "cancelled"
                self.conn.commit()
                self.log.warning("The scan stopped. Nothing was removed from the catalog.")
            except Exception:
                report.status = "failed"
                self.conn.commit()
                raise
            finally:
                self._finish(volume_id, report)
        return report

    def _count(self, report: ScanReport, entry: _Entry) -> None:
        report.seen += 1
        report.total_bytes += entry.size
        report.by_system[entry.system or "(root)"] += 1
        report.by_kind[kind_of(entry.path)] += 1

    def _note_error(self, report: ScanReport, message: str) -> None:
        report.errors += 1
        if len(report.error_samples) < 20:
            report.error_samples.append(message)

    # ── banco ─────────────────────────────────────────────────────────────

    def _prepare_volume(self, root: Path, report: ScanReport) -> int:
        conn = self.conn
        if conn is None:
            raise RuntimeError("invalid internal state: conn is None")
        info = volume_info(root)
        key = info.key_for(root)
        report.volume_key = key
        with conn:
            conn.execute(
                "INSERT INTO device (name, created_at) VALUES (?, ?) ON CONFLICT(name) DO NOTHING",
                (self.opts.device, time.time()),
            )
            device_id = conn.execute(
                "SELECT id FROM device WHERE name = ?", (self.opts.device,)
            ).fetchone()[0]
            self._migrate_volume_key(conn, device_id, info, root, key)
            conn.execute(
                "INSERT INTO volume (device_id, key, uuid, label, fs_type, root, system_forced)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(device_id, key) DO UPDATE SET uuid = excluded.uuid,"
                " label = excluded.label, fs_type = excluded.fs_type, root = excluded.root,"
                " system_forced = excluded.system_forced",
                (
                    device_id,
                    path_to_db(key),
                    info.uuid,
                    info.label,
                    info.fs_type,
                    path_to_db(str(root)),
                    self.opts.system,
                ),
            )
            volume_id: int = conn.execute(
                "SELECT id FROM volume WHERE device_id = ? AND key = ?",
                (device_id, path_to_db(key)),
            ).fetchone()[0]
            report.scan_id = conn.execute(
                "INSERT INTO scan (volume_id, started_at, status) VALUES (?, ?, 'running')",
                (volume_id, time.time()),
            ).lastrowid
        return volume_id

    def _detect(self, asked: Path) -> Path:
        """The folder of ROMs in `asked`, and the message that tells which one it is."""
        root = detect_roms_root(asked)
        if root != asked:
            self.log.info(f"Found the folder of ROMs: {root}")
        elif other := roms_folder_inside(asked):
            self.log.warning(
                f"There is a different folder of ROMs in {other}, but {asked} also has "
                f"folders of systems. Thus the scan is of {asked}. If the games are only in "
                "the other folder, scan that folder."
            )
        return root

    def _forget_parent(self, conn: sqlite3.Connection, asked: Path) -> None:
        """
        Remove from the catalog an old scan of the folder above.

        It has the same files with the incorrect system ("roms"), and the diff would count them
        again. Only rows of the catalog: no file of the user is changed.
        """
        with conn:
            gone = conn.execute(
                "DELETE FROM volume WHERE key = ?"
                " AND device_id = (SELECT id FROM device WHERE name = ?)",
                (path_to_db(volume_info(asked).key_for(asked)), self.opts.device),
            ).rowcount
        if gone:
            self.log.info(
                f"The old scan of {asked} was removed from the catalog (this scan replaces it)."
            )

    @staticmethod
    def _migrate_volume_key(
        conn: sqlite3.Connection, device_id: int, info: VolumeInfo, root: Path, key: str
    ) -> None:
        """
        A volume with the old key (without FSROOT) gets the new one, with its rows.

        Only when the old key is of this folder: a mount at the root of the file system (the usual
        case), or the same folder as the last scan. The old key of a bind mount or of a different
        subvolume can be of a different folder: it stays as it is.
        """
        legacy = info.legacy_key_for(root)
        if legacy is None:
            return
        conn.execute(
            "UPDATE volume SET key = ? WHERE device_id = ? AND key = ? AND (? OR root = ?)"
            " AND NOT EXISTS (SELECT 1 FROM volume WHERE device_id = ? AND key = ?)",
            (
                path_to_db(key),
                device_id,
                path_to_db(legacy),
                info.whole_fs,
                path_to_db(str(root)),
                device_id,
                path_to_db(key),
            ),
        )

    def _scan(self, root: Path, volume_id: int, report: ScanReport) -> None:  # noqa: C901, PLR0912, PLR0915 — long function that existed; a split needs tests for each branch (pending)
        conn = self.conn
        if conn is None:
            raise RuntimeError("invalid internal state: conn is None")
        if report.scan_id is None:
            raise RuntimeError("invalid internal state: report.scan_id is None")
        existing: dict[str, sqlite3.Row] = {
            path_from_db(row["relpath"]): row
            for row in conn.execute(
                "SELECT id, relpath, size, mtime_ns, hash_quality, system, error FROM file"
                " WHERE volume_id = ?",
                (volume_id,),
            )
        }

        work: list[tuple[_Entry, int | None]] = []
        unchanged: list[int] = []
        retried: set[int] = set()
        for entry in self.walk(root, report):
            self._count(report, entry)
            row = existing.get(entry.relpath)
            if row is None:
                work.append((entry, None))
                continue
            # It had an error the last time: try again (7-Zip can be installed now).
            failed = bool(row["error"])
            same = row["size"] == entry.size and row["mtime_ns"] == entry.mtime_ns
            upgrade = self.opts.force_full and row["hash_quality"] == "quick"
            if same and not upgrade and not self.opts.rescan and not failed:
                unchanged.append(row["id"])
                if row["system"] != entry.system:
                    conn.execute(
                        "UPDATE file SET system = ? WHERE id = ?", (entry.system, row["id"])
                    )
            else:
                work.append((entry, row["id"]))
                if same and failed:
                    retried.add(row["id"])

        report.unchanged = len(unchanged)
        for i in range(0, len(unchanged), 500):
            chunk = unchanged[i : i + 500]
            conn.execute(
                f"UPDATE file SET last_seen_scan = ? WHERE id IN ({','.join('?' * len(chunk))})",  # noqa: S608 — only ? placeholders and a fixed WHERE; no data of the user in the SQL
                (report.scan_id, *chunk),
            )
        conn.commit()

        if work:
            self.log.info(f"{len(work)} file(s) to identify, {len(unchanged)} with no change.")
        max_bytes = self.opts.full_hash_max_mb * MIB

        def _identify(item: tuple[_Entry, int | None]) -> FileReport:
            return identify(
                item[0].path, full_hash_max_bytes=max_bytes, force_full=self.opts.force_full
            )

        done = 0
        noted = time.monotonic()
        with ThreadPoolExecutor(max_workers=max(1, self.opts.threads)) as pool:
            for (entry, old_id), result in zip(work, pool.map(_identify, work), strict=True):
                self._store(volume_id, report.scan_id, entry, result)
                if old_id is None:
                    report.new += 1
                elif old_id in retried:
                    report.retried += 1
                else:
                    report.changed += 1
                report.hashed_bytes += result.hashed_bytes
                if result.error:
                    self._note_error(report, f"{entry.relpath}: {result.error}")
                done += 1
                if done % COMMIT_EVERY == 0:
                    conn.commit()
                if done % PROGRESS_EVERY == 0 or time.monotonic() - noted >= PROGRESS_EVERY_S:
                    noted = time.monotonic()
                    self.log.info(
                        f"Identified {done}/{len(work)} ({report.hashed_bytes / MIB:.0f} MB read)"
                    )
        conn.commit()

        self._prune_and_link(conn, volume_id, report, existing)

    def _prune_and_link(
        self,
        conn: sqlite3.Connection,
        volume_id: int,
        report: ScanReport,
        existing: dict[str, sqlite3.Row],
    ) -> None:
        """Remove what is missing from the volume (if all folders were read); connect tracks to
        CUE/GDI/M3U."""
        offline = [
            link
            for link, why in report.unfollowed
            if why == BROKEN_LINK and any(PurePath(r).is_relative_to(link) for r in existing)
        ]
        with conn:
            if offline:
                self.log.warning(
                    f"Link without a target: {', '.join(printable(x) for x in offline)}. If "
                    "the disk is off, mount it and scan again. If the target does not exist "
                    "now, delete the link. This scan removed nothing from the catalog."
                )
            elif report.walk_errors:
                # A folder was not readable: what is "missing" can be in it.
                self.log.warning(
                    f"{report.walk_errors} folder(s) could not be read. This scan removed "
                    "nothing from the catalog."
                )
            elif report.seen == 0 and existing:
                # Network folder not mounted, or disk removed: the root exists, but it is empty.
                self.log.warning(
                    f"The folder {report.root} is empty, but the catalog had files from it. "
                    "Nothing was removed. Make sure that the disk or the network folder is "
                    "mounted."
                )
            else:
                report.removed = conn.execute(
                    "DELETE FROM file WHERE volume_id = ? AND last_seen_scan <> ?",
                    (volume_id, report.scan_id),
                ).rowcount
            conn.execute(
                "UPDATE file SET group_relpath = ("
                " SELECT owner.relpath FROM file_ref r JOIN file owner ON owner.id = r.file_id"
                " WHERE owner.volume_id = file.volume_id AND r.ref_relpath = file.relpath"
                " LIMIT 1) WHERE volume_id = ?",
                (volume_id,),
            )

    def _store(self, volume_id: int, scan_id: int, entry: _Entry, result: FileReport) -> None:
        conn = self.conn
        if conn is None:
            raise RuntimeError("invalid internal state: conn is None")
        values: dict[str, Any] = {
            "volume_id": volume_id,
            "relpath": path_to_db(entry.relpath),
            "system": entry.system,
            "size": entry.size,
            "mtime_ns": entry.mtime_ns,
            "kind": result.kind,
            "crc32": result.crc32,
            "sha1": result.sha1,
            "fingerprint": result.fingerprint,
            "hash_quality": result.hash_quality,
            "scan": scan_id,
            "error": printable(result.error) if result.error else None,
        }
        conn.execute(
            "INSERT INTO file (volume_id, relpath, system, size, mtime_ns, kind, crc32, sha1,"
            " fingerprint, hash_quality, last_seen_scan, error)"
            " VALUES (:volume_id, :relpath, :system, :size, :mtime_ns, :kind, :crc32, :sha1,"
            " :fingerprint, :hash_quality, :scan, :error)"
            " ON CONFLICT(volume_id, relpath) DO UPDATE SET system = excluded.system,"
            " size = excluded.size, mtime_ns = excluded.mtime_ns, kind = excluded.kind,"
            " crc32 = excluded.crc32, sha1 = excluded.sha1, fingerprint = excluded.fingerprint,"
            " hash_quality = excluded.hash_quality, last_seen_scan = excluded.last_seen_scan,"
            " error = excluded.error",
            values,
        )
        file_id = conn.execute(
            "SELECT id FROM file WHERE volume_id = ? AND relpath = ?",
            (volume_id, path_to_db(entry.relpath)),
        ).fetchone()[0]
        conn.execute("DELETE FROM member WHERE file_id = ?", (file_id,))
        conn.execute("DELETE FROM file_ref WHERE file_id = ?", (file_id,))
        if result.members:
            conn.executemany(
                "INSERT INTO member (file_id, name, size, crc32, sha1) VALUES (?, ?, ?, ?, ?)",
                [(file_id, path_to_db(m.name), m.size, m.crc32, m.sha1) for m in result.members],
            )
        if result.refs:
            base = posixpath.dirname(entry.relpath)
            conn.executemany(
                "INSERT INTO file_ref (file_id, ref_relpath) VALUES (?, ?)",
                [
                    (file_id, path_to_db(posixpath.normpath(posixpath.join(base, ref))))
                    for ref in result.refs
                ],
            )

    def _finish(self, volume_id: int, report: ScanReport) -> None:
        conn = self.conn
        if conn is None:
            raise RuntimeError("invalid internal state: conn is None")
        with conn:
            conn.execute(
                "UPDATE scan SET finished_at = ?, status = ?, files_seen = ?, files_new = ?,"
                " files_changed = ?, files_removed = ?, bytes_hashed = ?, errors = ?"
                " WHERE id = ?",
                (
                    time.time(),
                    report.status,
                    report.seen,
                    report.new,
                    report.changed,
                    report.removed,
                    report.hashed_bytes,
                    report.errors,
                    report.scan_id,
                ),
            )
            if report.status == "done":
                conn.execute(
                    "UPDATE volume SET last_scan_id = ? WHERE id = ?", (report.scan_id, volume_id)
                )
