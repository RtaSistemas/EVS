"""
Progress of the files, readable names of the results, and the report of the files.

Three parts that BaseProcessor uses:

- `ProgressTracker`: counts the files of a step that ended. It tells the listener (the web panel,
  with `progress_sink`) one time each second at most, and writes a progress line to the log at each
  10% or each minute (terminal).
- `stat_label()`: "skipped_codec" → "skipped — already in the target codec".
- `FileRecord` + `write_file_report()`: one line for each file in a CSV.

The listener is set for each context (ContextVar), as the threads are:

    with progress_sink(lambda snap: seen.append((snap["done"], snap["total"]))):
        step.run()
"""

from __future__ import annotations

import contextlib
import csv
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import PurePath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import logging
    from collections.abc import Callable, Iterator, Mapping
    from pathlib import Path

# Messages to the panel: one each N seconds at most (and the last one).
SINK_INTERVAL_S = 1.0
# Progress line in the log: at each 10% or each N seconds, the one that comes first.
LOG_INTERVAL_S = 60.0
# Minimum time between two progress lines in the log.
MIN_LOG_GAP_S = 10.0
# How many names of files "in progress" are shown.
MAX_CURRENT = 4

# Statistics that are bytes, not a count of files.
SIZE_BEFORE = "bytes_before"
SIZE_AFTER = "bytes_after"
SIZE_KEYS = frozenset({SIZE_BEFORE, SIZE_AFTER})

_sink: ContextVar[Callable[[dict[str, Any]], None] | None] = ContextVar(
    "emupipeline_progress_sink", default=None
)


@contextmanager
def progress_sink(callback: Callable[[dict[str, Any]], None] | None) -> Iterator[None]:
    """Set who gets the progress of the steps that run in the `with`."""
    token = _sink.set(callback)
    try:
        yield
    finally:
        _sink.reset(token)


def current_sink() -> Callable[[dict[str, Any]], None] | None:
    """Who gets the progress now (None if nobody)."""
    return _sink.get()


# ---------------------------------------------------------------------------
# Readable names
# ---------------------------------------------------------------------------

STAT_LABELS: dict[str, str] = {
    "error": "errors",
    "skipped_no_space": "not processed (disk full)",
    "skipped_collision": "skipped — a different file has the same destination",
    "dry_run": "simulated (nothing changed)",
    "audit_recorded": "recorded in the audit",
    "not_applicable": "not applicable",
    "processed": "processed",
    "optimized": "optimized",
    "converted": "converted",
    "compressed": "compressed",
    "post_processed": "post-processed",
    "deleted": "deleted",
    "copied": "copied",
    "linked": "linked",
    "created": "made",
    "success": "completed",
    "matched": "found in the DAT",
    "unmatched": "no match in the DAT",
    "no_match": "no match in the DAT",
    "missing": "missing",
    "found": "found",
    "extras": "extras",
    "misc": "others",
    "no_webp": "without WebP",
    "dats_created": "Generated DATs",
    "dat_total": "games in the DAT",
    "blacklisted": "in the blacklist",
    "directories_analyzed": "folders examined",
    "invalid_webp": "kept — it is not possible to decode the WebP",
    "verify_failed": "kept — the output did not pass the check",
    "reverified_bad": "made again — the file at the destination did not pass the check",
    "skipped_better_match": "skipped — a different picture has a better match",
    "skipped_untracked": "skipped — EmuPipeline did not put the file at the destination",
    "fuzzy_reported": "close matches, only reported (images.fuzzy_action)",
    "only_a": "only in folder A",
    "only_b": "only in folder B",
    "common": "in the two folders (same name and contents)",
    "different": "same name, different contents",
    "skipped_nothing_left": "the preset would erase the full picture (not changed)",
    "interrupted": "interrupted (Ctrl+C)",
    "skipped_bad_video": "not complete videos (empty, cut, no picture…)",
    "skipped_bad_picture": "not complete pictures (empty, cut…)",
    "renamed": "same contents, different name",
    "skipped": "skipped",
    "skipped_exists": "skipped — the destination exists",
    "kept_smaller": "not changed — the new file would not be smaller",
    "skipped_animated": "skipped — animation (only the first frame would stay)",
    "skipped_ext": "skipped — the step does not use this extension",
    "skipped_codec": "skipped — already in the target codec",
    "skipped_no_bin": "skipped — a program is missing",
    "skipped_no_exec": "skipped — no program to start",
    "skipped_bad_name": "skipped — the folder name cannot be used",
    SIZE_BEFORE: "size before",
    SIZE_AFTER: "size after",
}


