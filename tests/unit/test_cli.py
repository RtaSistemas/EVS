"""
Tests for the interface options of emupipeline.cli (--web and the message of --tui).
"""

from __future__ import annotations

import sys
from unittest.mock import MagicMock, patch

import pytest

from emupipeline import cli


def _main(*argv: str) -> None:
    with patch.object(sys, "argv", ["emupipeline", *argv]):
        cli.main()


class TestWebOption:
    def test_web_calls_launcher_with_defaults(self, config_factory):
        config_factory()
        with patch.object(cli, "_launch_web") as launch:
            _main("--web")
        launch.assert_called_once_with("127.0.0.1", 8765, open_browser=True)

    def test_web_accepts_host_port_and_no_browser(self, config_factory):
        config_factory()
        with patch.object(cli, "_launch_web") as launch:
            _main("--web", "--host", "0.0.0.0", "--port", "9000", "--no-browser")  # noqa: S104 — test value; nothing is opened
        launch.assert_called_once_with("0.0.0.0", 9000, open_browser=False)  # noqa: S104 — test value; nothing is opened

    def test_launcher_explains_missing_extra(self, capsys):
        with (
            patch.dict(sys.modules, {"emupipeline.web.server": None}),
            pytest.raises(SystemExit) as exc,
        ):
            cli._launch_web("127.0.0.1", 8765)
        assert exc.value.code == 1
        assert "emupipeline[web]" in capsys.readouterr().out

    def test_launcher_calls_serve(self):
        pytest.importorskip("fastapi")
        with patch("emupipeline.web.server.serve") as serve:
            cli._launch_web("127.0.0.1", 8765, open_browser=False)
        # cli.py prints the address (no print outside cli.py — WO-001 T7).
        serve.assert_called_once_with(
            host="127.0.0.1", port=8765, open_browser=False, announce=print
        )


class TestRemovedTui:
    def test_tui_points_to_web(self, config_factory, capsys):
        config_factory()
        with pytest.raises(SystemExit) as exc:
            _main("--tui")
        assert exc.value.code == 2
        assert "--web" in capsys.readouterr().out


class TestReverifyFlag:
    def test_reverify_reaches_pipeline(self, config_factory, monkeypatch) -> None:
        import sys
        from unittest.mock import patch

        import pytest

        from emupipeline import cli

        config_factory()
        seen: list[bool] = []

        def fake_run(self, **kw) -> None:
            from emupipeline.core.context import reverify_requested

            seen.append(reverify_requested())

        from emupipeline.core.registry import get_step

        cls = get_step("compare_folders")
        monkeypatch.setattr(sys, "argv", ["emupipeline", "--step", "compare_folders", "--reverify"])
        with patch.object(cls, "run", fake_run), pytest.raises(SystemExit):
            cli.main()
        assert seen == [True]


class TestDispatchSubcommands:
    @pytest.mark.parametrize(
        ("word", "target"),
        [("trash", "emupipeline.trash.cli.main"), ("tools", "emupipeline.tools.cli.main")],
    )
    def test_subcommand_dispatch(self, word: str, target: str) -> None:
        with patch(target, return_value=3) as sub, pytest.raises(SystemExit) as exc:
            _main(word, "list")
        sub.assert_called_once_with(["list"])
        assert exc.value.code == 3


