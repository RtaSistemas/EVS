"""
The only executor of steps.

The terminal (`--pipeline`, `--step NAME`, menu) and the web panel use this class. Before, there
were three copies of this loop, with different behavior.

Rules, the same in each place:
  - Steps run in the recommended sequence (StepMeta.place), or in the given one with
    `keep_order=True` (panel, favorites). A sequence that gives a worse result causes a warning.
  - A step ends with "error" if it raises an exception, counts `error` in the statistics, or writes
    an ERROR line to the log.
  - After an error, `decide_continue(step)` decides if the run continues (the menu asks the user).
    Without this function, `stop_on_error` decides.
  - Cancel (`cancel.set()`): the current step gets the request (RunContext.cancel), starts no new
    files, and ends as "cancelled"; the next ones do not start.
  - Steps that need the DAT get the same DatMaster (loaded one time).
  - At the end, it writes metrics.json (and the audit report) to paths.output_reports.
  - Progress for each file: `on_progress(step)` gets the step with its `progress` (approximately one
    time each second at most).
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core import runlock
from emupipeline.core.context import run_overrides
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.progress import human_size, progress_sink, savings_line, stat_label
from emupipeline.core.run_context import RunContext, activate
from emupipeline.core.space import disk_full

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from emupipeline.core.config import AppConfig
    from emupipeline.core.step_interface import StepMeta


@dataclass
class StepRun:
    """Status of a step in a run."""

    id: str
    label: str
    state: str = "pending"  # pending | running | done | error | skipped | cancelled
    stats: dict[str, int] = field(default_factory=dict)
    started: float | None = None
    finished: float | None = None
    error: str | None = None
    # Last progress of the files (see core.progress.ProgressTracker.snapshot).
    progress: dict[str, Any] | None = None
    # Readable name of each key of `stats`.
    labels: dict[str, str] = field(default_factory=dict)
    # Line with the saved space ("Decrease: 3.2 GB — …"), if the step measured it.
    savings: str | None = None
    # CSV with one line for each file, if the step wrote one.
    file_report: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Representation for JSON (web panel)."""
        duration = None
        if self.started is not None:
            duration = round((self.finished or time.time()) - self.started, 2)
        return {
            "id": self.id,
            "label": self.label,
            "state": self.state,
            "stats": dict(self.stats),
            "duration_s": duration,
            "error": self.error,
            "progress": self.progress,
            "labels": dict(self.labels),
            "savings": self.savings,
            "file_report": self.file_report,
        }


@dataclass
class PipelineResult:
    """Result of a run."""

    status: str  # done | failed | cancelled
    steps: list[StepRun]
    reports: list[str] = field(default_factory=list)
    run_id: str = ""
    # Totals of the files that this run kept (core.trash.TrashSummary.to_dict()).
    trash: dict[str, Any] = field(default_factory=dict)


def trash_summary_line(files: int, size: int, run_id: str) -> str | None:
    """One line for the end of the run; None if nothing was discarded."""
    if not files:
        return None
    return (
        f"{files} file(s) in the folder of kept files ({human_size(size)}), in "
        ".emupipeline-original next to each file. Only emupipeline trash purge makes the "
        f"disk space free. To undo: emupipeline trash restore {run_id} --replace-existing"
    )


class _ErrorCounter(logging.Handler):
    """Count the ERROR lines of the log; keep the last message."""

    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.count = 0
        self.last: str | None = None
        self._lock_count = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        with self._lock_count:
            self.count += 1
            self.last = record.getMessage().strip().splitlines()[0][:300] if record.msg else None


def sort_steps(classes: Sequence[type]) -> list[type]:
    """Recommended sequence: the place of each step, then the name. Remove repeated ones."""
    unique = list(dict.fromkeys(classes))
    return sorted(unique, key=lambda c: (c.meta.place, c.meta.id))  # type: ignore[attr-defined]  # — meta comes from @register (StepProtocol)


def order_warnings(classes: Sequence[type]) -> list[str]:
    """One line for each step that is before a different one that it depends on (StepMeta.after)."""
    metas: list[StepMeta] = [c.meta for c in classes]  # type: ignore[attr-defined]  # — meta comes from @register (StepProtocol)
    found = []
    for index, meta in enumerate(metas):
        later = {m.id: m for m in metas[index + 1 :]}
        for hint in meta.after:
            first = later.get(hint.step)
            if first is not None:
                found.append(f"“{first.label}” must be before “{meta.label}”: {hint.why}")
    return found