def stat_label(key: str, overrides: Mapping[str, str] | None = None) -> str:
    """Readable name of a statistic. Unknown key: '_' becomes a space."""
    if overrides and key in overrides:
        return overrides[key]
    if key in STAT_LABELS:
        return STAT_LABELS[key]
    if key.startswith("skipped_"):
        return "skipped — " + key[len("skipped_") :].replace("_", " ")
    return key.replace("_", " ")


# "Nothing to do" results: the file was already done. They count as skipped (metrics and breaker),
# not as processed.
NOTHING_TO_DO = frozenset({"already_done", "up_to_date", "no_profile", "already_converted"})


def is_skip(key: str) -> bool:
    """True for the statistics of skipped files (also the ones that were already done)."""
    return key == "skipped" or key.startswith("skipped_") or key in NOTHING_TO_DO


def human_size(n: float) -> str:
    """1536 → '1.5 KB'. Uses base 1024 and one decimal from KB."""
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"  # pragma: no cover — the loop always returns


def freed_size(path: Path) -> int:
    """
    Bytes that go out of the disk when a different file replaces `path` (the "before" of the
    savings).

    A symbolic link counts as 0: the contents are of a different file (example: the PNG of the
    inbox, linked by the step organize_images), which stays on the disk. To follow the link would
    show savings that do not exist.
    """
    return 0 if path.is_symlink() else path.stat().st_size


def human_duration(seconds: float) -> str:
    """75 → '1 min 15 s'; 3700 → '1 h 1 min'."""
    s = max(0, round(seconds))
    if s < 60:
        return f"{s} s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} min {s} s" if s else f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} h {m} min" if m else f"{h} h"


def size_change(before: int, after: int) -> str:
    """'48.0 MB → 19.0 MB (−60%)'."""
    pct = (after - before) / before * 100 if before else 0.0
    sign = "−" if pct < 0 else "+"
    return f"{human_size(before)} → {human_size(after)} ({sign}{abs(pct):.0f}%)"


def savings_line(stats: Mapping[str, int]) -> str | None:
    """Line with the saved space, or None if the step did not measure sizes."""
    before = stats.get(SIZE_BEFORE, 0)
    after = stats.get(SIZE_AFTER, 0)
    if not before:
        return None
    saved = before - after
    word = "Decrease" if saved >= 0 else "Increase"
    return f"{word}: {human_size(abs(saved))} — {size_change(before, after)}"


# ---------------------------------------------------------------------------
# Record of each file
# ---------------------------------------------------------------------------


@dataclass
class FileRecord:
    """What occurred with a file."""

    path: str
    status: str
    seconds: float = 0.0
    before: int | None = None
    after: int | None = None
    detail: str = ""


def printable(text: str) -> str:
    """
    `text` ready for a strict UTF-8 terminal (the only place that does this).

    A name that is not UTF-8 (latin-1 of an old disk) comes as a surrogate (\\udce9) and would stop
    the print: the incorrect bytes become `\\xe9`; all other characters stay the same.
    """
    try:
        data = text.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:  # a surrogate that did not come from bytes (outside \\udc80–\\udcff)
        data = text.encode("utf-8", "backslashreplace")
    return data.decode("utf-8", "backslashreplace")


CSV_COLUMNS = [
    "file",
    "result",
    "description",
    "size_before",
    "size_after",
    "change_pct",
    "seconds",
    "detail",
]