class TestModesAndOptions:
    def test_list_steps(self, config_factory, capsys) -> None:
        config_factory()
        with pytest.raises(SystemExit) as exc:
            _main("--list-steps")
        assert exc.value.code == 0
        out = capsys.readouterr().out
        assert "compare_folders" in out and "Pipeline" in out

    @pytest.mark.parametrize(("critical", "code"), [(False, 0), (True, 1)])
    def test_check_env(self, config_factory, capsys, critical: bool, code: int) -> None:
        config_factory()
        with (
            patch("emupipeline.core.env_checker.EnvironmentChecker") as checker_cls,
            pytest.raises(SystemExit) as exc,
        ):
            checker = checker_cls.return_value
            checker.report.return_value = "REPORTS"
            checker.has_critical_failures.return_value = critical
            _main("--check-env")
        assert exc.value.code == code
        out = capsys.readouterr().out
        assert "REPORTS" in out
        assert ("tools install --missing" in out) is critical

    def test_nothing_configured_says_where_to_configure(
        self, tmp_path, monkeypatch, capsys
    ) -> None:
        """Without a configuration: a short instruction, no traceback (EVS-WO-006)."""
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        with pytest.raises(SystemExit) as exc:
            _main("--pipeline")
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "emupipeline --web" in err and "Traceback" not in err

    def test_check_env_without_config_says_where_to_configure(
        self, tmp_path, monkeypatch, capsys
    ) -> None:
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        with pytest.raises(SystemExit) as exc:
            _main("--check-env")
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "emupipeline --web" in err and "Traceback" not in err

    def test_check_env_with_invalid_config_exits_2(self, tmp_path, monkeypatch, capsys) -> None:
        bad = tmp_path / "config.yaml"
        bad.write_text("videos: {crf: much}\n", encoding="utf-8")
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(bad))
        with pytest.raises(SystemExit) as exc:
            _main("--check-env")
        assert exc.value.code == 2
        assert "crf" in capsys.readouterr().err

    def test_run_refused_while_another_process_holds_the_lock(self, config_factory, capsys) -> None:
        from emupipeline.core import runlock
        from emupipeline.core.config import get_config

        config_factory()
        with (
            runlock.hold(get_config().base_dir, "run in the panel"),
            pytest.raises(SystemExit) as exc,
        ):
            _main("--step", "compare_folders")
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "run in the panel" in err and "Traceback" not in err

    def test_config_subcommand_is_dispatched(self, config_factory, capsys) -> None:
        config_factory({"global": {"threads": 7}})
        with pytest.raises(SystemExit) as exc:
            _main("config", "get", "global.threads")
        assert exc.value.code == 0 and capsys.readouterr().out == "7\n"

    @pytest.mark.parametrize(("flag", "mode"), [("--dry-run", "DRY_RUN"), ("--audit", "AUDIT")])
    def test_step_in_safe_mode(self, config_factory, capsys, flag: str, mode: str) -> None:
        config_factory()
        failed = type("R", (), {"status": "failed"})()
        with (
            patch.object(cli, "_run_step", return_value=failed) as run,
            pytest.raises(SystemExit) as exc,
        ):
            _main(flag, "--step", "compare_folders")
        assert exc.value.code == 1
        assert run.call_args[0][0].meta.id == "compare_folders"
        assert run.call_args[0][1].name == mode

    def test_real_step_dry_run_prints_summary(self, config_factory, capsys) -> None:
        from emupipeline.core.execution_mode import ExecutionMode
        from emupipeline.core.registry import get_step

        config_factory()
        cli._run_step(get_step("compare_folders"), ExecutionMode.DRY_RUN)
        assert "Run" in capsys.readouterr().out

    def test_pipeline_with_skip(self, config_factory) -> None:
        config_factory()
        fake = type("R", (), {"status": "done"})()
        with (
            patch.object(cli, "_run_pipeline", return_value=fake) as run,
            patch.object(cli, "_print_result"),
            pytest.raises(SystemExit) as exc,
        ):
            _main(
                "--dry-run", "--pipeline", "--skip", "dat_split, rom_manager", "--continue-on-error"
            )
        assert exc.value.code == 0
        kwargs = run.call_args.kwargs
        assert kwargs["skip_steps"] == {"dat_split", "rom_manager"}
        assert kwargs["stop_on_error"] is False

    def test_pipeline_leaves_out_what_was_never_configured(
        self, config_factory, tmp_project, sample_dat, capsys
    ) -> None:
        """Without videos, the step optimize_videos failed and the pipeline stopped before the
        gamelist."""
        from emupipeline import cli
        from emupipeline.core.execution_mode import ExecutionMode

        config_factory({"paths": {"videos": None}})
        with (
            patch("emupipeline.core.pipeline.Pipeline.run") as run,
            patch("emupipeline.core.pipeline.Pipeline.__init__", return_value=None) as init,
        ):
            cli._run_pipeline(mode=ExecutionMode.DRY_RUN)
        run.assert_called_once()
        ids = [c.meta.id for c in init.call_args.args[0]]
        assert "optimize_videos" not in ids and "generate_metadata" in ids
        assert "Videos (paths.videos)" in capsys.readouterr().out

    def test_a_configured_folder_that_is_gone_still_fails(
        self, config_factory, tmp_project, sample_dat
    ) -> None:
        """A disk that is not connected must not become "nothing to do"."""
        from emupipeline import cli
        from emupipeline.core.execution_mode import ExecutionMode

        config_factory({"paths": {"videos": str(tmp_project / "disk" / "videos")}})
        result = cli._run_pipeline(mode=ExecutionMode.DRY_RUN, stop_on_error=False)
        states = {s.id: s.state for s in result.steps}
        assert states["optimize_videos"] == "error"

    def test_nothing_configured_says_what_to_do(self, config_factory, tmp_path) -> None:
        import emupipeline.core.config as m
        from emupipeline import cli
        from emupipeline.core import settings
        from emupipeline.core.execution_mode import ExecutionMode

        base = str(tmp_path / "blank")
        settings.save(
            {"schema_version": m.SCHEMA_VERSION, "global": {"base_dir": base}}, source="test"
        )
        m.reset_config()
        with pytest.raises(SystemExit, match="emupipeline --web"):
            cli._run_pipeline(mode=ExecutionMode.DRY_RUN)

    def test_help_lists_the_other_commands(self, capsys) -> None:
        from emupipeline import cli

        with patch("sys.argv", ["emupipeline", "--help"]), pytest.raises(SystemExit):
            cli.main()
        text = capsys.readouterr().out
        for name in ("config", "tools", "trash", "catalog", "dats", "archive", "upscale-bench"):
            assert f"emupipeline {name} " in text

    def test_run_pipeline_skips_steps(self, config_factory) -> None:
        from emupipeline.core.execution_mode import ExecutionMode

        config_factory()
        with patch("emupipeline.core.pipeline.Pipeline") as pipe:
            cli._run_pipeline(mode=ExecutionMode.DRY_RUN, skip_steps={"dat_split"})
        ids = [c.meta.id for c in pipe.call_args[0][0]]
        assert "dat_split" not in ids and ids

    def test_keyboard_interrupt_exits_quietly_with_130(self, config_factory, capsys) -> None:
        """Ctrl+C: no traceback, and the code of an interruption (130), not 0 (success)."""
        config_factory()
        with (
            patch.object(cli, "interactive_menu", side_effect=KeyboardInterrupt),
            pytest.raises(SystemExit) as exc,
        ):
            _main()
        assert exc.value.code == 130
        assert "Exit." in capsys.readouterr().out

    def test_full_disk_is_said_without_a_traceback(self, config_factory, capsys) -> None:
        config_factory()
        full = OSError(28, "No space left on device")
        with (
            patch.object(cli, "interactive_menu", side_effect=full),
            pytest.raises(SystemExit) as exc,
        ):
            _main()
        err = capsys.readouterr().err
        assert exc.value.code == 1
        assert "the disk is full" in err and "Traceback" not in err

    def test_unexpected_error_exits_1(self, config_factory, capsys) -> None:
        config_factory()
        with (
            patch.object(cli, "interactive_menu", side_effect=RuntimeError("boom")),
            pytest.raises(SystemExit) as exc,
        ):
            _main()
        assert exc.value.code == 1
        assert "Fatal error: boom" in capsys.readouterr().err