def make_step(
    cls: type,
    mode: ExecutionMode,
    audit: AuditReport | None,
    context: RunContext | None = None,
) -> Any:
    """Make the step with only the arguments that the constructor accepts."""
    params = inspect.signature(cls).parameters
    kwargs: dict[str, Any] = {}
    if "mode" in params:
        kwargs["mode"] = mode
    if "audit" in params:
        kwargs["audit"] = audit
    instance = cls(**kwargs)
    if context is not None and hasattr(instance, "bind_context"):
        instance.bind_context(context)
    return instance


def load_dat(log: logging.Logger, cfg: AppConfig | None = None) -> Any:
    """DatMaster of paths.dat_file, or None (with a warning) if the file does not exist.

    `cfg`: the config of the run (without it, the one of the process). A new load of the config in
    the middle of a run does not change its DAT.
    """
    if cfg is None:
        from emupipeline.core.config import get_config

        cfg = get_config()
    from emupipeline.core.dat_manager import DatMaster

    dat_path = cfg.get("paths", "dat_file")
    if not dat_path or not Path(str(dat_path)).exists():
        log.warning(f"Cannot find the DAT: {dat_path}. The steps that need it will be skipped.")
        return None
    return DatMaster(dat_path, cache_dir=Path(cfg.base_dir) / ".cache")