def write_file_report(
    path: Path, records: list[FileRecord], labels: Mapping[str, str] | None = None
) -> None:
    """Write the CSV (atomic write): one line for each file, in the sequence of their end."""
    from emupipeline.core.transaction import atomic_write

    # A name that is not UTF-8 (latin-1 of an old disk): the original bytes go to the CSV.
    with (
        atomic_write(path) as tmp,
        tmp.open("w", encoding="utf-8", errors="surrogateescape", newline="") as fh,
    ):
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)
        for r in records:
            pct = ""
            if r.before and r.after is not None:
                pct = f"{(r.after - r.before) / r.before * 100:.1f}"
            writer.writerow(
                [
                    r.path,
                    r.status,
                    stat_label(r.status, labels),
                    "" if r.before is None else r.before,
                    "" if r.after is None else r.after,
                    pct,
                    f"{r.seconds:.2f}",
                    r.detail,
                ]
            )


# ---------------------------------------------------------------------------
# Breaker (WO-001 T8)
# ---------------------------------------------------------------------------

# Results that are not an attempt to process the file (not in the rate).
_NOT_ATTEMPTED = frozenset({"dry_run", "audit_recorded", "not_applicable"})


@dataclass(frozen=True)
class BreakerLimits:
    """
    When to stop a batch in which all the files fail.

    Stop after `max_consecutive_errors` errors in sequence, or when the errors are `max_error_ratio`
    of the attempted files (with `min_errors` errors or more). Skipped, simulated, and audited files
    do not count as attempts.
    """

    max_consecutive_errors: int = 10
    max_error_ratio: float = 0.20
    min_errors: int = 3
    enabled: bool = True


def _attempted(status: str) -> bool:
    return status not in _NOT_ATTEMPTED and not is_skip(status)


# ---------------------------------------------------------------------------
# Progress
# ---------------------------------------------------------------------------