class TestInteractiveMenu:
    def _menu(self, answers: list[str]):
        from emupipeline.core.execution_mode import ExecutionMode

        it = iter(answers)

        def fake_input(prompt: str = "") -> str:
            try:
                return next(it)
            except StopIteration:
                raise EOFError from None

        with patch("builtins.input", fake_input):
            cli.interactive_menu(ExecutionMode.DRY_RUN)

    def test_menu_lists_groups_and_exits(self, config_factory, capsys) -> None:
        config_factory()
        self._menu(["abc", "0"])
        out = capsys.readouterr().out
        assert "FULL PIPELINE" in out
        assert "The option 'abc' is not valid" in out
        assert "0. Exit" in out

    def test_menu_runs_step_and_full_pipeline(self, config_factory, capsys) -> None:
        config_factory()
        with (
            patch.object(cli, "_run_step", side_effect=KeyboardInterrupt) as step,
            patch.object(cli, "run_full_pipeline") as full,
        ):
            self._menu(["5", "99"])  # then: EOF ends it
        step.assert_called_once()
        full.assert_called_once()
        assert "Exit" in capsys.readouterr().out


class TestFullPipelineAndSummary:
    def test_critical_tools_missing_stops(self, config_factory) -> None:
        from emupipeline.core.execution_mode import ExecutionMode

        config_factory()
        with patch("emupipeline.core.env_checker.EnvironmentChecker") as checker_cls:
            checker_cls.return_value.report.return_value = ""
            checker_cls.return_value.has_critical_failures.return_value = True
            with pytest.raises(SystemExit, match="tools install --missing"):
                cli.run_full_pipeline(ExecutionMode.DRY_RUN)

    def test_runs_and_asks_after_error(self, config_factory, capsys) -> None:
        from emupipeline.core.execution_mode import AuditReport, ExecutionMode

        config_factory()
        asked: list[bool] = []
        audit = AuditReport()

        def fake_pipeline(steps, mode, **kw):
            step = type("S", (), {"label": "Step X"})()
            with patch("builtins.input", return_value="y"):
                asked.append(kw["decide_continue"](step))
            pipe = MagicMock()
            pipe.run.return_value = _result(status="done")
            return pipe

        with (
            patch("emupipeline.core.env_checker.EnvironmentChecker") as checker_cls,
            patch("emupipeline.core.pipeline.Pipeline", side_effect=fake_pipeline),
        ):
            checker_cls.return_value.report.return_value = "ok"
            checker_cls.return_value.has_critical_failures.return_value = False
            cli.run_full_pipeline(ExecutionMode.AUDIT, audit)
        assert asked == [True]
        assert "completed" in capsys.readouterr().out

    def test_summary_shows_errors_reports_and_trash(self, capsys) -> None:
        step = MagicMock(state="error", label="Optimize", error="failed badly")
        step.to_dict.return_value = {"duration_s": 1.5}
        idle = MagicMock(state="skipped", label="Other", error=None)
        idle.to_dict.return_value = {"duration_s": None}
        cli._print_result(
            _result(
                status="failed",
                steps=[step, idle],
                reports=["r.csv"],
                trash={"files": 2, "bytes": 2048, "permanent": 0},
            )
        )
        out = capsys.readouterr().out
        assert "✗" in out and "failed badly" in out
        assert "stopped with an error" in out
        assert "r.csv" in out
        assert "folder of kept files" in out.lower() and "trash" not in out.lower().replace(
            "emupipeline trash", ""
        )

    def test_summary_with_a_non_utf8_name_in_the_error(self, strict_stdio) -> None:
        """Before: the run ended and the summary raised UnicodeEncodeError in the terminal."""
        step = MagicMock(state="error", label="Optimize", error="x \udce9.mkv")
        step.to_dict.return_value = {"duration_s": 1.5}
        with strict_stdio() as read:
            cli._print_result(_result(status="failed", steps=[step], reports=["r\udce9.csv"]))
        out, _err = read()
        assert "x \\xe9.mkv" in out and "r\\xe9.csv" in out


