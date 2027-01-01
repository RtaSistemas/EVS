"""
BaseProcessor v5 — base engine for all the steps.

Differences from v4:
  - ExecutionMode in the constructor (not a monkey-patch of the class)
  - Optional AuditReport
  - _executor_type for each subclass (THREAD or PROCESS)
  - Control of CPU oversubscription for external tools
  - dry_run stays as a shortcut for the DRY_RUN mode
"""

from __future__ import annotations

import contextvars
import itertools
import logging
import os
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from collections import Counter
from concurrent.futures import (
    FIRST_COMPLETED,
    Executor,
    Future,
    ProcessPoolExecutor,
    ThreadPoolExecutor,
    wait,
)
from contextlib import contextmanager
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from emupipeline.core import done, hashing, space
from emupipeline.core.exec import run as run_program
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.limits import exceeded
from emupipeline.core.logger import setup_logger
from emupipeline.core.metrics import StepMetrics
from emupipeline.core.paths import walk_files
from emupipeline.core.progress import (
    NOTHING_TO_DO,
    SIZE_AFTER,
    SIZE_BEFORE,
    SIZE_KEYS,
    BreakerLimits,
    FileRecord,
    ProgressTracker,
    human_duration,
    human_size,
    is_skip,
    savings_line,
    stat_label,
    write_file_report,
)
from emupipeline.core.transaction import atomic_write, remove_stale_partials
from emupipeline.core.trash import RUN_PARENTS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from emupipeline.core.dat_manager import DatMaster
    from emupipeline.core.run_context import RunContext


# Details of the file in progress in this thread (or process). `note()` writes here;
# `_safe_process()` returns them with the result. It also operates with ProcessPoolExecutor, because
# each worker has its own copy.
_file_note = threading.local()

# Results that do not count as a processed file in the metrics.
_NOT_PROCESSED = frozenset({"error", "dry_run", "audit_recorded", "not_applicable"})
# Skipped because the result that the step would give exists already: not a reason for a warning.
_ALREADY_FINE = NOTHING_TO_DO | {"skipped_exists", "skipped_codec"}
_MAX_FOLDERS = 10  # unread folders named in the summary
_MAX_NAMES = 15  # names in the summary (the report has all)
# Internal result of run_parallel: the file did not start (canceled); it is not counted.
# Files in the queue of the executor for each worker: no worker waits, and the queue stays short.
_QUEUE_PER_WORKER = 4
_NOT_STARTED = "_not_started"


def _kind_order(item: tuple[str, int]) -> tuple[bool, str]:
    """Sorted extensions; "without extension" last."""
    return not item[0].startswith("."), item[0]


@contextmanager
def _drops_the_queue(executor: Executor) -> Iterator[None]:
    """Ctrl+C: wait only for the files in progress; the ones in the queue do not start."""
    try:
        yield
    except KeyboardInterrupt:
        executor.shutdown(wait=False, cancel_futures=True)
        raise


class ExecutorType(Enum):
    THREAD = auto()  # I/O-bound: subprocess, network, disk
    PROCESS = auto()  # CPU-bound in pure Python — goes around the GIL


