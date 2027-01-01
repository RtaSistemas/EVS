"""
Tests for emupipeline.core.pipeline (the only executor) and emupipeline.core.context.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from emupipeline.core.context import run_overrides, threads_override
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.pipeline import Pipeline, make_step, sort_steps

if TYPE_CHECKING:
    from pathlib import Path


def _cls(step_id: str) -> Any:
    from emupipeline.core.registry import get_step

    return get_step(step_id)


class TestContext:
    def test_override_is_scoped(self) -> None:
        assert threads_override() is None
        with run_overrides(threads=9):
            assert threads_override() == 9
        assert threads_override() is None

    def test_override_does_not_leak_to_other_threads(self) -> None:
        seen: list[Any] = []
        with run_overrides(threads=9):
            t = threading.Thread(target=lambda: seen.append(threads_override()))
            t.start()
            t.join()
        assert seen == [None]

    def test_step_threads_property(self, config_factory: Any) -> None:
        config_factory()
        step = make_step(_cls("compare_folders"), ExecutionMode.DRY_RUN, None)
        assert step.threads == 2
        with run_overrides(threads=5):
            assert step.threads == 5


class TestHelpers:
    def test_sort_and_dedupe(self, config_factory: Any) -> None:
        config_factory()
        order = sort_steps([_cls("compare_folders"), _cls("dat_split"), _cls("compare_folders")])
        assert [c.meta.id for c in order] == ["dat_split", "compare_folders"]

    def test_make_step_passes_only_accepted_args(self, config_factory: Any) -> None:
        config_factory()
        kpi = make_step(_cls("compare_folders"), ExecutionMode.DRY_RUN, None)
        assert kpi._mode == ExecutionMode.DRY_RUN


class TestPipeline:
    def test_runs_and_reports_steps(self, config_factory: Any) -> None:
        config_factory()
        seen: list[str] = []
        p = Pipeline(
            [_cls("compare_folders")], ExecutionMode.DRY_RUN, on_step=lambda s: seen.append(s.state)
        )
        result = p.run()
        assert result.status == "done"
        assert seen == ["running", "done"]
        assert "metrics.json" in result.reports

    def test_logged_error_marks_step(self, config_factory: Any) -> None:
        config_factory()

        def boom(self: Any, **kw: Any) -> None:
            self.logger.error("cannot find igir")

        with patch.object(_cls("dat_split"), "run", boom):
            result = Pipeline(
                [_cls("dat_split"), _cls("compare_folders")], ExecutionMode.DRY_RUN
            ).run()
        assert [s.state for s in result.steps] == ["error", "cancelled"]
        assert result.steps[0].error == "cannot find igir"
        assert result.status == "failed"

    def test_decide_continue_overrides_stop_on_error(self, config_factory: Any) -> None:
        config_factory()
        asked: list[str] = []

        def ask(step: Any) -> bool:
            asked.append(step.id)
            return True

        with patch.object(_cls("dat_split"), "run", side_effect=RuntimeError("x")):
            result = Pipeline(
                [_cls("dat_split"), _cls("compare_folders")],
                ExecutionMode.DRY_RUN,
                decide_continue=ask,
            ).run()
        assert asked == ["dat_split"]
        assert result.steps[1].state == "done"

    def test_cancel_before_start(self, config_factory: Any) -> None:
        config_factory()
        cancel = threading.Event()
        cancel.set()
        result = Pipeline([_cls("compare_folders")], ExecutionMode.DRY_RUN, cancel=cancel).run()
        assert result.status == "cancelled"
        assert result.steps[0].state == "cancelled"

    def test_audit_mode_creates_report_when_missing(
        self, config_factory: Any, tmp_project: Any
    ) -> None:
        config_factory()
        p = Pipeline([_cls("compare_folders")], ExecutionMode.AUDIT)
        assert isinstance(p.audit, AuditReport)
        result = p.run()
        assert "audit_report.html" in result.reports

    def test_given_dat_is_used(
        self, config_factory: Any, sample_dat: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config_factory()
        from emupipeline.core.dat_manager import DatMaster

        step, seen = _cls("generate_metadata"), []
        monkeypatch.setattr(step, "run", lambda self, dat=None, **kw: seen.append(dat))
        dat = DatMaster(sample_dat)
        Pipeline([step], ExecutionMode.DRY_RUN, dat=dat).run()
        assert seen == [dat]

    def test_no_reports_folder(self, config_factory: Any) -> None:
        config_factory()
        with patch("emupipeline.core.config.AppConfig.get", side_effect=lambda *a, **k: None):
            p = Pipeline([], ExecutionMode.DRY_RUN)
            assert p._export(object()) == []

    def test_report_write_failure_is_logged(self, config_factory: Any) -> None:
        config_factory()

        class Broken:
            def export_json(self, path: Any) -> None:
                raise OSError("the disk is full")

        p = Pipeline([], ExecutionMode.DRY_RUN)
        assert p._export(Broken()) == []

    def test_report_value_error_is_logged_not_raised(self, config_factory: Any) -> None:
        config_factory()

        class Broken:
            def export_json(self, path: Any) -> None:
                raise UnicodeEncodeError("utf-8", "\udce9", 0, 1, "surrogates not allowed")

        p = Pipeline([], ExecutionMode.DRY_RUN)
        with patch.object(p.log, "warning") as warn:
            assert p._export(Broken()) == []
        (msg,) = warn.call_args.args
        assert msg.startswith("Cannot write the reports to ")
        assert "surrogates not allowed" in msg

    def test_audit_with_a_non_utf8_name_finishes(
        self, config_factory: Any, tmp_project: Any
    ) -> None:
        """A latin-1 name in the audit report made Pipeline.run() raise."""
        import json
        import os

        from emupipeline.core.step_interface import StepMeta

        config_factory()

        class Dummy:
            meta = StepMeta("d", "D", "g", "d", pipeline_order=1)

            def __init__(self, mode: Any = None, audit: Any = None) -> None:
                self.audit = audit

            def run(self) -> None:
                self.audit.record(step="d", action="x", source=os.fsdecode(b"/x/caf\xe9.png"))

            def get_stats(self) -> dict[str, int]:
                return {}

        result = Pipeline([Dummy], ExecutionMode.AUDIT).run()
        assert result.status == "done"
        assert {"audit_report.json", "audit_report.html"} <= set(result.reports)
        data = json.loads(
            (tmp_project / "output" / "reports" / "audit_report.json").read_text(encoding="utf-8")
        )
        assert data["operations"][0]["source"] == "/x/caf\\xe9.png"


class TestCliFunctions:
    def test_run_pipeline_returns_result(self, config_factory: Any) -> None:
        config_factory()
        from emupipeline.cli import _run_pipeline

        result = _run_pipeline(
            mode=ExecutionMode.DRY_RUN,
            stop_on_error=False,
            skip_steps={
                "dat_split",
                "rom_manager",
                "organize_images",
                "convert_webp",
                "optimize_videos",
                "compress_roms",
            },
        )
        assert [s.id for s in result.steps] == ["generate_metadata"]

    def test_one_step_prints_summary(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        from emupipeline.cli import _run_step

        result = _run_step(_cls("compare_folders"), ExecutionMode.DRY_RUN, threads=3)
        assert result.status == "done"
        out = capsys.readouterr().out
        assert "Compare folders" in out and "completed" in out

    def test_full_pipeline_aborts_on_missing_tools(self, config_factory: Any) -> None:
        config_factory()
        from emupipeline.cli import run_full_pipeline

        with (
            patch(
                "emupipeline.core.env_checker.EnvironmentChecker.has_critical_failures",
                return_value=True,
            ),
            pytest.raises(SystemExit, match="tools install"),
        ):
            run_full_pipeline(ExecutionMode.DRY_RUN)

    def test_full_pipeline_asks_after_error(self, config_factory: Any) -> None:
        config_factory()
        from emupipeline.cli import run_full_pipeline

        with (
            patch(
                "emupipeline.core.env_checker.EnvironmentChecker.has_critical_failures",
                return_value=False,
            ),
            patch.object(_cls("dat_split"), "run", side_effect=RuntimeError("x")),
            patch("builtins.input", return_value="n") as ask,
        ):
            result = run_full_pipeline(ExecutionMode.DRY_RUN, AuditReport())
        ask.assert_called_once()
        assert result.status == "failed"


def _fake_file_run(self: Any, **kw: Any) -> None:
    """False run() that uses the file counter of BaseProcessor."""
    from pathlib import Path

    self.begin_files(2)
    self.record_file(Path("/x/a.mkv"), "optimized", before=100, after=40)
    self.record_file(Path("/x/b.mkv"), "skipped_codec")
    self.end_files()


def _cancel_midway(self: Any, **kw: Any) -> None:
    """run() that gets the cancel after the first file (as from the button of the panel)."""
    from pathlib import Path

    self.begin_files(3)
    for name in ("a", "b", "c"):
        if self.cancelled:
            break
        self.record_file(Path(f"/x/{name}.mkv"), "processed")
        self.context.cancel.set()
    self.end_files()


class TestCancelDuringAStep:
    def test_the_step_sees_the_pipeline_cancel_and_ends_cancelled(
        self, config_factory: Any
    ) -> None:
        config_factory()
        cancel = threading.Event()
        with patch.object(_cls("compare_folders"), "run", _cancel_midway):
            p = Pipeline(
                [_cls("compare_folders"), _cls("image_triage")], ExecutionMode.DRY_RUN,
                cancel=cancel,
            )  # fmt: skip
            result = p.run()
        assert cancel.is_set()
        assert result.status == "cancelled"
        assert [s.state for s in result.steps] == ["cancelled", "cancelled"]
        assert result.steps[0].stats == {"processed": 1}
        assert result.steps[0].error is None

    def test_a_step_that_finished_before_the_cancel_is_done(self, config_factory: Any) -> None:
        config_factory()
        with patch.object(_cls("compare_folders"), "run", _fake_file_run):
            result = Pipeline([_cls("compare_folders")], ExecutionMode.DRY_RUN).run()
        assert result.steps[0].state == "done"


class TestProgress:
    def test_progress_labels_savings_and_report(self, config_factory: Any) -> None:
        config_factory()
        progress: list[dict[str, Any]] = []
        with patch.object(_cls("compare_folders"), "run", _fake_file_run):
            p = Pipeline(
                [_cls("compare_folders")],
                ExecutionMode.NORMAL,
                on_progress=lambda s: progress.append(dict(s.progress or {})),
            )
            result = p.run()
        assert progress[-1]["done"] == 2
        step = result.steps[0]
        assert step.labels["skipped_codec"] == "skipped — already in the target codec"
        assert step.savings is not None
        assert step.savings.startswith("Decrease: 60 B")
        assert step.file_report is not None
        assert step.file_report in result.reports
        d = step.to_dict()
        assert d["progress"]["total"] == 2
        assert d["file_report"] == step.file_report


class TestRunContext:
    """One run_id and one config for each run (WO-001 T13a)."""

    def _spy(self, seen: list[Any]) -> Any:
        def fake_run(self: Any, **kw: Any) -> None:
            seen.append((self.context.run_id, self.context.config))

        return fake_run

    def test_each_run_has_its_own_id(self, config_factory: Any) -> None:
        config_factory()
        seen: list[Any] = []
        with patch.object(_cls("compare_folders"), "run", self._spy(seen)):
            Pipeline([_cls("compare_folders")], ExecutionMode.DRY_RUN).run()
            Pipeline([_cls("compare_folders")], ExecutionMode.DRY_RUN).run()
        assert seen[0][0] != seen[1][0]

    def test_steps_of_one_run_share_id_and_config(self, config_factory: Any) -> None:
        config_factory()
        seen: list[Any] = []
        spy = self._spy(seen)
        with (
            patch.object(_cls("compare_folders"), "run", spy),
            patch.object(_cls("optimize_videos"), "run", spy),
        ):
            p = Pipeline([_cls("compare_folders"), _cls("optimize_videos")], ExecutionMode.DRY_RUN)
            p.run()
        assert len(seen) == 2
        assert seen[0][0] == seen[1][0] == p.context.run_id
        assert seen[0][1] is seen[1][1]

    def test_reload_during_run_does_not_change_the_run(self, config_factory: Any) -> None:
        import emupipeline.core.config as cfg_module

        config_factory({"global": {"threads": 3}})
        seen: list[Any] = []

        def first(self: Any, **kw: Any) -> None:
            cfg_module.reload_config()  # as the button "Reload config"
            seen.append(self.context.config)

        def second(self: Any, **kw: Any) -> None:
            seen.append(self.context.config)

        with (
            patch.object(_cls("optimize_videos"), "run", first),
            patch.object(_cls("compare_folders"), "run", second),
        ):
            Pipeline(
                [_cls("optimize_videos"), _cls("compare_folders")], ExecutionMode.DRY_RUN
            ).run()
        assert seen[0] is seen[1]
        assert seen[0] is not cfg_module.get_config().schema  # the reload made a different schema

    def test_run_id_sorts_by_time(self) -> None:
        import re

        from emupipeline.core.run_context import new_run_id

        assert re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", new_run_id())

    def test_step_outside_pipeline_gets_a_context(self, config_factory: Any) -> None:
        config_factory()
        step = make_step(_cls("compare_folders"), ExecutionMode.DRY_RUN, None)
        assert step.context.base_dir == step.config.base_dir
        assert step.context.section("global").threads == 2


class TestStepConfigComesFromRun:
    """Steps made in a run read the config of the run, not the one of the process."""

    def test_step_config_is_run_config(self, config_factory: Any) -> None:
        import emupipeline.core.config as cfg_module

        run_cfg = config_factory({"global": {"threads": 3}})
        seen: list[Any] = []

        def spy(self: Any, **kw: Any) -> None:
            cfg_module.reload_config()  # a different object for the next runs
            seen.append(self.config)

        with patch.object(_cls("compare_folders"), "run", spy):
            Pipeline([_cls("compare_folders")], ExecutionMode.DRY_RUN, config=run_cfg).run()
        assert seen == [run_cfg]
        assert cfg_module.get_config() is not run_cfg

    def test_dat_and_reports_come_from_the_run_config(
        self, config_factory: Any, tmp_path: Path, sample_dat: Path
    ) -> None:
        """Pipeline(config=X): the DAT and the metrics.json obey X, not the config of the process."""
        import emupipeline.core.config as cfg_module
        from emupipeline.core import pipeline as pipeline_module

        run_reports = tmp_path / "reports-of-the-run"
        run_cfg = config_factory(
            {"paths": {"dat_file": str(sample_dat), "output_reports": str(run_reports)}}
        )
        config_factory({"paths": {"dat_file": str(tmp_path / "other.dat")}})
        cfg_module.reload_config()  # the process now points to a different DAT and a different folder
        seen: list[Any] = []
        real = pipeline_module.load_dat

        def spy(log: Any, cfg: Any = None) -> Any:
            seen.append(cfg)
            return real(log, cfg)

        from emupipeline.core.registry import get_all_steps

        dat_step = next(c for c in get_all_steps().values() if c.meta.requires_dat)
        with (
            patch.object(pipeline_module, "load_dat", spy),
            patch.object(dat_step, "run", lambda self, **kw: None),
        ):
            Pipeline([dat_step], ExecutionMode.DRY_RUN, config=run_cfg).run()
        assert seen == [run_cfg]
        assert (run_reports / "metrics.json").is_file()

    def test_outside_a_run_uses_process_config(self, config_factory: Any) -> None:
        from emupipeline.core.run_context import active_context

        app = config_factory()
        assert active_context() is None
        assert _cls("compare_folders")().config is app


class TestRunLock:
    """Failure report, item 4: two runs do not change the same library at the same time."""

    def test_normal_run_is_refused_while_another_holds_the_lock(self, config_factory) -> None:
        from emupipeline.core import runlock
        from emupipeline.core.execution_mode import ExecutionMode
        from emupipeline.core.pipeline import Pipeline
        from emupipeline.core.registry import get_all_steps

        cfg = config_factory()
        step_cls = get_all_steps()["compare_folders"]
        ran: list[bool] = []
        original = step_cls.run

        def spy(self, *args, **kwargs):
            ran.append(True)
            return original(self, *args, **kwargs)

        with (
            runlock.hold(cfg.base_dir, "other terminal"),
            patch.object(step_cls, "run", spy),
            pytest.raises(runlock.RunInProgress),
        ):
            Pipeline([step_cls], ExecutionMode.NORMAL).run()
        assert ran == []  # no step started

    @pytest.mark.parametrize("mode", ["DRY_RUN", "AUDIT"])
    def test_safe_modes_do_not_need_the_lock(self, config_factory, mode: str) -> None:
        from emupipeline.core import runlock
        from emupipeline.core.execution_mode import ExecutionMode
        from emupipeline.core.pipeline import Pipeline
        from emupipeline.core.registry import get_all_steps

        cfg = config_factory()
        with runlock.hold(cfg.base_dir, "other terminal"):
            result = Pipeline([get_all_steps()["compare_folders"]], ExecutionMode[mode]).run()
        assert result.status == "done"

    def test_the_lock_is_released_after_the_run(self, config_factory) -> None:
        from emupipeline.core import runlock
        from emupipeline.core.execution_mode import ExecutionMode
        from emupipeline.core.pipeline import Pipeline
        from emupipeline.core.registry import get_all_steps

        cfg = config_factory()
        Pipeline([get_all_steps()["compare_folders"]], ExecutionMode.NORMAL).run()
        with runlock.hold(cfg.base_dir, "after"):
            pass


class TestSequence:
    """The sequence of the run: the recommended one, or the one that the person selected."""

    def test_every_step_has_a_place_that_follows_the_hints(self, config_factory: Any) -> None:
        """The recommended sequence never causes a sequence warning."""
        from emupipeline.core.pipeline import order_warnings
        from emupipeline.core.registry import autodiscover, get_all_steps

        config_factory()
        autodiscover()
        steps = get_all_steps()
        order = sort_steps(list(steps.values()))
        assert order_warnings(order) == []
        assert len({c.meta.place for c in order}) == len(order)  # no equal places
        for cls in order:
            assert {h.step for h in cls.meta.after} <= set(steps)

    def test_manual_steps_go_where_they_belong(self, config_factory: Any) -> None:
        """Before, the enlargement (manual) went to the end: after the WebP and the gamelist."""
        config_factory()
        ids = ["generate_metadata", "convert_webp", "upscale_images", "organize_images"]
        order = [c.meta.id for c in sort_steps([_cls(i) for i in ids])]
        assert order == ["organize_images", "upscale_images", "convert_webp", "generate_metadata"]

    def test_a_step_without_a_place_uses_the_pipeline_order(self) -> None:
        from emupipeline.core.step_interface import StepMeta

        assert StepMeta("x", "X", "g", "d", pipeline_order=35).place == 35
        assert StepMeta("x", "X", "g", "d", pipeline_order=35, position=7).place == 7

    def test_chosen_order_is_kept_and_a_bad_one_is_told(self, config_factory: Any) -> None:
        config_factory()
        classes = [_cls("generate_metadata"), _cls("organize_images"), _cls("generate_metadata")]
        pipe = Pipeline(classes, ExecutionMode.DRY_RUN, keep_order=True)
        assert [s.id for s in pipe.steps] == ["generate_metadata", "organize_images"]
        with patch.object(pipe.log, "warning") as warning:
            pipe.run()
        (said,) = [c.args[0] for c in warning.call_args_list if "must be before" in c.args[0]]
        assert said.startswith("Sequence: “Organize pictures” must be before “Make")