def _result(
    status: str = "done",
    steps: list | None = None,
    reports: list | None = None,
    trash: dict | None = None,
) -> MagicMock:
    return MagicMock(
        status=status, steps=steps or [], reports=reports or [], trash=trash or {}, run_id="r1"
    )


class TestArgumentValidation:
    """Incorrect argument: a clear argparse message and code 2, never a traceback or silence."""

    def _error(self, capsys, *argv: str) -> str:
        with pytest.raises(SystemExit) as exc:
            _main(*argv)
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "Traceback" not in err
        return err

    def test_skip_of_a_name_that_is_not_a_step(self, config_factory, capsys) -> None:
        config_factory()
        err = self._error(capsys, "--pipeline", "--skip", "abc")
        assert "--skip" in err and "abc" in err

    def test_skip_of_a_step_that_does_not_exist(self, config_factory, capsys) -> None:
        config_factory()
        err = self._error(capsys, "--pipeline", "--skip", "dat_split,nothing")
        assert "nothing" in err and "--list-steps" in err

    def test_skip_of_a_step_outside_the_pipeline(self, config_factory, capsys) -> None:
        from emupipeline.core.registry import autodiscover, get_all_steps

        config_factory()
        autodiscover()
        manual = next(c for c in get_all_steps().values() if c.meta.pipeline_order >= 999)
        err = self._error(capsys, "--pipeline", "--skip", manual.meta.id)
        assert "is not in the pipeline" in err

    def test_skip_without_pipeline(self, config_factory, capsys) -> None:
        config_factory()
        with patch.object(cli, "interactive_menu") as menu:
            err = self._error(capsys, "--skip", "dat_split")
        menu.assert_not_called()
        assert "--pipeline" in err

    def test_step_and_pipeline_together(self, config_factory, capsys) -> None:
        config_factory()
        with patch.object(cli, "_run_pipeline") as run:
            err = self._error(capsys, "--step", "dat_split", "--pipeline")
        run.assert_not_called()
        assert "--step" in err and "--pipeline" in err

    def test_step_that_does_not_exist(self, config_factory, capsys) -> None:
        config_factory()
        err = self._error(capsys, "--step", "99")
        assert "99" in err and "--list-steps" in err

    @pytest.mark.parametrize("args", [("--step", "7"), ("--pipeline", "--skip", "7")])
    def test_an_old_number_is_refused_with_the_name(self, config_factory, capsys, args) -> None:
        """An old script with `--step 7` must not run a different step, or fail without an
        explanation."""
        config_factory()
        with patch.object(cli, "_run_step") as run:
            err = self._error(capsys, *args)
        run.assert_not_called()
        assert "upscale_images" in err

    def test_the_menu_counts_without_gaps(self, config_factory, monkeypatch) -> None:
        """The numbers of the menu are only the line on the screen: 1 to 14, in the recommended
        sequence."""
        import re

        from emupipeline.core.execution_mode import ExecutionMode

        config_factory()
        menu = cli._build_menu()
        shown = [int(n) for n in re.findall(r"(?m)^║ +(\d+)\. ", menu)]
        assert shown == [*range(1, 15), 99, 0]
        answers = iter(["14", "15", "0"])
        monkeypatch.setattr("builtins.input", lambda _="": next(answers))
        with patch.object(cli, "_run_step") as run:
            cli.interactive_menu(ExecutionMode.DRY_RUN)
        (call,) = run.call_args_list  # 15 does not exist: only a message
        label = call.args[0].meta.label
        assert re.search(rf"(?m)^║ +14\. {re.escape(label)}", menu)

    def test_list_steps_shows_the_names_to_type(self, config_factory, capsys) -> None:
        import re

        from emupipeline.core.registry import get_all_steps

        config_factory()
        with pytest.raises(SystemExit):
            _main("--list-steps")
        out = capsys.readouterr().out
        rows = re.findall(r"(?m)^([a-z]\w+) .*(yes|manual) ", out)
        assert {name for name, _ in rows} == set(get_all_steps())
        assert dict(rows)["upscale_images"] == "manual" and dict(rows)["dat_split"] == "yes"

    @pytest.mark.parametrize(
        ("text", "expected"),
        [("dat_split,", {"dat_split"}), ("dat_split,,rom_manager", {"dat_split", "rom_manager"})],
    )
    def test_skip_with_empty_parts_ignores_them(self, config_factory, text, expected) -> None:
        """`--skip dat_split,` (one more comma): before, it ended with 2."""
        config_factory()
        fake = type("R", (), {"status": "done"})()
        with (
            patch.object(cli, "_run_pipeline", return_value=fake) as run,
            patch.object(cli, "_print_result"),
            pytest.raises(SystemExit) as exc,
        ):
            _main("--dry-run", "--pipeline", "--skip", text)
        assert exc.value.code == 0
        assert run.call_args.kwargs["skip_steps"] == expected

    @pytest.mark.parametrize("text", [",", " , ", "dat_split,a,", ""])
    def test_skip_without_any_name_is_still_an_error(self, config_factory, capsys, text) -> None:
        config_factory()
        err = self._error(capsys, "--pipeline", "--skip", text)
        assert "--skip" in err

    def test_dry_run_and_audit_together(self, config_factory, capsys) -> None:
        """Before: it ran only the audit, without a message."""
        config_factory()
        with patch.object(cli, "_run_pipeline") as run:
            err = self._error(capsys, "--dry-run", "--audit", "--pipeline")
        run.assert_not_called()
        assert "--dry-run" in err and "--audit" in err

    @pytest.mark.parametrize("value", ["0", "-1", "two"])
    def test_threads_must_be_at_least_one(self, config_factory, capsys, value) -> None:
        config_factory()
        with patch.object(cli, "_run_pipeline") as run:
            err = self._error(capsys, "--dry-run", "--pipeline", "--threads", value)
        run.assert_not_called()
        assert "--threads" in err

    def test_threads_one_is_accepted(self, config_factory) -> None:
        config_factory()
        fake = type("R", (), {"status": "done"})()
        with (
            patch.object(cli, "_run_pipeline", return_value=fake),
            patch.object(cli, "_print_result"),
            pytest.raises(SystemExit) as exc,
        ):
            _main("--dry-run", "--pipeline", "--threads", "1")
        assert exc.value.code == 0

    def test_valid_skip_reaches_the_pipeline(self, config_factory) -> None:
        config_factory()
        fake = type("R", (), {"status": "done"})()
        with (
            patch.object(cli, "_run_pipeline", return_value=fake) as run,
            patch.object(cli, "_print_result"),
            pytest.raises(SystemExit) as exc,
        ):
            _main("--dry-run", "--pipeline", "--skip", "dat_split")
        assert exc.value.code == 0
        assert run.call_args.kwargs["skip_steps"] == {"dat_split"}