class BaseProcessor(ABC):
    """
    Base engine for the parallel work on files.

    Subclasses write `process_file(path) -> str` and declare the `_executor_type` for their type of
    task.
    """

    _executor_type: ExecutorType = ExecutorType.THREAD
    # Readable names of the step itself (example: {"skipped_codec": "skipped — already H.265"}). The
    # general ones are in core.progress.STAT_LABELS. Each instance copies them to
    # `self.stat_labels`, which the step can extend in __init__.
    default_stat_labels: ClassVar[dict[str, str]] = {}
    # Skipped result → why, and which option changes this (it goes to the summary of the log).
    default_skip_hints: ClassVar[dict[str, str]] = {}

    def __init__(
        self,
        name: str,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        from emupipeline.core.config import get_config
        from emupipeline.core.run_context import active_context

        # Config of the run (active RunContext, made by the Pipeline); outside a run, the config of
        # the process. It never changes in the middle of the run (T13b).
        context = active_context()
        self.name = name
        self.logger = setup_logger(name)
        self.config = context.app if context is not None else get_config()
        self._mode = mode
        self._audit = audit

        self._stats: dict[str, int] = {}
        self._stats_lock = threading.Lock()
        self._metrics: StepMetrics | None = None
        self._dat: DatMaster | None = None
        self.stat_labels: dict[str, str] = dict(type(self).default_stat_labels)
        self.skip_hints: dict[str, str] = dict(type(self).default_skip_hints)
        # What the scan saw and did not read (formats, folders): it is in the summary.
        self.notes: list[str] = []
        self._context: RunContext | None = context
        # Bytes that this step moved to the folder of kept files (the space is still in use).
        self.trashed_bytes = 0
        # Reason, if the breaker stopped the last batch (WO-001 T8).
        self.aborted_by_breaker: str | None = None
        # Reason, if there was no space and the batch stopped (failure report, item 3).
        self.aborted_no_space: str | None = None
        # True if a cancel (panel) stopped the last batch before its end.
        self.stopped_by_cancel = False
        self._tracker: ProgressTracker | None = None
        self._records: list[FileRecord] = []
        self._records_lock = threading.Lock()
        self._files_started = 0.0
        # CSV with one line for each file of the last run (None if there was none).
        self.last_file_report: Path | None = None

    # ------------------------------------------------------------------
    # Shortcuts for the mode
    # ------------------------------------------------------------------

    @property
    def dry_run(self) -> bool:
        return self._mode == ExecutionMode.DRY_RUN

    @dry_run.setter
    def dry_run(self, value: bool) -> None:
        self._mode = ExecutionMode.DRY_RUN if value else ExecutionMode.NORMAL

    @property
    def audit_mode(self) -> bool:
        return self._mode == ExecutionMode.AUDIT

    # ------------------------------------------------------------------
    # Interface for the subclasses
    # ------------------------------------------------------------------

    @abstractmethod
    def process_file(self, file_path: Path) -> str:
        """
        Process one file. Return a status string.
        Usual values: "processed" | "skipped" | "error" | "dry_run" | "audit_recorded"
        """
        ...

    def run(self, **kwargs: Any) -> None:
        """Entry point of the step; subclasses can replace it."""
        raise NotImplementedError(f"{self.__class__.__name__} must implement run()")

    # ------------------------------------------------------------------
    # Stats thread-safe
    # ------------------------------------------------------------------

    def update_stat(self, key: str, delta: int = 1) -> None:
        with self._stats_lock:
            self._stats[key] = self._stats.get(key, 0) + delta

    def reset_stats(self) -> None:
        """Set the counters to zero (for a step that can run more than one time)."""
        with self._stats_lock:
            self._stats.clear()

    def get_stats(self) -> dict[str, int]:
        with self._stats_lock:
            return dict(self._stats)

    # ------------------------------------------------------------------
    # Context of the run (WO-001 T13a)
    # ------------------------------------------------------------------

    def bind_context(self, context: RunContext) -> None:
        """Connect the step to the context of the run (called by the Pipeline)."""
        self._context = context

    @property
    def context(self) -> RunContext:
        """Context of the run; outside the Pipeline, a context of the current config."""
        if self._context is None:
            from emupipeline.core.run_context import RunContext

            self._context = RunContext.from_current_config()
        return self._context

    def discard(
        self,
        path: Path,
        reason: str,
        *,
        replaced_by: Path | None = None,
        written: Path | None = None,
    ) -> Path | None:
        """
        Discard a file of the user: it goes to the folder of kept files (WO-001 T2, WO-004).

        The only way for a step to delete or replace a file of the user. Temporary files that the
        step made do not go through here. `replaced_by`: the output with a different name that
        replaces it. `written`: the temporary file that replaces it with the same name (see
        `Trash.discard`).
        """
        size = Path(path).lstat().st_size
        held = self.context.trash.discard(
            path, step=self.name, reason=reason, replaced_by=replaced_by, written=written
        )
        if held is not None:
            with self._stats_lock:
                self.trashed_bytes += size
        return held

    # ------------------------------------------------------------------
    # Work in place (EVS-WO-005): one folder for each type of media
    # ------------------------------------------------------------------

    def replace_in_place(
        self,
        src: Path,
        dest: Path,
        write: Callable[[Path], object],
        *,
        reason: str,
        done_key: str | None = None,
    ) -> None:
        """
        Write `dest` with `write(tmp)` and keep the previous file in the folder of kept files.

        `dest` can be `src` itself, or `src` with a different extension (sf2.png → sf2.webp); then
        `src` is also kept. If `write` raises, nothing changes. The check of the output (decode) is
        in `write`.

        Record of what was done (core.done), before the output replaces the file. The new contents
        inherit the records of the previous ones (the upscale does not enlarge a picture again only
        because a preset changed it). With `done_key`, they become a result of this step. A kill
        between the write and the record made the next run process the output again (2× became 4×).
        Now, if the record fails, nothing changes; or the old file is still in place (and is done
        again).

        Before the write, check the space (`core.space`): the previous file stays next to it, thus
        the new file needs more space. Without space (with the reserve), raise `NotEnoughSpace`, and
        the batch stops.
        """
        need = int(src.stat().st_size * self.space_factor(src))
        base = Path(self.config.base_dir)
        parent = done.tracked_sha256(base, src)
        # Inherit only when the previous contents have records: the hash of the output costs a full
        # read (a video of some GB in optimize, which does not use core.done).
        if parent is not None and not done.has_records(base, parent):
            parent = None
        try:
            # Reserved during the write: the other files of the batch subtract it (core.space). The
            # previous file goes out with the identity of the new output (size and date of the
            # temporary file, which the rename keeps): a restore recognizes the unchanged output of
            # the run.
            with (
                atomic_write(
                    dest,
                    discard_existing=lambda old: self.discard(old, reason=reason, written=tmp),
                ) as tmp,
                space.reserve(dest.parent, need, writing=tmp),
            ):
                write(tmp)
                if parent is not None:
                    done.inherit(base, parent, tmp)
                if done_key is not None:
                    done.mark_done(base, self._step_id(), tmp, done_key)
        except space.NotEnoughSpace as exc:
            self._stop_for_space(str(exc))
            raise
        if dest != src and (src.exists() or src.is_symlink()):
            # A restore must know that `dest` replaced it (if not, the two stay).
            self.discard(src, reason=reason, replaced_by=dest)

    def space_factor(self, src: Path) -> float:
        """How many times the size of `src` the result can use (safe estimate)."""
        return 1.0

    def _stop_for_space(self, reason: str) -> None:
        """No space: the first reason is kept, and the batch starts no more files."""
        with self._stats_lock:
            if self.aborted_no_space is None:
                self.aborted_no_space = reason
        if self._tracker is not None:
            self._tracker.stop(reason)

    def remove_leftovers(self, files: list[Path], *, dests: Iterable[Path] = ()) -> None:
        """
        Delete, in the folders of `files`, the hidden remains of a run that was stopped (kill, power
        failure).

        Only in the real run, only names of this program, and only if older than 1 h. `dests`: the
        outputs of the step, to find also the remains with the name of the previous version.
        """
        if self._mode != ExecutionMode.NORMAL:
            return
        outs = list(dests)
        folders = sorted({f.parent for f in files})
        if n := sum(remove_stale_partials(d, legacy_dests=outs) for d in folders):
            self.logger.info(f"Removed {n} old temporary file(s) of runs that were interrupted.")

    def announce_space(self, files: list[Path]) -> None:
        """
        In simulate and audit: how much the real run writes, and how much is free.

        It is a maximum: what a step did before (core.done) is not written again.
        """
        if self._mode == ExecutionMode.NORMAL:
            return
        for need, where in space.estimate(files, self.space_factor).values():
            free = space.free_bytes(where)
            line = (
                f"Disk space: the real run writes up to {human_size(need)} in {where} "
                f"({human_size(free)} free; files that are already done do not count)"
            )
            if free - need < space.RESERVE:
                self.logger.warning(
                    f"{line}. The run can stop because the disk is full (reserve of "
                    f"{human_size(space.RESERVE)}): delete old kept files (emupipeline trash "
                    "purge) or make disk space free."
                )
            else:
                self.logger.info(line)

    def require_tools(self) -> bool:
        """
        Do the tools that the step needs (`needed_by` in the manifest) exist?

        D13: called at the start of `run()`, in each mode and before any file. If one is missing:
        one ERROR line with the installation instruction (the step ends with an error) and False.
        Never one attempt for each file until the breaker.
        """
        from emupipeline.tools.locate import missing_tool
        from emupipeline.tools.manifest import TOOLS

        step_id = self._step_id()
        problems = [msg for t in TOOLS if step_id in t.needed_by if (msg := missing_tool(t.id))]
        for msg in problems:
            self.logger.error(msg)
        return not problems

    @property
    def cancelled(self) -> bool:
        """
        Did the run get a request to stop (the Cancel button of the panel)?

        Loops of a step (`begin_files`/`record_file`) check it between two files; `run_parallel`
        checks it already. In a child process it is always False (the parent cancels).
        """
        context = self._context
        return context is not None and context.cancel.is_set()

    def _step_id(self) -> str:
        meta = getattr(type(self), "meta", None)
        return getattr(meta, "id", None) or self.name.lower()

    def already_done(self, path: Path, key: str | None = None) -> bool:
        """Is `path` already a result of this step with these settings (without `key`: with any)?"""
        return done.is_done(Path(self.config.base_dir), self._step_id(), path, key)

    def mark_done(self, path: Path, key: str) -> None:
        """Record `path` as a result of this step (the next run skips it)."""
        done.mark_done(Path(self.config.base_dir), self._step_id(), path, key)

    # ------------------------------------------------------------------
    # Transfer to child processes (ExecutorType.PROCESS)
    # ------------------------------------------------------------------

    # Attributes that do not go between processes: locks, progress, context (with the folder of kept
    # files), and the audit. They are made again in the child process; the context has the same
    # run_id and config (`_CONTEXT_SEED`).
    _NOT_PICKLED = ("_stats_lock", "_records_lock", "_tracker", "_context", "_audit")
    _CONTEXT_SEED = "_context_seed"

    def __getstate__(self) -> dict[str, Any]:
        """State for the child process, without the objects that cannot be serialized."""
        state = self.__dict__.copy()
        for key in self._NOT_PICKLED:
            state.pop(key, None)
        context = self._context
        if context is not None:
            # Without this, each file of the child made a new run (different run_id, and the config
            # was read again): `trash restore <run_id>` did not find the kept files.
            state[self._CONTEXT_SEED] = (
                context.run_id,
                context.app,
                context.base_dir,
            )
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        """Make again in the child process what __getstate__ left out."""
        seed = state.pop(self._CONTEXT_SEED, None)
        self.__dict__.update(state)
        self._stats_lock = threading.Lock()
        self._records_lock = threading.Lock()
        self._tracker = None
        self._context = None if seed is None else _rebuild_context(*seed)
        self._audit = None

    def stat_label(self, key: str) -> str:
        """Readable name of a statistic of this step."""
        return stat_label(key, self.stat_labels)

    @property
    def last_metrics(self) -> StepMetrics | None:
        """Metrics of the last run of run_parallel()."""
        return self._metrics

    # ------------------------------------------------------------------
    # Scan of a folder
    # ------------------------------------------------------------------

    def walk(
        self,
        directory: Path,
        *,
        recursive: bool = True,
        include_links: bool = False,
        on_skip: Callable[[Path], None] | None = None,
    ) -> Iterator[Path]:
        """
        Files of a folder of the user, as scan.recursive and scan.max_depth tell.

        `include_links` and `on_skip` (the folders that the scan does not go into): see
        `walk_files`.
        """
        cfg = self.config.get("scan")
        return walk_files(
            Path(directory),
            recursive=recursive and bool(getattr(cfg, "recursive", True)),
            max_depth=getattr(cfg, "max_depth", None),
            include_links=include_links,
            on_skip=on_skip,
        )

    def scan(
        self,
        directory: str | Path,
        extensions: set[str] | None = None,
        recursive: bool = True,
    ) -> list[Path]:
        directory = Path(directory).resolve()
        if not directory.exists():
            self.logger.error(f"The folder does not exist: {directory}")
            return []

        self.logger.info(f"Reading the folder: {directory}")
        files: list[Path] = []
        ignored: Counter[str] = Counter()
        folders: list[Path] = []
        broken: list[str] = []
        for p in self.walk(
            directory, recursive=recursive, include_links=True, on_skip=folders.append
        ):
            if p.is_symlink() and not p.is_file():
                if not p.exists():
                    broken.append(p.name)
            elif extensions is None or p.suffix.lower() in extensions:
                files.append(p)
            else:
                ignored[p.suffix.lower() or "no extension"] += 1

        self.logger.info(f"Found {len(files)} file(s).")
        self._note_ignored(directory, ignored, folders)
        self._note_names("Broken links, not read", broken)
        if not files:  # without files there is no summary: tell it now
            self._log_notes(logging.WARNING)
        return files

    def _note_ignored(self, root: Path, ignored: Counter[str], folders: list[Path]) -> None:
        """Keep for the summary the formats and the folders that the scan left out."""
        if ignored:
            kinds = ", ".join(f"{n} {ext}" for ext, n in sorted(ignored.items(), key=_kind_order))
            self.notes.append(f"Not read by this step: {kinds}")
        told = []
        for folder in folders:
            if folder.name in RUN_PARENTS:  # kept files: they are not a part of the library
                continue
            if folder.name.startswith("."):
                why = "hidden"
            elif folder.is_symlink():
                why = "link"
            elif not os.access(folder, os.R_OK | os.X_OK):
                why = "no permission to read"
            else:
                why = "below scan.max_depth"
            told.append(f"{folder.relative_to(root)} ({why})")
        if told:
            more = f" and {len(told) - _MAX_FOLDERS} more" if len(told) > _MAX_FOLDERS else ""
            self.notes.append(
                f"Folders that were not read: {', '.join(sorted(told)[:_MAX_FOLDERS])}{more}"
            )

    def _note_names(self, what: str, names: list[str]) -> None:
        """Keep for the summary the first names of a list (empty: nothing)."""
        if names:
            more = f" and {len(names) - _MAX_NAMES} more" if len(names) > _MAX_NAMES else ""
            self.notes.append(f"{what}: {'; '.join(names[:_MAX_NAMES])}{more}")

    def _log_notes(self, level: int = logging.INFO) -> None:
        for note in self.notes:
            self.logger.log(level, note)
        self.notes.clear()

    def unique_outputs(self, files: list[Path], dest_of: Callable[[Path], Path]) -> list[Path]:
        """
        Remove from the list the files with the same destination as another (sf2.png and sf2.jpg →
        sf2.webp).

        The file that is already the destination stays; if there is none, the first one. The others
        are skipped with a warning (rename one of them): in parallel, one would replace the other.
        """
        groups: dict[Path, list[Path]] = {}
        for path in files:
            groups.setdefault(dest_of(path), []).append(path)
        skipped: set[Path] = set()
        for dest, group in groups.items():
            chosen = dest if dest in group else group[0]
            for other in group:
                if other != chosen:
                    skipped.add(other)
                    self.logger.warning(
                        f"{other.name}: {chosen.name} also becomes {dest.name}; this file was "
                        "skipped (change the name of one of the two)."
                    )
                    self.update_stat("skipped_collision")
        return [p for p in files if p not in skipped]

    # ------------------------------------------------------------------
    # Parallel runner with a configurable executor
    # ------------------------------------------------------------------

    def _make_executor(self, n: int) -> Executor:
        # Simulate and audit use no CPU, and the audit must stay in this process (a child process
        # writes to an AuditReport that nobody reads).
        if self._executor_type == ExecutorType.PROCESS and self._mode == ExecutionMode.NORMAL:
            # Limit to cpu_count-1, to not overload the system
            safe = min(n, max(1, (os.cpu_count() or 2) - 1))
            return ProcessPoolExecutor(max_workers=safe)
        return ThreadPoolExecutor(max_workers=n)

    def run_parallel(self, files: list[Path], threads: int | None = None) -> None:
        """
        Process `files` with `process_file()` in parallel.

        Publish the progress (panel and log), count the results, add the sizes that `note()` gives,
        and write the report of the files.
        """
        if not files:
            self.logger.warning("There are no files to process.")
            return

        n_threads = threads or self.threads
        total = len(files)
        self.logger.info(f"Processing {total} file(s) with {n_threads} worker(s).")
        self._metrics = StepMetrics(step_name=self.name, files_total=total)
        tracker = self.begin_files(total)

        with self._make_executor(n_threads) as executor, _drops_the_queue(executor):
            future_map: dict[Future[tuple[str, float, dict[str, Any]]], Path] = {}
            queue = iter(files)
            pending: set[Future[tuple[str, float, dict[str, Any]]]] = set()
            while True:
                # Few in the queue at a time: to wait for all would go through the full list for
                # each file (10 thousand files: 50 million visits).
                if tracker.tripped is None and not self.cancelled:
                    room = _QUEUE_PER_WORKER * n_threads - len(pending)
                    new = {self._submit(executor, f): f for f in itertools.islice(queue, room)}
                    future_map |= new
                    pending |= new.keys()
                if not pending:
                    break
                done, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
                for fut in pending:
                    if fut.running():
                        tracker.start(str(future_map[fut]))
                for fut in done:
                    self._finish_future(future_map.pop(fut), fut)
                if tracker.tripped is not None or self.cancelled:
                    # Breaker or cancel: the ones that did not start are canceled; the ones that run
                    # end and are counted.
                    for fut in pending:
                        fut.cancel()
                    pending = {f for f in pending if not f.cancelled()}
                tracker.tick()

        self.end_files()

    def _finish_future(
        self, file_path: Path, future: Future[tuple[str, float, dict[str, Any]]]
    ) -> None:
        """Count the result of a task (one that did not start is not counted)."""
        if future.cancelled():
            return
        status, seconds, info = future.result()
        if status != _NOT_STARTED:
            self._finish_file(file_path, status, seconds, info)

    def _submit(
        self, executor: Executor, file_path: Path
    ) -> Future[tuple[str, float, dict[str, Any]]]:
        """
        Put a file in the queue of the executor.

        Threads do not inherit ContextVars: each task runs in a copy of the context of the caller
        (the active run: config, run_id). In a child process the context comes with the pickle of
        the step (__setstate__).
        """
        if isinstance(executor, ThreadPoolExecutor):
            return executor.submit(contextvars.copy_context().run, self._safe_process, file_path)
        return executor.submit(self._safe_process, file_path)

    def _safe_process(self, file_path: Path) -> tuple[str, float, dict[str, Any]]:
        """Run `process_file` and return (result, seconds, details of `note()`)."""
        _file_note.info = {}
        start = time.monotonic()
        if self.cancelled:
            # There was a request to stop after this one went into the queue: it does not start.
            _file_note.info = None
            return _NOT_STARTED, 0.0, {}
        if self.aborted_no_space is not None:
            # There was no space in this batch already: what did not start does not try (no noise in
            # the log).
            _file_note.info = None
            return "skipped_no_space", 0.0, {}
        try:
            # One file at a time in this thread: the same contents get their hash only one time
            # (already done?, triage, folder of kept files).
            with hashing.remember():
                status = self.process_file(file_path)
        except Exception as exc:
            full = space.disk_full(exc)
            if full:  # the next one would fail in the same way: the batch stops
                self._stop_for_space(full)
            self.logger.error(f"Error in {file_path.name}: {full or exc}", exc_info=not full)
            _file_note.info.setdefault("detail", f"{type(exc).__name__}: {exc}")
            status = "error"
        info: dict[str, Any] = _file_note.info
        _file_note.info = None
        return status, time.monotonic() - start, info

    # ------------------------------------------------------------------
    # Progress and report of the files
    # ------------------------------------------------------------------

    def note(
        self, *, before: int | None = None, after: int | None = None, detail: str | None = None
    ) -> None:
        """
        Details of the file in progress (call it in `process_file`).

        `before`/`after` are sizes in bytes: they go to the saved space and to the report. `detail`
        is a short text for the report (example: codec).
        """
        info = getattr(_file_note, "info", None)
        if info is None:
            return
        if before is not None:
            info["before"] = before
        if after is not None:
            info["after"] = after
        if detail is not None:
            info["detail"] = detail

    def begin_files(self, total: int) -> ProgressTracker:
        """Start to count files (steps with their own loop call this and `record_file`)."""
        with self._records_lock:
            self._records = []
        self.last_file_report = None
        self.aborted_no_space = None
        self.stopped_by_cancel = False
        self._files_started = time.monotonic()
        self._tracker = ProgressTracker(
            self.name,
            total,
            logger=self.logger,
            labels=self.stat_labels,
            breaker=self._breaker_limits(),
        )
        self.aborted_by_breaker = None
        return self._tracker

    def _breaker_limits(self) -> BreakerLimits:
        """safety.breaker of the config of the run, with the adjustment of this step (by its id)."""
        safety = getattr(self.context.config, "safety", None)
        cfg = getattr(safety, "breaker", None)
        if cfg is None:
            return BreakerLimits()
        values = {
            "enabled": cfg.enabled,
            "max_consecutive_errors": cfg.max_consecutive_errors,
            "max_error_ratio": cfg.max_error_ratio,
            "min_errors": cfg.min_errors,
        }
        meta = getattr(type(self), "meta", None)
        override = cfg.steps.get(getattr(meta, "id", ""))
        if override is not None:
            values.update(override.model_dump(exclude_none=True))
        return BreakerLimits(**values)

    @property
    def breaker_tripped(self) -> bool:
        """True if the breaker stopped the current batch."""
        return self._tracker is not None and self._tracker.tripped is not None

    def record_file(
        self,
        path: Path,
        status: str,
        *,
        seconds: float = 0.0,
        before: int | None = None,
        after: int | None = None,
        detail: str = "",
    ) -> None:
        """Record the result of a file (for steps with their own loop)."""
        info: dict[str, Any] = {"detail": detail}
        if before is not None:
            info["before"] = before
        if after is not None:
            info["after"] = after
        self._finish_file(path, status, seconds, info)

    def _finish_file(self, path: Path, status: str, seconds: float, info: dict[str, Any]) -> None:
        self.update_stat(status)
        before, after = info.get("before"), info.get("after")
        if before is not None and after is not None:
            self.update_stat(SIZE_BEFORE, int(before))
            self.update_stat(SIZE_AFTER, int(after))
        record = FileRecord(
            path=str(path),
            status=status,
            seconds=seconds,
            before=before,
            after=after,
            detail=str(info.get("detail") or ""),
        )
        with self._records_lock:
            self._records.append(record)
        if self._tracker is not None:
            self._tracker.finish(str(path), status)

    def end_files(self) -> None:
        """Close the count: metrics, summary in the log, and report of the files."""
        elapsed = time.monotonic() - self._files_started
        if self._tracker is not None:
            self._tracker.close()  # the panel keeps the counts of the summary
        tripped = self._tracker.tripped if self._tracker is not None else None
        if tripped is not None:
            done = self._tracker.snapshot()["done"] if self._tracker is not None else 0
            left = (self._tracker.total if self._tracker is not None else 0) - done
            if self.aborted_no_space is not None:
                self.logger.error(
                    f"Stopped because the disk is full: {tripped}. {left} file(s) were not "
                    "processed. Delete old kept files (emupipeline trash purge) or make disk "
                    "space free, then run again."
                )
                if self._metrics is not None:
                    self._metrics.extra["aborted_no_space"] = True
            else:
                self.aborted_by_breaker = tripped
                # Counts of the end: the files in progress at the stop end after it.
                tracker = self._tracker
                errors = tracker.errors if tracker is not None else 0
                attempted = tracker.attempted if tracker is not None else 0
                not_started = f"{left} file(s) did not start" if left else "all files started"
                self.logger.error(
                    f"aborted_by_breaker: stopped after {tripped}. At the end: {errors} "
                    f"error(s) in {attempted} file(s) tried; {not_started} (change this in "
                    "safety.breaker)."
                )
                if self._metrics is not None:
                    self._metrics.extra["aborted_by_breaker"] = True
        elif self.cancelled and self._tracker is not None:
            done = self._tracker.snapshot()["done"]
            left = self._tracker.total - done
            if left > 0:
                self.stopped_by_cancel = True
                self.logger.warning(
                    f"Cancelled: {done} of {self._tracker.total} file(s) are done; {left} "
                    "file(s) did not start (the files that are done stay as they are)."
                )
                if self._metrics is not None:
                    self._metrics.extra["cancelled"] = True
        stats = self.get_stats()
        if self._metrics:
            with self._records_lock:
                statuses = [r.status for r in self._records]
            # Processed: from the result of each file, not from the statistics (where a step also
            # counts classes, as the triage does: small, blurry…).
            self._metrics.files_processed = sum(
                1 for st in statuses if st not in _NOT_PROCESSED and not is_skip(st)
            )
            self._metrics.files_skipped = sum(v for k, v in stats.items() if is_skip(k))
            self._metrics.files_error = stats.get("error", 0)
            self._metrics.bytes_in = stats.get(SIZE_BEFORE, 0)
            self._metrics.bytes_out = stats.get(SIZE_AFTER, 0)
            self._metrics.finish()
        self._write_file_report()
        self._log_summary(elapsed)
        self._tracker = None

    def _write_file_report(self) -> None:
        """Write <step>-<date>.csv to paths.output_reports (only in the NORMAL mode)."""
        with self._records_lock:
            records = list(self._records)
        # Simulate and audit write nothing but their own reports.
        if not records or self._mode != ExecutionMode.NORMAL:
            return
        reports_raw = self.config.get("paths", "output_reports")
        if not reports_raw:
            return
        step_id = self._step_id()
        path = Path(str(reports_raw)) / f"{step_id}-{time.strftime('%Y%m%d-%H%M%S')}.csv"
        try:
            write_file_report(path, records, self.stat_labels)
            self.last_file_report = path
        except OSError as exc:
            self.logger.warning(f"Cannot write the report {path}: {exc}")

    def _log_skips(self, stats: dict[str, int]) -> None:
        """Why files were skipped, and what changes this; a warning if nothing was done."""
        for key in sorted(k for k in stats if is_skip(k) and k in self.skip_hints):
            self.logger.info(f"  → {stats[key]} {self.stat_label(key)}: {self.skip_hints[key]}")
        with self._records_lock:
            statuses = {r.status for r in self._records}
            total = len(self._records)
        if not statuses or not all(map(is_skip, statuses)):
            return
        if statuses <= _ALREADY_FINE:
            self.logger.info(f"Nothing to do: the {total} file(s) were ready already.")
        elif "skipped_no_space" not in statuses:  # the missing space was told as an error already
            self.logger.warning(
                f"Nothing was done: the {total} file(s) were skipped (see the reasons above)."
            )

    def _log_summary(self, elapsed: float) -> None:
        stats = self.get_stats()
        self.logger.info(f"--- {self.name} completed in {human_duration(elapsed)} ---")
        rows = [(self.stat_label(k), v) for k, v in sorted(stats.items()) if k not in SIZE_KEYS]
        width = max((len(label) for label, _ in rows), default=0)
        for label, v in rows:
            self.logger.info(f"  {label:<{width}} : {v}")
        self._log_skips(stats)
        self._log_notes()
        saved = savings_line(stats)
        if saved:
            self.logger.info(f"  {saved}")
        if self.trashed_bytes:
            self.logger.info(
                f"  Kept files in .emupipeline-original: {human_size(self.trashed_bytes)}. "
                "Only emupipeline trash purge makes this space free."
            )
        if self.last_file_report is not None:
            self.logger.info(f"  Report for each file: {self.last_file_report}")

    # ------------------------------------------------------------------
    # ExecutionMode helpers: less repeated code in the steps
    # ------------------------------------------------------------------

    @property
    def threads(self) -> int:
        """Workers of this run: `--threads` (context) or global.threads of the config."""
        from emupipeline.core.context import threads_override

        override = threads_override()
        return int(override or self.config.get("global", "threads", 4))

    @property
    def audit(self) -> AuditReport:
        """The AuditReport. Use it only after `_require_audit()` returns True."""
        if self._audit is None:
            raise RuntimeError("AUDIT mode needs an AuditReport")
        return self._audit

    @property
    def dat(self) -> DatMaster:
        """DatMaster in use. Use it only after `_resolve_dat()` returns True."""
        if self._dat is None:
            raise RuntimeError("DatMaster was not given")
        return self._dat

    def _require_audit(self) -> bool:
        """Return False (with an error in the log) if there is no _audit."""
        if self._audit is None:
            self.logger.error("AUDIT mode needs an AuditReport in the constructor.")
            return False
        return True

    def _audit_record(self, action: str, source: str, **kwargs: Any) -> str:
        """Guard + record + return of the status in one call.
        Return 'audit_recorded' or 'error'."""
        if not self._require_audit():
            return "error"
        self.audit.record(step=self.name, action=action, source=source, **kwargs)
        return "audit_recorded"

    # ------------------------------------------------------------------
    # Helpers that validate the input
    # ------------------------------------------------------------------

    def _resolve_dir(self, path: Any, label: str = "Folder") -> Path | None:
        """Return the resolved Path if it exists; if not, log an error and return None."""
        if not path:
            self.logger.error(f"{label} is not configured.")
            return None
        p = Path(str(path))
        if not p.exists():
            self.logger.error(f"Cannot find {label}: {p}")
            return None
        return p

    def _resolve_dat(self, dat: DatMaster | None) -> bool:
        """Join 'dat' with self._dat; return True if it is available, False if not."""
        self._dat = dat or self._dat
        if self._dat is None:
            self.logger.error("DatMaster was not given.")
            return False
        return True

    def run_subprocess(  # noqa: PLR0913 — named options; an object of options would not be clearer
        self,
        cmd: list[str],
        *,
        timeout: float | None = 3600,
        limit_key: str = "",
        src_name: str = "",
        dest: Path | None = None,
        stderr_tail: int = 400,
        retries: int = 0,
    ) -> bool:
        """Run an external cmd with the standard error handling and an optional retry.

        retries=0 (default): no retry.
        retries=N: up to N+1 attempts with an exponential wait (2^attempt s).
        `limit_key`: the field of the config that sets `timeout` (it goes into the message).
        FileNotFoundError is never tried again (missing program = permanent failure).
        Return True for a success; False if all the attempts fail.
        """
        for attempt in range(retries + 1):
            try:
                result = run_program(cmd, timeout=timeout)
                if result.returncode == 0:
                    return True
                # Some programs write the error to the standard output (igir).
                reason = result.stderr if result.stderr.strip() else result.stdout or ""
                self.logger.error(
                    f"The command failed (code {result.returncode}) on "
                    f"{src_name}:\n{reason.rstrip()[-stderr_tail:]}"
                )
                if dest and dest.exists():
                    dest.unlink()
            except subprocess.TimeoutExpired:
                self.logger.error(
                    f"{src_name}: {exceeded(round((timeout or 0) / 60), limit_key)}"
                    if limit_key
                    else f"Timeout on: {src_name}"
                )
                if dest and dest.exists():
                    dest.unlink()
            except FileNotFoundError as exc:
                self.logger.error(f"Cannot find the program: {exc}")
                return False  # permanent failure — no retry

            if attempt < retries:
                wait = 2**attempt
                self.logger.info(
                    f"Try {attempt + 1}/{retries + 1} failed on {src_name}. Wait {wait}s…"
                )
                time.sleep(wait)

        return False

    # ------------------------------------------------------------------
    # Helpers for the metrics of a WholeRunStep
    # ------------------------------------------------------------------

    def _start_step_metrics(self, files_total: int = 1) -> None:
        """Start StepMetrics for steps that do not use run_parallel()."""
        self._metrics = StepMetrics(step_name=self.name, files_total=files_total)

    def _finish_step_metrics(self) -> None:
        """End and fill StepMetrics after the run() of a WholeRunStep."""
        if self._metrics is None:
            return
        stats = self.get_stats()
        self._metrics.files_processed = sum(
            v
            for k, v in stats.items()
            if k in ("processed", "compressed", "converted", "success", "dats_created")
        )
        self._metrics.files_skipped = sum(v for k, v in stats.items() if "skip" in k)
        self._metrics.files_error = stats.get("error", 0)
        self._metrics.finish()


def _rebuild_context(run_id: str, app: Any, base_dir: Path) -> RunContext:
    """The same context of the run, in a child process (ExecutorType.PROCESS)."""
    from emupipeline.core.run_context import RunContext
    from emupipeline.core.trash import Trash

    return RunContext(
        run_id=run_id,
        config=app.schema,
        base_dir=base_dir,
        trash=Trash(base_dir, run_id),
        app=app,
    )


class WholeRunStep(BaseProcessor):
    """
    Mixin for steps that work on full folders with run().
    They do not use the pipeline of separate files.
    """

    def process_file(self, file_path: Path) -> str:
        return "not_applicable"
