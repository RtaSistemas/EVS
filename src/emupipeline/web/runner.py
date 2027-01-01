"""
Executor of the jobs of the web panel.

Runs a list of steps in a separate thread and publishes events (log, status of each step, status of
the job) in an event log with a sequence number. The server reads this log and sends it to the
browser with Server-Sent Events.

It does not depend on FastAPI: you can test it and use it alone.

Model of operation: one operator, one job at a time.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from emupipeline.core.execution_mode import ExecutionMode
from emupipeline.core.pipeline import StepRun, sort_steps

# How many events stay in memory. A client that connects again after this gets the current state
# from /api/status, not the full history.
MAX_EVENTS = 5000
# The log of the panel speaks to the user: no "dry-run" and "failed".
_MODE_WORDS = {"dry-run": "Simulation", "audit": "Audit", "normal": "Run"}
_STATUS_WORDS = {"done": "completed", "failed": "stopped with an error", "cancelled": "cancelled"}

MODES: dict[str, ExecutionMode] = {
    "normal": ExecutionMode.NORMAL,
    "dry-run": ExecutionMode.DRY_RUN,
    "audit": ExecutionMode.AUDIT,
}


class JobBusyError(RuntimeError):
    """A job is in progress already."""


class JobRequestError(ValueError):
    """The request for a run is not correct (unknown step, no confirmation…)."""


# ---------------------------------------------------------------------------
# Event log
# ---------------------------------------------------------------------------


class EventLog:
    """
    Thread-safe event log with an increasing sequence number.

    `instance` identifies this process. The sequence starts at 1 again at each start of the server;
    with `instance` the browser sees that the server started again and does not skip the new events.
    """

    def __init__(self, maxlen: int = MAX_EVENTS) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self._seq = 0
        self.instance = uuid.uuid4().hex[:8]

    def publish(self, event_type: str, **data: Any) -> dict[str, Any]:
        """Add an event and return it with `seq`, `type`, and `ts`."""
        with self._lock:
            self._seq += 1
            event = {"seq": self._seq, "type": event_type, "ts": time.time(), **data}
            self._events.append(event)
            return event

    def since(self, seq: int) -> list[dict[str, Any]]:
        """
        Events with a sequence number larger than `seq`, in sequence.

        It goes from the end to the start and stops at the first one already seen. Each SSE client
        asks each 250 ms, and usually there is nothing new (cost O(new), not O(buffer)).
        """
        fresh: list[dict[str, Any]] = []
        with self._lock:
            for event in reversed(self._events):
                if event["seq"] <= seq:
                    break
                fresh.append(event)
        fresh.reverse()
        return fresh

    def resume_point(self, last_event_id: str | None, since: int, instance: str | None) -> int:
        """
        Sequence from which a client must get events.

        A cursor of a different instance (server started again), or larger than the last event, is
        0: the client gets all that this instance published.

        Args:
            last_event_id: header Last-Event-ID (format ``<instance>:<seq>``).
            since: parameter ``since`` of the URL.
            instance: parameter ``instance`` of the URL (optional).
        """
        if last_event_id:
            inst, _, seq = last_event_id.partition(":")
            cursor = int(seq) if inst == self.instance and seq.isdigit() else 0
        elif instance and instance != self.instance:
            cursor = 0
        else:
            cursor = max(since, 0)
        return cursor if cursor <= self.last_seq else 0

    @property
    def last_seq(self) -> int:
        """Number of the last published event (0 if none)."""
        with self._lock:
            return self._seq


class _EventLogHandler(logging.Handler):
    """Send each log record of the pipeline to the EventLog."""

    def __init__(self, events: EventLog, job_id: str) -> None:
        super().__init__(level=logging.INFO)
        self._events = events
        self._job_id = job_id

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._events.publish(
                "log",
                job=self._job_id,
                level=record.levelname,
                logger=record.name,
                msg=record.getMessage(),
            )
        except Exception:  # noqa: BLE001 — a log must never stop the job
            self.handleError(record)


# ---------------------------------------------------------------------------
# State of the job
# ---------------------------------------------------------------------------


@dataclass
class Job:
    """A request for a run and its progress."""

    id: str
    mode: str
    stop_on_error: bool
    threads: int | None
    steps: list[StepRun]
    reverify: bool = False
    status: str = "queued"  # queued | running | done | failed | cancelled
    started: float | None = None
    finished: float | None = None
    error: str | None = None
    reports: list[str] = field(default_factory=list)
    run_id: str = ""
    trash: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "mode": self.mode,
            "stop_on_error": self.stop_on_error,
            "threads": self.threads,
            "reverify": self.reverify,
            "status": self.status,
            "started": self.started,
            "finished": self.finished,
            "error": self.error,
            "reports": list(self.reports),
            "run_id": self.run_id,
            "trash": dict(self.trash),
            "steps": [s.to_dict() for s in self.steps],
        }


# ---------------------------------------------------------------------------
# Manager
# ---------------------------------------------------------------------------


class JobManager:
    """Start jobs, keep the current job, and publish events."""

    def __init__(self, events: EventLog | None = None) -> None:
        self.events = events or EventLog()
        self._lock = threading.Lock()
        self._job: Job | None = None
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()

    # ── query ───────────────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        """True while the thread of the current job is alive."""
        return self._thread is not None and self._thread.is_alive()

    def snapshot(self) -> dict[str, Any]:
        """Current state for /api/status (and for clients that connect again)."""
        with self._lock:
            job = self._job.to_dict() if self._job else None
        return {
            "running": self.running,
            "job": job,
            "last_seq": self.events.last_seq,
            "instance": self.events.instance,
        }

    # ── control ───────────────────────────────────────────────────────────

    def start(  # noqa: PLR0913 — named options; an object of options would not be clearer
        self,
        step_ids: list[str],
        mode: str = "normal",
        *,
        stop_on_error: bool = True,
        threads: int | None = None,
        reverify: bool = False,
        keep_order: bool = False,
        wait: bool = False,
    ) -> Job:
        """
        Validate the request and start the job in a thread.

        Raises:
            JobBusyError: a job is in progress already.
            JobRequestError: incorrect request.
        """
        from emupipeline.core.registry import get_all_steps

        if mode not in MODES:
            raise JobRequestError(f"Unknown mode: {mode!r}. Use: {', '.join(MODES)}.")
        if not step_ids:
            raise JobRequestError("Select one step or more.")
        if threads is not None and not 1 <= threads <= 64:
            raise JobRequestError("threads must be from 1 to 64.")

        registry = get_all_steps()
        unknown = [s for s in step_ids if s not in registry]
        if unknown:
            raise JobRequestError(f"Unknown step: {', '.join(unknown)}.")

        classes: list[type] = [registry[s] for s in dict.fromkeys(step_ids)]
        if not keep_order:
            classes = sort_steps(classes)
        job = Job(
            id=uuid.uuid4().hex[:12],
            mode=mode,
            stop_on_error=stop_on_error,
            threads=threads,
            reverify=reverify,
            steps=[
                StepRun(c.meta.id, c.meta.label)  # type: ignore[attr-defined]  # — meta comes from @register (StepProtocol)
                for c in classes
            ],
        )

        with self._lock:
            if self.running:
                raise JobBusyError("A run is in progress already.")
            self._job = job
            self._cancel.clear()
            self._thread = threading.Thread(
                target=self._run,
                args=(job, classes),
                name=f"emupipeline-job-{job.id}",
                daemon=True,
            )
            self._thread.start()

        if wait:
            self.wait()
        return job

    def cancel(self) -> bool:
        """Ask for the cancel: the current step starts no new files; the next ones do not start."""
        if not self.running:
            return False
        self._cancel.set()
        self.events.publish(
            "log",
            job=self._job.id if self._job else None,
            level="WARNING",
            logger="Web",
            msg=(
                "Cancel requested. The files in progress will be completed; no other file starts."
            ),
        )
        return True

    def wait(self, timeout: float | None = None) -> None:
        """Wait for the end of the thread of the current job (used in tests)."""
        if self._thread is not None:
            self._thread.join(timeout)

    # ── run ───────────────────────────────────────────────────────────────

    def _publish_step(self, job: Job, step: StepRun) -> None:
        self.events.publish("step", job=job.id, step=step.to_dict())

    def _publish_progress(self, job: Job, step: StepRun) -> None:
        self.events.publish("progress", job=job.id, step=step.id, progress=step.progress)

    def _publish_job(self, job: Job) -> None:
        self.events.publish("job", job=job.to_dict())

    def _run(self, job: Job, classes: list[Any]) -> None:
        from emupipeline.core.logger import add_global_handler, remove_global_handler, setup_logger
        from emupipeline.core.pipeline import Pipeline

        handler = _EventLogHandler(self.events, job.id)
        add_global_handler(handler)
        log = setup_logger("Web")
        pipeline = Pipeline(
            classes,
            MODES[job.mode],
            stop_on_error=job.stop_on_error,
            threads=job.threads,
            reverify=job.reverify,
            keep_order=True,  # `classes` is already in the correct sequence
            cancel=self._cancel,
            on_step=lambda step: self._publish_step(job, step),
            on_progress=lambda step: self._publish_progress(job, step),
        )
        job.steps = pipeline.steps
        job.status = "running"
        job.started = time.time()
        self._publish_job(job)
        log.info(f"{_MODE_WORDS[job.mode]} started: {len(classes)} step(s).")
        try:
            result = pipeline.run()
            job.status = result.status
            job.reports = result.reports
            job.run_id = result.run_id
            job.trash = result.trash
        except Exception as exc:  # noqa: BLE001 — an error of a job never stops the server
            job.status = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
            log.error(f"General failure of the run: {job.error}")
        finally:
            job.finished = time.time()
            log.info(f"{_MODE_WORDS[job.mode]} {_STATUS_WORDS.get(job.status, job.status)}.")
            self._publish_job(job)
            remove_global_handler(handler)
