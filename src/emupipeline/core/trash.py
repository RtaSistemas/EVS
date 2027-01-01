"""
Folder of kept files: the only place that discards files of the user (EVS-WO-001 T2; its place comes
from EVS-WO-004 T1, decision D21).

- The file is **moved**, never copied, to `.emupipeline-original/` **in the folder of the file**:
  the same folder, the same disk, and the change is a rename (example: an ISO of 4 GB on an external
  disk stays there).
- The folder gets an empty `noload.txt`: ES-DE (≥ 3.1.0) does not load a subfolder with this file.
  Without it, the hidden folder would be in the menu (D16).
- It contains `<run_id>/files/<name>` and `<run_id>/manifest.jsonl`, with one line for each file:
  source, trash_path, step, reason, sha256, size, time. There is also `replaced_by` (path, size, and
  date of the output) when a different file replaced it (kof97.avi → kof97.mp4). For a write in
  place (mslug.mp4 encoded again), it is the same path with the size and the date of the new output.
  A restore keeps this output (if it is still the written one) before it puts the original back.
- Old runs (`.emupipeline-trash/`, `$XDG_DATA_HOME/emupipeline/trash/`) can still be listed,
  restored, and deleted.
- The local database (`core/state.py`) records where each folder of kept files is, thus
  `emupipeline trash list|restore|purge` find all of them.
- Nothing is deleted here. An old version could delete permanently (empty `trash_path` in the
  manifest): list and restore still tell which ones.
- The space comes back only with `emupipeline trash purge`.
"""

from __future__ import annotations

import errno
import json
import math
import os
import shutil
import threading
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core import runlock, state
from emupipeline.core.hashing import file_sha256

if TYPE_CHECKING:
    from collections.abc import Callable

ORIGINALS_DIRNAME = ".emupipeline-original"
NOLOAD = "noload.txt"  # ES-DE skips the subfolder that has this file
# Run folders that purge can delete: the current one and the ones of the old trash.
RUN_PARENTS = (ORIGINALS_DIRNAME, ".emupipeline-trash", "trash")
MANIFEST = "manifest.jsonl"
FILES = "files"

_manifest_lock = threading.Lock()


class TrashError(RuntimeError):
    """The discard was not possible; the source file did not change."""


@dataclass
class TrashSummary:
    """Totals of a run."""

    files: int = 0
    bytes: int = 0
    trash_dirs: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "files": self.files,
            "bytes": self.bytes,
            "trash_dirs": sorted(self.trash_dirs),
        }