class Pipeline:
    """A run of one or more steps."""

    def __init__(  # noqa: PLR0913 — named options; an object of options would not be clearer
        self,
        classes: Sequence[type],
        mode: ExecutionMode = ExecutionMode.NORMAL,
        *,
        audit: AuditReport | None = None,
        stop_on_error: bool = True,
        threads: int | None = None,
        reverify: bool = False,
        keep_order: bool = False,
        config: AppConfig | None = None,
        dat: Any = None,
        cancel: threading.Event | None = None,
        on_step: Callable[[StepRun], None] | None = None,
        on_progress: Callable[[StepRun], None] | None = None,
        decide_continue: Callable[[StepRun], bool] | None = None,
        export_reports: bool = True,
        logger: logging.Logger | None = None,
    ) -> None:
        self.classes = list(dict.fromkeys(classes)) if keep_order else sort_steps(classes)
        self.mode = mode
        self.audit = audit if audit is not None or mode != ExecutionMode.AUDIT else AuditReport()
        self.stop_on_error = stop_on_error
        self.threads = threads
        self.reverify = reverify
        # Config of this run; None = the one of the process at the moment of run().
        self.app_config = config
        self.dat = dat
        self.cancel = cancel or threading.Event()
        self.on_step = on_step
        self.on_progress = on_progress
        self._file_reports: list[str] = []
        # Made at the start of run(): one run_id and one config for each run.
        self.context: RunContext | None = None
        self.decide_continue = decide_continue
        self.export_reports = export_reports
        if logger is None:
            from emupipeline.core.logger import setup_logger

            logger = setup_logger("Pipeline")
        self.log = logger
        self.steps = [
            StepRun(c.meta.id, c.meta.label)  # type: ignore[attr-defined]  # — meta comes from @register (StepProtocol)
            for c in self.classes
        ]

    def _emit(self, step: StepRun) -> None:
        if self.on_step is not None:
            self.on_step(step)

    def run(self) -> PipelineResult:
        """
        Run the steps. It never raises an exception of a step: they become the status "error".

        Raises:
            RunInProgress: normal mode, and a different run already changes the files of this
                library.
        """
        self.context = RunContext.from_current_config(app=self.app_config, cancel=self.cancel)
        if self.mode != ExecutionMode.NORMAL:
            return self._run_locked()  # simulate and audit do not change files
        with runlock.hold(self.context.base_dir, "a run of steps"):
            return self._run_locked()

    def _run_locked(self) -> PipelineResult:
        from emupipeline.core.logger import add_global_handler, remove_global_handler, set_run_id
        from emupipeline.core.metrics import MetricsCollector

        assert self.context is not None  # noqa: S101 — run() made the context before
        set_run_id(self.context.run_id)
        counter = _ErrorCounter()
        add_global_handler(counter)
        collector = MetricsCollector(run_id=self.context.run_id)
        stopped = False  # stopped by an error (not by the user)
        for warning in order_warnings(self.classes):
            self.log.warning(f"Sequence: {warning}")
        try:
            with (
                run_overrides(threads=self.threads, reverify=self.reverify),
                activate(self.context),
            ):
                for cls, step in zip(self.classes, self.steps, strict=True):
                    if stopped or self.cancel.is_set():
                        step.state = "cancelled"
                        self._emit(step)
                        continue
                    self._run_one(cls, step, counter, collector)
                    if step.state == "error" and not self._should_continue(step):
                        stopped = True
        finally:
            remove_global_handler(counter)

        reports = self._export(collector) if self.export_reports else []
        reports += self._file_reports
        has_error = any(s.state == "error" for s in self.steps)
        nothing_ran = bool(self.steps) and all(s.state == "skipped" for s in self.steps)
        if has_error or nothing_ran:
            status = "failed"
        elif self.cancel.is_set():
            status = "cancelled"
        else:
            status = "done"
        trash = self.context.trash.summary
        line = trash_summary_line(trash.files, trash.bytes, self.context.run_id)
        if line:
            self.log.info(line)
        return PipelineResult(
            status=status,
            steps=self.steps,
            reports=reports,
            run_id=self.context.run_id,
            trash=trash.to_dict(),
        )

    def _should_continue(self, step: StepRun) -> bool:
        if self.decide_continue is not None:
            return bool(self.decide_continue(step))
        return not self.stop_on_error

    def _run_one(self, cls: type, step: StepRun, counter: _ErrorCounter, collector: Any) -> None:
        step.state = "running"
        step.started = time.time()
        self._emit(step)
        errors_before = counter.count
        try:
            instance = make_step(cls, self.mode, self.audit, self.context)
            if cls.meta.requires_dat:  # type: ignore[attr-defined]  # — meta comes from @register (StepProtocol)
                if self.dat is None:
                    self.dat = load_dat(self.log, self.context.app if self.context else None)
                if self.dat is None:
                    step.state = "skipped"
                    step.error = "Cannot find the DAT (paths.dat_file)."
                    return
                with progress_sink(lambda snap: self._progress(step, snap)):
                    instance.run(dat=self.dat)
            else:
                with progress_sink(lambda snap: self._progress(step, snap)):
                    instance.run()
            step.stats = instance.get_stats() if hasattr(instance, "get_stats") else {}
            self._describe(instance, step)
            logged_error = counter.count > errors_before
            if step.stats.get("error") or logged_error:
                step.state = "error"
                if logged_error:
                    step.error = counter.last
            elif getattr(instance, "stopped_by_cancel", False) is True:
                step.state = "cancelled"  # stopped in the middle, on request (what ended stays)
            else:
                step.state = "done"
            metrics = getattr(instance, "last_metrics", None)
            if metrics is not None:
                collector.register(metrics)
        except Exception as exc:  # noqa: BLE001 — the error becomes the status of the step
            step.state = "error"
            step.error = disk_full(exc) or f"{type(exc).__name__}: {exc}"
            self.log.error(f"Error in '{step.label}': {step.error}")
        finally:
            step.finished = time.time()
            self._emit(step)

    def _progress(self, step: StepRun, snap: dict[str, Any]) -> None:
        step.progress = snap
        if self.on_progress is not None:
            self.on_progress(step)

    def _describe(self, instance: Any, step: StepRun) -> None:
        """Readable names, saved space, and report of the files of the step."""
        label = getattr(instance, "stat_label", None)
        step.labels = {k: (label(k) if callable(label) else stat_label(k)) for k in step.stats}
        step.savings = savings_line(step.stats)
        trashed = int(getattr(instance, "trashed_bytes", 0) or 0)
        if step.savings and trashed:
            step.savings += f" · kept files use {human_size(trashed)} until you delete them"
        report = getattr(instance, "last_file_report", None)
        if isinstance(report, Path):
            step.file_report = report.name
            self._file_reports.append(report.name)

    def _export(self, collector: Any) -> list[str]:
        """Write metrics.json (and the audit report) to paths.output_reports."""
        if self.context is not None:
            cfg = (
                self.context.app
            )  # the config of this run, also if a new one was loaded in the middle
        else:
            from emupipeline.core.config import get_config

            cfg = get_config()

        reports_raw = cfg.get("paths", "output_reports")
        if not reports_raw:
            return []
        reports = Path(str(reports_raw))
        written: list[str] = []
        identity = getattr(self.dat, "identity", None)
        if identity:  # which DAT was used (T10)
            collector.meta["dat"] = identity
            if self.audit is not None:
                self.audit.meta["dat"] = identity
        try:
            collector.export_json(reports / "metrics.json")
            written.append("metrics.json")
            if self.mode == ExecutionMode.AUDIT and self.audit is not None:
                self.audit.export_json(reports / "audit_report.json")
                self.audit.export_html(reports / "audit_report.html")
                written += ["audit_report.json", "audit_report.html"]
        except (OSError, ValueError) as exc:  # ValueError: text that cannot be encoded
            self.log.warning(f"Cannot write the reports to {reports}: {exc}")
        return written
