"""
Tests for emupipeline.web.runner (executor of the jobs of the web panel).

It does not depend on FastAPI.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from emupipeline.web.runner import (
    EventLog,
    JobBusyError,
    JobManager,
    JobRequestError,
)

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

# A real WebP (Clean decodes it before it discards the original — WO-001 T3).
_VALID_WEBP = (_FIXTURES / "valid.webp").read_bytes()


def _types(manager: JobManager) -> list[str]:
    return [e["type"] for e in manager.events.since(0)]


# ---------------------------------------------------------------------------
# EventLog
# ---------------------------------------------------------------------------


class TestEventLog:
    def test_publish_assigns_increasing_seq(self) -> None:
        log = EventLog()
        a = log.publish("log", msg="a")
        b = log.publish("log", msg="b")
        assert (a["seq"], b["seq"]) == (1, 2)
        assert log.last_seq == 2

    def test_since_returns_only_newer_events(self) -> None:
        log = EventLog()
        for i in range(5):
            log.publish("log", msg=str(i))
        assert [e["msg"] for e in log.since(3)] == ["3", "4"]

    def test_maxlen_drops_oldest_but_keeps_seq(self) -> None:
        log = EventLog(maxlen=3)
        for i in range(10):
            log.publish("log", msg=str(i))
        events = log.since(0)
        assert len(events) == 3
        assert events[0]["seq"] == 8
        assert log.last_seq == 10

    def test_resume_point(self) -> None:
        log = EventLog()
        for _ in range(5):
            log.publish("x")
        inst = log.instance
        assert log.resume_point(f"{inst}:3", 0, None) == 3
        assert log.resume_point("other:3", 0, None) == 0
        assert log.resume_point(f"{inst}:junk", 0, None) == 0
        assert log.resume_point(None, 2, None) == 2
        assert log.resume_point(None, 2, inst) == 2
        assert log.resume_point(None, 2, "other") == 0
        # cursor larger than the last event: it came from a different process
        assert log.resume_point(None, 50, None) == 0
        assert log.resume_point(f"{inst}:50", 0, None) == 0

    def test_instances_differ(self) -> None:
        assert EventLog().instance != EventLog().instance


# ---------------------------------------------------------------------------
# Validation of the request
# ---------------------------------------------------------------------------


class TestStartValidation:
    def test_unknown_mode_rejected(self, config_factory) -> None:
        config_factory()
        with pytest.raises(JobRequestError, match="mode"):
            JobManager().start(["compare_folders"], "fast")

    def test_empty_step_list_rejected(self, config_factory) -> None:
        config_factory()
        with pytest.raises(JobRequestError, match="one step or more"):
            JobManager().start([], "dry-run")

    def test_unknown_step_rejected(self, config_factory) -> None:
        config_factory()
        with pytest.raises(JobRequestError, match="Unknown"):
            JobManager().start(["nope"], "dry-run")

    def test_threads_out_of_range_rejected(self, config_factory) -> None:
        config_factory()
        with pytest.raises(JobRequestError, match="threads"):
            JobManager().start(["compare_folders"], "dry-run", threads=0)


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------


class TestRun:
    def test_dry_run_job_completes_and_publishes_events(self, config_factory) -> None:
        config_factory()
        mgr = JobManager()
        job = mgr.start(["compare_folders"], "dry-run", wait=True)

        assert job.status == "done"
        assert job.steps[0].state == "done"
        types = _types(mgr)
        assert types[0] == "job" and types[-1] == "job"
        assert "step" in types and "log" in types

    def test_steps_run_in_pipeline_order(self, config_factory) -> None:
        config_factory()
        mgr = JobManager()
        job = mgr.start(["compare_folders", "image_triage", "dat_split"], "dry-run", wait=True)
        assert [s.id for s in job.steps] == ["dat_split", "compare_folders", "image_triage"]

    def test_metrics_json_written_to_reports(self, config_factory, tmp_project: Path) -> None:
        config_factory()
        job = JobManager().start(["compare_folders"], "dry-run", wait=True)
        assert "metrics.json" in job.reports
        assert (tmp_project / "output" / "reports" / "metrics.json").exists()

    def test_audit_mode_writes_audit_reports(self, config_factory, tmp_project: Path) -> None:
        config_factory()
        job = JobManager().start(["compare_folders"], "audit", wait=True)
        reports = tmp_project / "output" / "reports"
        assert "audit_report.html" in job.reports
        assert (reports / "audit_report.json").exists()
        assert (reports / "audit_report.html").exists()

    def test_step_needing_dat_is_skipped_when_dat_missing(self, config_factory) -> None:
        config_factory()  # paths.dat_file points to a file that does not exist
        job = JobManager().start(["generate_metadata"], "dry-run", wait=True)
        assert job.steps[0].state == "skipped"
        assert "DAT" in (job.steps[0].error or "")
        assert job.status == "failed"  # nothing ran: before, it ended with a green "Completed"

    def test_a_skipped_step_does_not_fail_the_others(self, config_factory, tmp_project) -> None:
        for side in "ab":
            (tmp_project / side).mkdir()
            (tmp_project / side / "j.rom").write_bytes(b"x")
        sides = {"source_a": str(tmp_project / "a"), "source_b": str(tmp_project / "b")}
        config_factory({"compare": sides})
        job = JobManager().start(["compare_folders", "generate_metadata"], "dry-run", wait=True)
        assert sorted(s.state for s in job.steps) == ["done", "skipped"]
        assert job.status == "done"

    def test_step_needing_dat_receives_it(
        self, config_factory, sample_dat: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from emupipeline.steps.step_metadata import MetadataGenerator

        seen: list[int] = []
        monkeypatch.setattr(
            MetadataGenerator, "run", lambda self, dat=None, **kw: seen.append(len(dat.rom_map))
        )
        config_factory()
        job = JobManager().start(["generate_metadata"], "dry-run", wait=True)
        assert job.steps[0].state == "done"
        assert seen == [4]

    def test_logs_reach_event_log(self, config_factory) -> None:
        config_factory()
        mgr = JobManager()
        mgr.start(["compare_folders"], "dry-run", wait=True)
        loggers = {e["logger"] for e in mgr.events.since(0) if e["type"] == "log"}
        assert "FolderComparator" in loggers

    def test_handler_is_removed_after_job(self, config_factory) -> None:
        from emupipeline.core import logger as logger_mod

        config_factory()
        before = list(logger_mod._global_handlers)
        JobManager().start(["compare_folders"], "dry-run", wait=True)
        assert logger_mod._global_handlers == before

    def test_threads_override_reaches_step_without_touching_config(self, config_factory) -> None:
        config_factory()
        from emupipeline.core.config import get_config

        cfg = get_config()

        seen: list[Any] = []
        cls = _step_class("compare_folders")
        original = cls.run

        def spy(self: Any, **kwargs: Any) -> None:
            seen.append((self.threads, cfg.get("global", "threads")))
            original(self, **kwargs)

        with patch.object(cls, "run", spy):
            JobManager().start(["compare_folders"], "dry-run", threads=7, wait=True)
        assert seen == [(7, 2)]  # the step sees 7; the global config is still 2


def _step_class(step_id: str) -> Any:
    from emupipeline.core.registry import get_step

    return get_step(step_id)


# ---------------------------------------------------------------------------
# Errors, cancel, and concurrency
# ---------------------------------------------------------------------------


class TestErrorsAndCancel:
    def test_stop_on_error_cancels_remaining_steps(self, config_factory) -> None:
        config_factory()
        with patch.object(_step_class("dat_split"), "run", side_effect=RuntimeError("boom")):
            job = JobManager().start(["dat_split", "compare_folders"], "dry-run", wait=True)

        assert job.steps[0].state == "error"
        assert "boom" in (job.steps[0].error or "")
        assert job.steps[1].state == "cancelled"
        assert job.status == "failed"

    def test_logged_error_marks_step_as_error(self, config_factory) -> None:
        config_factory()

        def logs_error(self: Any, **kwargs: Any) -> None:
            self.logger.error("Cannot find igir in the PATH.")

        with patch.object(_step_class("dat_split"), "run", logs_error):
            job = JobManager().start(["dat_split", "compare_folders"], "dry-run", wait=True)

        assert job.steps[0].state == "error"
        assert job.steps[0].error == "Cannot find igir in the PATH."
        assert job.steps[1].state == "cancelled"
        assert job.status == "failed"

    def test_continue_on_error_runs_next_step(self, config_factory) -> None:
        config_factory()
        with patch.object(_step_class("dat_split"), "run", side_effect=RuntimeError("boom")):
            job = JobManager().start(
                ["dat_split", "compare_folders"], "dry-run", stop_on_error=False, wait=True
            )

        assert job.steps[0].state == "error"
        assert job.steps[1].state == "done"
        assert job.status == "failed"

    def test_second_start_while_running_is_busy(self, config_factory) -> None:
        config_factory()
        release = threading.Event()
        started = threading.Event()

        def blocking_run(self: Any, **kwargs: Any) -> None:
            started.set()
            release.wait(5)

        mgr = JobManager()
        with patch.object(_step_class("compare_folders"), "run", blocking_run):
            mgr.start(["compare_folders"], "dry-run")
            assert started.wait(5)
            assert mgr.running
            with pytest.raises(JobBusyError):
                mgr.start(["compare_folders"], "dry-run")
            release.set()
            mgr.wait(5)
        assert not mgr.running

    def test_cancel_stops_before_next_step(self, config_factory) -> None:
        config_factory()
        release = threading.Event()
        started = threading.Event()

        def blocking_run(self: Any, **kwargs: Any) -> None:
            started.set()
            release.wait(5)

        mgr = JobManager()
        with patch.object(_step_class("dat_split"), "run", blocking_run):
            job = mgr.start(["dat_split", "compare_folders"], "dry-run")
            assert started.wait(5)
            assert mgr.cancel() is True
            release.set()
            mgr.wait(5)

        assert job.steps[0].state == "done"
        assert job.steps[1].state == "cancelled"
        assert job.status == "cancelled"

    def test_cancel_without_job_returns_false(self) -> None:
        assert JobManager().cancel() is False

    def test_snapshot_reports_job(self, config_factory) -> None:
        config_factory()
        mgr = JobManager()
        assert mgr.snapshot()["job"] is None
        mgr.start(["compare_folders"], "dry-run", wait=True)
        snap = mgr.snapshot()
        assert snap["running"] is False
        assert snap["job"]["status"] == "done"
        assert snap["last_seq"] == mgr.events.last_seq


class TestLogHandlerRobustness:
    def test_broken_event_log_does_not_raise(self) -> None:
        from emupipeline.web.runner import _EventLogHandler

        class Broken(EventLog):
            def publish(self, event_type: str, **data: Any) -> dict[str, Any]:
                raise RuntimeError("full")

        handler = _EventLogHandler(Broken(), "job")
        record = logging.LogRecord("x", logging.INFO, "", 0, "msg", (), None)
        with patch.object(handler, "handleError") as handle_error:
            handler.emit(record)
        handle_error.assert_called_once()


class TestProgressEvents:
    def test_progress_events_published(self, config_factory) -> None:
        from unittest.mock import patch

        from emupipeline.core.registry import get_step

        def fake_run(self, **kw) -> None:
            from pathlib import Path

            self.begin_files(1)
            self.record_file(Path("/x/a.mkv"), "optimized", before=10, after=5)
            self.end_files()

        config_factory()
        mgr = JobManager()
        with patch.object(get_step("compare_folders"), "run", fake_run):
            mgr.start(["compare_folders"], "normal", wait=True)
        events = [e for e in mgr.events.since(0) if e["type"] == "progress"]
        assert events
        assert events[-1]["step"] == "compare_folders"
        assert events[-1]["progress"]["done"] == 1
        last_step = [e for e in mgr.events.since(0) if e["type"] == "step"][-1]["step"]
        assert last_step["savings"].startswith("Decrease")


class TestReverify:
    """EVS-WO-007 T1: the option --reverify is also valid in the panel."""

    @pytest.mark.parametrize("asked", [True, False])
    def test_flag_reaches_the_steps(self, config_factory: Any, asked: bool) -> None:
        from emupipeline.core.context import reverify_requested
        from emupipeline.core.registry import get_all_steps

        config_factory()
        seen: list[bool] = []
        step_cls = get_all_steps()["compare_folders"]
        original = step_cls.run

        def spy(self: Any, *args: Any, **kwargs: Any) -> Any:
            seen.append(reverify_requested())
            return original(self, *args, **kwargs)

        manager = JobManager()
        with patch.object(step_cls, "run", spy):
            job = manager.start(["compare_folders"], "dry-run", reverify=asked, wait=True)
        assert seen == [asked]
        assert job.to_dict()["reverify"] is asked


class TestRunLock:
    def test_job_fails_with_who_holds_the_lock(self, config_factory: Any) -> None:
        from emupipeline.core import runlock

        cfg = config_factory()
        with runlock.hold(cfg.base_dir, "run in the terminal"):
            job = JobManager().start(["compare_folders"], "normal", wait=True)
        assert job.status == "failed"
        assert job.error is not None and "run in the terminal" in job.error