class Trash:
    """Kept files of a run (one `run_id`)."""

    def __init__(self, base_dir: Path, run_id: str) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.run_id = run_id
        self.summary = TrashSummary()
        self._lock = threading.Lock()
        self._registered: set[str] = set()
        self._reserved: set[str] = set()

    # ── location ─────────────────────────────────────────────────────────

    @staticmethod
    def root_for(path: Path) -> tuple[Path, Path]:
        """The folder of kept files of `path` and the anchor of the relative path (its folder)."""
        folder = Path(path).absolute().parent
        return folder / ORIGINALS_DIRNAME, folder

    @staticmethod
    def _mark(root: Path) -> None:
        """Make the folder with the noload.txt (ES-DE does not show it). The parent folder is the
        one of the file."""
        root.mkdir(exist_ok=True)
        (root / NOLOAD).touch()

    # ── discard ──────────────────────────────────────────────────────────

    def discard(
        self,
        path: Path,
        *,
        step: str,
        reason: str,
        replaced_by: Path | None = None,
        written: Path | None = None,
    ) -> Path:
        """
        Move `path` to the folder of kept files and record it.

        `replaced_by`: the output with a different name that replaced `path` (kof97.avi →
        kof97.mp4). The manifest records its path, size, and date; a restore keeps it before it puts
        the original back, if it is still the written file.

        `written`: the file (still temporary) that replaces `path` with the same name (write in
        place). The manifest records in `replaced_by` the same path with its size and date; not
        valid together with `replaced_by`.

        Return the path in the folder of kept files.

        Raises:
            TrashError: the file could not be moved on the same disk; nothing changed.
        """
        if replaced_by is not None and written is not None:
            raise ValueError("discard: use replaced_by or written, not the two")
        path = Path(path).absolute()
        if not path.is_file() and not path.is_symlink():
            raise TrashError(f"Not a file: {path}")
        size = path.lstat().st_size
        digest = file_sha256(path) if path.is_file() else ""
        root, anchor = self.root_for(path)
        run_dir = root / self.run_id
        self._mark(root)
        trash_path = self._free_name(run_dir / FILES / path.relative_to(anchor))
        trash_path.parent.mkdir(parents=True, exist_ok=True)
        entry: dict[str, Any] = {
            "source": str(path),
            "trash_path": str(trash_path),
            "step": step,
            "reason": reason,
            "sha256": digest,
            "size": size,
            "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        if replaced_by is not None or written is not None:
            out = Path(replaced_by).absolute() if replaced_by is not None else path
            # Size and date: a check without a new read of a video of some GB. The change with a
            # rename (atomic_write) keeps the ones of the temporary file.
            st = (out if written is None else Path(written)).lstat()
            entry["replaced_by"] = {
                "path": str(out),
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
            }
        # Record before the change: an original that moves without a line in the manifest is lost
        # from list/restore/purge (a kill between the move and the record lost it). The index
        # (state.db) also comes first. A line without a kept file (kill before the move) has no
        # effect: restore counts it as `already`.
        self._register(run_dir)
        try:
            self._write_manifest(run_dir, entry)
        except Exception as exc:
            raise TrashError(
                f"{path} was not moved: cannot record it in the folder of kept files: {exc}"
            ) from exc

        try:
            self._move(path, trash_path, root)
        except TrashError:
            # It did not move: the line is canceled (list/restore ignore it).
            with suppress(OSError):
                self._write_manifest(run_dir, {"cancelled": str(trash_path)})
            raise

        with self._lock:
            self.summary.files += 1
            self.summary.bytes += size
            self.summary.trash_dirs.add(str(run_dir))
        return trash_path

    @staticmethod
    def _move(path: Path, trash_path: Path, root: Path) -> None:
        """Move on the same disk; any error becomes a TrashError (the file stays in its place)."""
        try:
            path.replace(trash_path)
        except OSError as exc:
            if exc.errno == errno.EXDEV:
                raise TrashError(
                    f"{path} and the folder of kept files {root} are on different disks; the "
                    "file was not changed."
                ) from exc
            raise TrashError(f"Cannot move {path} to the folder of kept files: {exc}") from exc

    def _free_name(self, wanted: Path) -> Path:
        """The same file, discarded two times in the run, gets the suffix .1, .2…"""
        with self._lock:
            candidate = wanted
            n = 1
            while candidate.exists() or str(candidate) in self._reserved:
                candidate = wanted.with_name(f"{wanted.name}.{n}")
                n += 1
            self._reserved.add(str(candidate))
            return candidate

    def _write_manifest(self, run_dir: Path, entry: dict[str, Any]) -> None:
        run_dir.mkdir(exist_ok=True)  # in the folder of kept files, already made by _mark
        line = json.dumps(entry, ensure_ascii=False)  # pragma: no mutate — None is also false
        try:
            data = (line + "\n").encode("utf-8")
        except UnicodeEncodeError:
            # A name that is not UTF-8 (example: latin-1 of an old disk): os.fsdecode leaves
            # surrogates (\udce9). In ASCII, json writes them as \udce9 and reads them back.
            text = json.dumps(entry) + "\n"
            data = text.encode("ascii")  # pragma: no mutate — "ASCII" is the same codec
        with _manifest_lock, (run_dir / MANIFEST).open("a+b") as fh:
            end = fh.seek(0, os.SEEK_END)
            if end:
                fh.seek(end - 1)
                if fh.read() != b"\n":
                    data = (
                        b"\n" + data
                    )  # a line cut by a power failure: do not write on the same line
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())

    def _register(self, run_dir: Path) -> None:
        key = str(run_dir)
        if key in self._registered:
            return
        with state.connect(self.base_dir) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO trash_dirs (run_id, trash_dir, created) VALUES (?, ?, ?)",
                (self.run_id, key, time.strftime("%Y-%m-%dT%H:%M:%S")),
            )
        self._registered.add(key)  # pragma: no mutate — cache: without it, it only records again


