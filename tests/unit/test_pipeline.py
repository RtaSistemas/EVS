"""
Testes para emupipeline.core.pipeline (executor único) e emupipeline.core.context.
"""

from __future__ import annotations

import threading
from typing import Any
from unittest.mock import patch

import pytest

from emupipeline.core.context import run_overrides, threads_override
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.pipeline import Pipeline, make_step, sort_steps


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
        step = make_step(_cls("kpi_report"), ExecutionMode.DRY_RUN, None)
        assert step.threads == 2
        with run_overrides(threads=5):
            assert step.threads == 5


class TestHelpers:
    def test_sort_and_dedupe(self, config_factory: Any) -> None:
        config_factory()
        order = sort_steps([_cls("kpi_report"), _cls("dat_split"), _cls("kpi_report")])
        assert [c.meta.id for c in order] == ["dat_split", "kpi_report"]

    def test_make_step_passes_only_accepted_args(self, config_factory: Any) -> None:
        config_factory()
        clean = make_step(_cls("clean_originals"), ExecutionMode.NORMAL, None, confirmed=True)
        assert clean._confirmed is True
        kpi = make_step(_cls("kpi_report"), ExecutionMode.DRY_RUN, None, confirmed=True)
        assert kpi._mode == ExecutionMode.DRY_RUN


class TestPipeline:
    def test_runs_and_reports_steps(self, config_factory: Any) -> None:
        config_factory()
        seen: list[str] = []
        p = Pipeline(
            [_cls("kpi_report")], ExecutionMode.DRY_RUN, on_step=lambda s: seen.append(s.state)
        )
        result = p.run()
        assert result.status == "done"
        assert seen == ["running", "done"]
        assert "metrics.json" in result.reports

    def test_logged_error_marks_step(self, config_factory: Any) -> None:
        config_factory()

        def boom(self: Any, **kw: Any) -> None:
            self.logger.error("igir não encontrado")

        with patch.object(_cls("dat_split"), "run", boom):
            result = Pipeline([_cls("dat_split"), _cls("kpi_report")], ExecutionMode.DRY_RUN).run()
        assert [s.state for s in result.steps] == ["error", "cancelled"]
        assert result.steps[0].error == "igir não encontrado"
        assert result.status == "failed"

    def test_decide_continue_overrides_stop_on_error(self, config_factory: Any) -> None:
        config_factory()
        asked: list[str] = []

        def ask(step: Any) -> bool:
            asked.append(step.id)
            return True

        with patch.object(_cls("dat_split"), "run", side_effect=RuntimeError("x")):
            result = Pipeline(
                [_cls("dat_split"), _cls("kpi_report")], ExecutionMode.DRY_RUN, decide_continue=ask
            ).run()
        assert asked == ["dat_split"]
        assert result.steps[1].state == "done"

    def test_cancel_before_start(self, config_factory: Any) -> None:
        config_factory()
        cancel = threading.Event()
        cancel.set()
        result = Pipeline([_cls("kpi_report")], ExecutionMode.DRY_RUN, cancel=cancel).run()
        assert result.status == "cancelled"
        assert result.steps[0].state == "cancelled"

    def test_audit_mode_creates_report_when_missing(
        self, config_factory: Any, tmp_project: Any
    ) -> None:
        config_factory()
        p = Pipeline([_cls("kpi_report")], ExecutionMode.AUDIT)
        assert isinstance(p.audit, AuditReport)
        result = p.run()
        assert "audit_report.html" in result.reports

    def test_given_dat_is_used(self, config_factory: Any, sample_dat: Any) -> None:
        config_factory()
        from emupipeline.core.dat_manager import DatMaster

        result = Pipeline(
            [_cls("validate_roms")], ExecutionMode.DRY_RUN, dat=DatMaster(sample_dat)
        ).run()
        assert result.steps[0].stats.get("dat_total") == 4

    def test_no_reports_folder(self, config_factory: Any) -> None:
        config_factory()
        with patch("emupipeline.core.config.cfg.get", side_effect=lambda *a, **k: None):
            p = Pipeline([], ExecutionMode.DRY_RUN)
            assert p._export(object()) == []

    def test_report_write_failure_is_logged(self, config_factory: Any) -> None:
        config_factory()

        class Broken:
            def export_json(self, path: Any) -> None:
                raise OSError("disco cheio")

        p = Pipeline([], ExecutionMode.DRY_RUN)
        assert p._export(Broken()) == []


class TestCliFunctions:
    def test_run_pipeline_returns_result(self, config_factory: Any) -> None:
        config_factory()
        from emupipeline.cli import _run_pipeline

        result = _run_pipeline(
            mode=ExecutionMode.DRY_RUN, stop_on_error=False, skip_steps={1, 2, 5, 6, 8, 9, 12}
        )
        assert [s.id for s in result.steps] == ["kpi_report"]

    def test_step_by_number_prints_summary(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        from emupipeline.cli import _run_step_by_number

        result = _run_step_by_number(10, ExecutionMode.DRY_RUN, threads=3)
        assert result is not None and result.status == "done"
        out = capsys.readouterr().out
        assert "Relatório KPI" in out and "concluída" in out
        assert _run_step_by_number(999, ExecutionMode.DRY_RUN) is None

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
        assert result is not None and result.status == "failed"