class ProgressTracker:
    """
    Progress of a step that processes a list of files.

    Thread-safe. `start()` marks a file as in progress; `finish()` counts the result. You can call
    `tick()` at any moment (example: each 0.5 s while a long file runs) to update the time and the
    ETA.
    """

    def __init__(  # noqa: PLR0913 — named options; an object of options would not be clearer
        self,
        step: str,
        total: int,
        *,
        logger: logging.Logger | None = None,
        sink: Callable[[dict[str, Any]], None] | None = None,
        labels: Mapping[str, str] | None = None,
        sink_interval: float = SINK_INTERVAL_S,
        log_interval: float = LOG_INTERVAL_S,
        breaker: BreakerLimits | None = None,
    ) -> None:
        self.step = step
        self.total = total
        self._logger = logger
        self._sink = sink if sink is not None else current_sink()
        self._labels = dict(labels or {})
        self._sink_interval = sink_interval
        self._log_interval = log_interval
        self._lock = threading.Lock()
        self._started = time.monotonic()
        self._done = 0
        self._counts: dict[str, int] = {}
        self._current: dict[str, float] = {}  # name → start
        self._last_sink = float("-inf")  # the first message goes at once
        self._last_log = self._started
        self._last_log_decile = 0
        self._breaker = breaker
        self._attempted = 0
        self._errors = 0
        self._consecutive = 0
        # Reason why the breaker stopped the batch (None while the batch continues).
        self.tripped: str | None = None

    # ── events ────────────────────────────────────────────────────────────

    def start(self, name: str) -> None:
        """The work on a file started (a second call does not change the start)."""
        with self._lock:
            self._current.setdefault(name, time.monotonic())

    def finish(self, name: str, status: str) -> None:
        """
        A file ended with `status`.

        The panel gets the file before the breaker is evaluated: the file that stopped the batch is
        in the progress.
        """
        with self._lock:
            self._current.pop(name, None)
            self._done += 1
            self._counts[status] = self._counts.get(status, 0) + 1
            if _attempted(status):
                self._attempted += 1
                if status == "error":
                    self._errors += 1
                    self._consecutive += 1
                else:
                    self._consecutive = 0
        self.tick(force=self._done >= self.total)
        reason = self._check_breaker(name)
        if reason is not None:
            self.tick(force=True)  # tells the panel about the stop

    def _check_breaker(self, name: str) -> str | None:
        b = self._breaker
        if b is None or not b.enabled:
            return None
        with self._lock:
            if self.tripped is not None:
                return None
            reason = None
            if self._consecutive >= b.max_consecutive_errors:
                reason = (
                    f"{self._consecutive} errors in sequence (limit {b.max_consecutive_errors})"
                )
            elif (
                self._errors >= b.min_errors
                and self._attempted
                and self._errors / self._attempted >= b.max_error_ratio
            ):
                pct = self._errors * 100 / self._attempted
                reason = (
                    f"{self._errors} errors in {self._attempted} files tried ({pct:.0f}%, "
                    f"limit {b.max_error_ratio * 100:.0f}%)"
                )
            if reason is not None:
                self.tripped = f"{reason}; the last one: {PurePath(name).name}"
            return self.tripped

    @property
    def attempted(self) -> int:
        """Attempted files until now (skipped, simulated, and audited ones do not count)."""
        with self._lock:
            return self._attempted

    @property
    def errors(self) -> int:
        """Files with an error until now."""
        with self._lock:
            return self._errors

    def stop(self, reason: str) -> None:
        """Stop the batch for a reason that is not an error of a file (example: no space). The 1st
        one is kept."""
        with self._lock:
            if self.tripped is None:
                self.tripped = reason

    def close(self) -> None:
        """
        End of the batch: the panel gets the final counts, also in the interval.

        Without this, a file that ends after a Cancel (or after a stop) is not in the last progress:
        `finish()` sends the message immediately only when all ended.
        """
        self.tick(force=True)

    def tick(self, force: bool = False) -> None:
        """Tell the panel and write to the log, if sufficient time passed."""
        now = time.monotonic()
        snap: dict[str, Any] | None = None
        log_line: str | None = None
        with self._lock:
            if self._sink is not None and (force or now - self._last_sink >= self._sink_interval):
                self._last_sink = now
                snap = self._snapshot_locked(now)
            if self._logger is not None and self.total and self._done < self.total:
                decile = self._done * 10 // self.total
                since_last = now - self._last_log
                # At each 10% (not again in less than 10 s) or each minute.
                # Short runs get no progress lines.
                if (decile > self._last_log_decile and since_last >= MIN_LOG_GAP_S) or (
                    since_last >= self._log_interval
                ):
                    self._last_log_decile = max(decile, self._last_log_decile)
                    self._last_log = now
                    log_line = self._log_line_locked(now)
        if snap is not None and self._sink is not None:
            # The panel never stops the step.
            with contextlib.suppress(Exception):
                self._sink(snap)
        if log_line is not None and self._logger is not None:
            self._logger.info(log_line)

    # ── read ────────────────────────────────────────────────────────────

    def snapshot(self) -> dict[str, Any]:
        """Current state (the same dictionary that goes to the panel)."""
        with self._lock:
            return self._snapshot_locked(time.monotonic())

    def _eta_locked(self, now: float) -> float | None:
        if self._done == 0 or self._done >= self.total:
            return None
        elapsed = now - self._started
        return elapsed / self._done * (self.total - self._done)

    def _snapshot_locked(self, now: float) -> dict[str, Any]:
        current = sorted(self._current.items(), key=lambda kv: kv[1])[:MAX_CURRENT]
        eta = self._eta_locked(now)
        return {
            "step": self.step,
            "done": self._done,
            "total": self.total,
            "counts": dict(self._counts),
            "labels": {k: stat_label(k, self._labels) for k in self._counts},
            "current": [PurePath(name).name for name, _ in current],
            "elapsed_s": round(now - self._started, 1),
            "eta_s": None if eta is None else round(eta),
            "tripped": self.tripped,
        }

    def _log_line_locked(self, now: float) -> str:
        pct = self._done * 100 // self.total if self.total else 100
        parts = [f"Progress: {self._done}/{self.total} ({pct}%)"]
        counts = ", ".join(
            f"{v} {stat_label(k, self._labels)}" for k, v in sorted(self._counts.items())
        )
        if counts:
            parts.append(counts)
        eta = self._eta_locked(now)
        if eta is not None:
            parts.append(f"approximately {human_duration(eta)} to go")
        if self._current:
            names = sorted(self._current.items(), key=lambda kv: kv[1])[:MAX_CURRENT]
            parts.append("now: " + ", ".join(PurePath(n).name for n, _ in names))
        return " · ".join(parts)