# ---------------------------------------------------------------------------
# list / restore / purge
# ---------------------------------------------------------------------------


@dataclass
class RunInfo:
    """A run with kept files."""

    run_id: str
    created: str
    trash_dirs: list[Path]
    files: int = 0
    bytes: int = 0
    permanent: int = 0
    missing_dirs: list[Path] = field(default_factory=list)
    damaged_lines: int = 0
    """Lines of the manifest that are not readable (example: power failure during the write):
    skipped."""


def _good_entry(entry: object) -> bool:
    """Line with the format that list/restore use (any other is a damaged line)."""
    if not isinstance(entry, dict) or not isinstance(entry.get("source"), str):
        return False
    if not isinstance(entry.get("trash_path"), str | None):
        return False
    if not isinstance(entry.get("size", 0), int):
        return False
    return isinstance(entry.get("sha256", ""), str)


def _output_of(entry: dict[str, Any]) -> dict[str, Any] | None:
    """The output that replaced the file (`replaced_by`), or None (old manifest or damaged record:
    restore as before)."""
    out = entry.get("replaced_by")
    if not isinstance(out, dict) or not isinstance(out.get("path"), str):
        return None
    if not isinstance(out.get("size"), int) or not isinstance(out.get("mtime_ns"), int):
        return None
    return out


def _same_output(path: Path, out: dict[str, Any]) -> bool:
    """Is `path` still the file that the run wrote (same size and same date)?"""
    st = path.lstat()
    return bool(st.st_size == out["size"] and st.st_mtime_ns == out["mtime_ns"])


def _cancel_of(entry: object) -> str | None:
    """`trash_path` that the line cancels (`{"cancelled": …}`: the move failed), or None."""
    if isinstance(entry, dict) and list(entry) == ["cancelled"]:
        value = entry["cancelled"]
        return value if isinstance(value, str) else None
    return None


def _read_manifest(run_dir: Path) -> tuple[list[dict[str, Any]], int]:
    """
    The good lines of the manifest and how many were damaged (skipped, never an error).

    A canceled line (the move failed after the record) goes out together with its cancel line.
    """
    manifest = run_dir / MANIFEST
    if not manifest.exists():
        return [], 0
    good: list[dict[str, Any]] = []
    cancelled: set[str] = set()
    damaged = 0
    for raw in manifest.read_bytes().splitlines():
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw.decode("utf-8"))
        except ValueError:  # UnicodeDecodeError and JSONDecodeError
            damaged += 1
            continue
        cancel = _cancel_of(entry)
        if cancel is not None:
            cancelled.add(cancel)
        elif _good_entry(entry) and "cancelled" not in entry:
            good.append(entry)
        else:
            damaged += 1
    return [e for e in good if e.get("trash_path") not in cancelled], damaged


def list_runs(base_dir: Path) -> list[RunInfo]:
    """Runs recorded on this computer, from the newest to the oldest."""
    runs: dict[str, RunInfo] = {}
    with state.connect(base_dir) as conn:
        rows = conn.execute(
            "SELECT run_id, trash_dir, created FROM trash_dirs ORDER BY run_id DESC"
        ).fetchall()
    for run_id, trash_dir, created in rows:
        info = runs.setdefault(run_id, RunInfo(run_id, created, []))
        d = Path(trash_dir)
        if not d.exists():
            info.missing_dirs.append(d)  # example: external disk not connected
            continue
        info.trash_dirs.append(d)
        entries, damaged = _read_manifest(d)
        info.damaged_lines += damaged
        for e in entries:
            if e.get("trash_path") is None:
                info.permanent += 1
            elif Path(e["trash_path"]).exists():
                info.files += 1
                info.bytes += int(e.get("size", 0))
    return sorted(runs.values(), key=lambda r: r.run_id, reverse=True)


@dataclass
class RestoreResult:
    """What `restore` did (or would do, with dry_run)."""

    restored: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    permanent: list[str] = field(default_factory=list)
    corrupt: list[str] = field(default_factory=list)
    superseded: list[str] = field(default_factory=list)
    """Intermediate versions (the same file kept again in the run): they stay."""
    removed_outputs: list[str] = field(default_factory=list)
    """Outputs with a different name (kof97.mp4 from kof97.avi), kept before the original came back,
    in the kept files of a run `restore-…` (you can restore them)."""
    changed_outputs: list[dict[str, str]] = field(default_factory=list)
    """`source` and `output`: the output changed after the run; nothing was deleted and the original
    did not come back (with `replace_existing`, the output is kept and the original comes back)."""
    missing_dirs: list[str] = field(default_factory=list)
    failed: list[dict[str, str]] = field(default_factory=list)
    """Files that did not come back because of an error (`source` and `reason`); the others
    continued."""
    damaged_lines: int = 0
    """Lines of the manifest that are not readable: skipped."""


def restore(
    base_dir: Path,
    run_id: str,
    *,
    dry_run: bool = False,
    replace_existing: bool = False,
) -> RestoreResult:
    """Put the files of `run_id` back in their source places (see `_restore`).

    A real restore changes files: it holds the lock of the library (core.runlock), and refuses with
    `RunInProgress` if a run changes the same files.
    """
    if dry_run:
        return _restore(base_dir, run_id, dry_run=True, replace_existing=replace_existing)
    with runlock.hold(base_dir, f"restore of {run_id}"):
        return _restore(base_dir, run_id, dry_run=False, replace_existing=replace_existing)


def _restore(
    base_dir: Path,
    run_id: str,
    *,
    dry_run: bool,
    replace_existing: bool,
) -> RestoreResult:
    """
    Put the files of `run_id` back in their source places.

    A file that exists at the source is not overwritten (it goes to `conflicts`), unless
    `replace_existing` is given. Then the current file goes to the kept files of a new run
    `restore-<run_id>-…` and the original comes back. The SHA-256 is checked before the move; a file
    that is different from the record does not come back.

    The same file, kept more than one time in the run (preset and then upscale): only the first
    entry is the original. The others are intermediate versions; they stay kept and go to
    `superseded`. If not, they would overwrite the original that came back.

    A file that an output replaced (`replaced_by`: with a different name, kof97.avi → kof97.mp4, or
    with the same one, mslug.mp4 encoded again in place): before it comes back, the output goes to
    the kept files of the run `restore-…` (`removed_outputs`). This occurs if the output is still
    the written file (size and date) and the original does come back. An output that changed later
    goes to `changed_outputs` and stays, with the original kept (with `replace_existing`, the output
    is kept and the original comes back). This is also valid for the output of an intermediate
    version (preset on the PNG and then WebP).

    Chain in the same run (a.png → a.webp in convert, and a.webp written again in the upscale): a
    line with a file that is a previous output of the run belongs to the run (intermediate). It does
    not come back (`superseded`), and the current output is checked against the last write. Without
    the identity of this write (old manifest), the chain belongs to the run: the output goes to the
    kept files `restore-…` (it is never deleted).

    A file with an error (disk, permission) goes to `failed` with the reason. The others continue,
    and the partial result is returned (what was restored is not lost).
    """
    from emupipeline.core.run_context import new_run_id

    result = RestoreResult()
    runs = {r.run_id: r for r in list_runs(base_dir)}
    info = runs.get(run_id)
    if info is None:
        raise TrashError(f"Cannot find the run {run_id} in the kept files of this computer.")
    result.missing_dirs = [str(d) for d in info.missing_dirs]
    result.damaged_lines = info.damaged_lines
    swap: Trash | None = None

    def put_aside(source: Path) -> None:
        """The current file at the source goes to the kept files of a run `restore-…`."""
        nonlocal swap
        if swap is None:
            swap = Trash(base_dir, f"restore-{run_id}-{new_run_id()}")
        swap.discard(source, step="trash restore", reason=f"restore of {run_id}")

    entries = [e for run_dir in info.trash_dirs for e in _read_manifest(run_dir)[0]]
    outputs, intermediate = _run_outputs(entries)
    states = _held_states([e for i, e in enumerate(entries) if i not in intermediate], result)
    blocked, freed = _put_outputs_aside(
        outputs,
        states,
        result,
        dry_run=dry_run,
        replace_existing=replace_existing,
        put_aside=put_aside,
    )

    seen: set[str] = set()
    for i, e in enumerate(entries):
        source = Path(e["source"])
        if i in intermediate or str(source) in seen:
            result.superseded.append(str(source))
            continue
        seen.add(str(source))
        state = states.get(str(source))
        if state is None or str(source) in blocked:
            continue  # already in `failed` or `changed_outputs`
        try:
            buckets = _restore_entry(
                e,
                state,
                dry_run=dry_run,
                replace_existing=replace_existing,
                put_aside=put_aside,
                freed=freed,
            )
        except (OSError, TrashError) as exc:
            # A file that does not come back does not lose what came back: continue and report.
            result.failed.append({"source": str(source), "reason": str(exc)})
            continue
        for bucket in buckets:
            getattr(result, bucket).append(str(source))
    return result


def _held_states(entries: list[dict[str, Any]], result: RestoreResult) -> dict[str, str]:
    """State of the original of each file (its first line; the others are intermediate). A read
    error goes to `failed`, and the file is left out."""
    states: dict[str, str] = {}
    seen: set[str] = set()
    for e in entries:
        source = e["source"]
        if source in seen:
            continue
        seen.add(source)
        try:
            states[source] = _held_state(e)
        except OSError as exc:
            result.failed.append({"source": source, "reason": str(exc)})
    return states


def _held_state(e: dict[str, Any]) -> str:
    """`ok` if the kept original can come back; if not, its list in the RestoreResult."""
    if e.get("trash_path") is None:
        return "permanent"
    held = Path(e["trash_path"])
    if not held.exists():
        return "already"
    if e.get("sha256") and file_sha256(held) != e["sha256"]:
        return "corrupt"
    return "ok"


def _run_outputs(
    entries: list[dict[str, Any]],
) -> tuple[dict[str, tuple[dict[str, Any] | None, str]], set[int]]:
    """
    The outputs that the run left, and the intermediate lines (indexes in `entries`).

    Output: path → (identity of the last write, or None if not recorded; the original that it
    replaces). A line with a file that is a previous output of the run is intermediate: its original
    is the one of the output.
    """
    owner: dict[str, str] = {}  # output of the run → original that it replaces
    last: dict[str, dict[str, Any] | None] = {}  # output → identity of the last write
    intermediate: set[int] = set()
    for i, e in enumerate(entries):
        source = e["source"]
        root = owner.get(source)
        out = _output_of(e)
        if root is not None:
            intermediate.add(i)
            if out is None:
                last[source] = None  # written again without a record (old manifest)
            else:
                # The new output (below) takes its place. With a different name, what is later at
                # this name is not of the run; with the same name, it is recorded again.
                del owner[source], last[source]
        else:
            root = source
        if out is not None:
            owner[out["path"]] = root
            last[out["path"]] = out
    return {path: (last[path], root) for path, root in owner.items()}, intermediate


def _put_outputs_aside(
    outputs: dict[str, tuple[dict[str, Any] | None, str]],
    states: dict[str, str],
    result: RestoreResult,
    *,
    dry_run: bool,
    replace_existing: bool,
    put_aside: Callable[[Path], None],
) -> tuple[set[str], set[str]]:
    """
    Keep the outputs with a different name when their originals come back.

    Return (originals that do not come back because the output did not move, outputs that moved).
    """
    blocked: set[str] = set()
    freed: set[str] = set()
    for path, (out, source) in outputs.items():
        if states.get(source) != "ok":
            continue  # the original does not come back: the output stays
        if path != source and os.path.lexists(source) and not replace_existing:
            continue  # a different file in the place of the original: it does not come back
        if not os.path.lexists(path):
            continue
        if out is not None and not replace_existing and not _same_output(Path(path), out):
            result.changed_outputs.append({"source": source, "output": path})
            blocked.add(source)
            continue
        try:
            if not dry_run:
                put_aside(Path(path))
        except (OSError, TrashError) as exc:
            result.failed.append({"source": path, "reason": str(exc)})
            blocked.add(source)
            continue
        result.removed_outputs.append(path)
        freed.add(path)
    return blocked, freed


def _restore_entry(
    e: dict[str, Any],
    state: str,
    *,
    dry_run: bool,
    replace_existing: bool,
    put_aside: Callable[[Path], None],
    freed: set[str],
) -> tuple[str, ...]:
    """Put one file back; tell which lists of the RestoreResult it goes to.

    `freed`: outputs already kept (in a simulation, still in place): they do not count as in use.
    """
    if state != "ok":
        return (state,)
    source = Path(e["source"])
    held = Path(e["trash_path"])
    buckets: tuple[str, ...] = ("restored",)
    if (source.exists() or source.is_symlink()) and str(source) not in freed:
        if not replace_existing:
            return ("conflicts",)
        if not dry_run:
            put_aside(source)
        buckets = ("replaced", "restored")
    if not dry_run:
        source.parent.mkdir(parents=True, exist_ok=True)
        held.replace(source)
    return buckets


def _drop_if_empty(root: Path) -> None:
    """Delete the folder of kept files that has only the noload.txt (the last run went out)."""
    if root.name == ORIGINALS_DIRNAME and {p.name for p in root.iterdir()} <= {NOLOAD}:
        (root / NOLOAD).unlink(missing_ok=True)
        root.rmdir()


def purge(base_dir: Path, *, older_than_days: float, dry_run: bool = False) -> list[RunInfo]:
    """Delete permanently the runs older than `older_than_days` days. Return the deleted ones.

    A real delete holds the lock of the library (core.runlock), as `restore` does.

    Raises:
        TrashError: an age that is negative or is not a number (`nan` would delete all).
    """
    if not math.isfinite(older_than_days) or older_than_days < 0:
        raise TrashError(
            f"This age is not valid: {older_than_days} days. Use a number of days that is 0 "
            "or more."
        )
    if dry_run:
        return _purge(base_dir, older_than_days=older_than_days, dry_run=True)
    with runlock.hold(base_dir, "deletion of kept files"):
        return _purge(base_dir, older_than_days=older_than_days, dry_run=False)


def _purge(base_dir: Path, *, older_than_days: float, dry_run: bool) -> list[RunInfo]:
    limit = time.time() - older_than_days * 86400
    purged: list[RunInfo] = []
    for info in list_runs(base_dir):
        created = time.mktime(time.strptime(info.created, "%Y-%m-%dT%H:%M:%S"))
        if created >= limit:
            continue
        if not dry_run:
            for d in info.trash_dirs:
                # Delete only what looks like a run folder of kept files.
                if d.name != info.run_id or d.parent.name not in RUN_PARENTS:
                    raise TrashError(
                        f"{d} was not deleted: it does not look like a folder of kept files."
                    )
                shutil.rmtree(d)
                _drop_if_empty(d.parent)
                with state.connect(base_dir) as conn:
                    conn.execute(
                        "DELETE FROM trash_dirs WHERE run_id = ? AND trash_dir = ?",
                        (info.run_id, str(d)),
                    )
            # Folders on disks that are not connected stay in the index for later.
        purged.append(info)
    return purged
