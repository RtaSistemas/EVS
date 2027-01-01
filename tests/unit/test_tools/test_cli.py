"""Tests for emupipeline.tools.cli (command `emupipeline tools`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from emupipeline.tools import cli as tools_cli
from emupipeline.tools.installer import InstallError, InstallResult, Plan
from emupipeline.tools.manifest import get_tool
from emupipeline.tools.prefix import Prefix
from emupipeline.tools.sources import Release, SourceError


@pytest.fixture
def prefix(tmp_path: Path) -> Prefix:
    p = Prefix("custom", tmp_path / "tools", tmp_path / "bin")
    with patch.object(tools_cli, "resolve_prefix", return_value=p):
        yield p


def _plan(tool_id: str, prefix: Prefix, installed: str | None = None) -> Plan:
    rel = Release(
        tool_id,
        "2.0",
        f"https://e/{tool_id}.tgz",
        f"{tool_id}.tgz",
        "npm",
        checksum=("sha512", "ab"),
    )
    return Plan(
        get_tool(tool_id),
        rel,
        prefix.root / tool_id / "2.0",
        links=[(prefix.bin_dir / tool_id, tool_id)],
        installed_version=installed,
    )


def run(*argv: str) -> int:
    return tools_cli.main(list(argv))


class TestCheckAndDoctor:
    def test_check_table(self, capsys: Any) -> None:
        with (
            patch("shutil.which", return_value=None),
            patch("emupipeline.tools.locate._config_value", return_value=None),
        ):
            assert run("check") == 0
        out = capsys.readouterr().out
        assert "ffmpeg" in out and "missing" in out and "install --missing" in out

    def test_check_json(self, capsys: Any) -> None:
        assert run("check", "--json") == 0
        rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert {r["id"] for r in rows} >= {"ffmpeg", "chdman", "wine"}
        assert all("installable" in r and "used_by" in r for r in rows)

    def test_doctor(self, capsys: Any) -> None:
        assert run("doctor") == 0
        assert "Destination system" in capsys.readouterr().out
        assert run("doctor", "--json") == 0
        items = [json.loads(line)["item"] for line in capsys.readouterr().out.splitlines()]
        assert "Vulkan (upscale)" in items

    def test_short_path(self) -> None:
        home = str(Path.home())
        assert tools_cli.short_path(f"{home}/x") == "~/x"
        assert len(tools_cli.short_path("/" + "a" * 200, 30)) == 30
        assert tools_cli.short_path(None) == "—"


class TestInstall:
    def test_requires_targets(self, capsys: Any) -> None:
        assert run("install") == 2

    def test_unknown_tool(self, capsys: Any) -> None:
        assert run("install", "nope", "--yes") == 2
        assert "Use:" in capsys.readouterr().err

    def test_dry_run_shows_plan(self, prefix: Prefix, capsys: Any) -> None:
        with patch.object(tools_cli.Installer, "plan", side_effect=lambda t: _plan(t, prefix)):
            assert run("install", "chdman", "--dry-run") == 0
        out = capsys.readouterr().out
        assert "chdman 2.0" in out and "source" in out and "checksum: yes" in out

    def test_install_yes_and_json(self, prefix: Prefix, capsys: Any) -> None:
        result = InstallResult("chdman", "2.0", prefix.root, [], [], "2.0")
        with (
            patch.object(tools_cli.Installer, "plan", side_effect=lambda t: _plan(t, prefix)),
            patch.object(tools_cli.Installer, "install", return_value=result) as install,
        ):
            assert run("install", "chdman", "--json") == 0
        install.assert_called_once()
        events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert events[0]["type"] == "plan" and events[-1]["type"] == "summary"

    def test_confirmation_declined(self, prefix: Prefix, capsys: Any) -> None:
        with (
            patch.object(tools_cli.Installer, "plan", side_effect=lambda t: _plan(t, prefix)),
            patch("builtins.input", return_value="n"),
            patch.object(tools_cli.Installer, "install") as install,
        ):
            assert run("install", "chdman") == 1
        install.assert_not_called()

    def test_without_a_terminal_it_says_to_use_yes(self, prefix: Prefix, capsys: Any) -> None:
        """In a script nobody can answer: one sentence, and not a traceback of EOFError."""
        with (
            patch.object(tools_cli.Installer, "plan", side_effect=lambda t: _plan(t, prefix)),
            patch("builtins.input", side_effect=EOFError),
            patch.object(tools_cli.Installer, "install") as install,
        ):
            assert run("install", "chdman") == 2
        install.assert_not_called()
        assert "--yes" in capsys.readouterr().err

    def test_up_to_date_does_nothing(self, prefix: Prefix, capsys: Any) -> None:
        with (
            patch.object(
                tools_cli.Installer, "plan", side_effect=lambda t: _plan(t, prefix, installed="2.0")
            ),
            patch.object(tools_cli.Installer, "install") as install,
        ):
            assert run("install", "chdman", "--yes") == 0
        install.assert_not_called()
        assert "newest version" in capsys.readouterr().out

    def test_a_newer_install_is_kept_and_explained(self, prefix: Prefix, capsys: Any) -> None:
        def plan(tool_id: str) -> Plan:
            p = _plan(tool_id, prefix, installed="3.0")
            p.pin_version = "2.0"
            return p

        with (
            patch.object(tools_cli.Installer, "plan", side_effect=plan),
            patch.object(tools_cli.Installer, "install") as install,
        ):
            assert run("update", "chdman", "--yes") == 0
        install.assert_not_called()
        out = capsys.readouterr().out
        assert (
            "chdman 3.0" in out
            and "newer than the tested version (2.0)" in out
            and "--force" in out
        )

    def test_needs_root_explains_sudo(self, prefix: Prefix, capsys: Any) -> None:
        with (
            patch.object(tools_cli.Installer, "plan", side_effect=lambda t: _plan(t, prefix)),
            patch.object(Prefix, "needs_root", new=True),
        ):
            assert run("install", "chdman", "--yes") == 2
        assert "sudo" in capsys.readouterr().err

    def test_errors_are_reported(self, prefix: Prefix, capsys: Any) -> None:
        with patch.object(tools_cli.Installer, "plan", side_effect=SourceError("API down")):
            assert run("install", "chdman", "--yes") == 1
        assert "API down" in capsys.readouterr().err
        with (
            patch.object(tools_cli.Installer, "plan", side_effect=lambda t: _plan(t, prefix)),
            patch.object(tools_cli.Installer, "install", side_effect=InstallError("checksum")),
        ):
            assert run("install", "chdman", "--yes") == 1

    def test_not_installable(self, prefix: Prefix, capsys: Any) -> None:
        assert run("install", "wine", "--yes") == 1
        assert "with the system" in capsys.readouterr().err

    def test_missing_selects_installable_not_found(self, prefix: Prefix) -> None:
        with (
            patch("shutil.which", return_value=None),
            patch("emupipeline.tools.locate._config_value", return_value=None),
            patch.object(
                tools_cli.Installer, "plan", side_effect=lambda t: _plan(t, prefix)
            ) as plan,
        ):
            run("install", "--missing", "--dry-run")
        planned = {c.args[0] for c in plan.call_args_list}
        assert "chdman" in planned and "wine" not in planned and "findmnt" not in planned

    def test_update_without_installs(self, prefix: Prefix, capsys: Any) -> None:
        assert run("update") == 0
        assert "EmuPipeline installed nothing" in capsys.readouterr().out


class TestRemove:
    def test_remove(self, prefix: Prefix, capsys: Any) -> None:
        with patch.object(tools_cli.Installer, "remove", return_value=False):
            assert run("remove", "chdman") == 0
        assert "did not install" in capsys.readouterr().out
        with patch.object(tools_cli.Installer, "remove", side_effect=InstallError("No permission")):
            assert run("remove", "chdman") == 1


class TestDispatch:
    def test_emupipeline_tools(self, monkeypatch: Any) -> None:
        import sys

        from emupipeline import cli

        monkeypatch.setattr(sys, "argv", ["emupipeline", "tools", "check"])
        with patch.object(tools_cli, "main", return_value=0) as main, pytest.raises(SystemExit):
            cli.main()
        main.assert_called_once_with(["check"])


class TestPinnedFlags:
    """--latest / --allow-unverified and the column "Tested" (WO-001 T9)."""

    def test_flags_reach_the_installer(self, monkeypatch) -> None:
        from unittest.mock import patch

        from emupipeline.tools import cli as tools_cli

        seen: dict = {}

        class FakeInstaller:
            def __init__(self, prefix, **kw):
                seen.update(kw)

            def plan(self, tool_id):
                raise tools_cli.SourceError("stop here")

        with patch.object(tools_cli, "Installer", FakeInstaller):
            tools_cli.main(
                ["install", "chdman", "--prefix", "user", "--latest", "--allow-unverified", "--yes"]
            )
        assert seen["latest"] is True
        assert seen["allow_unverified"] is True

    def test_doctor_shows_tested_versions(self, capsys) -> None:
        from emupipeline.tools import cli as tools_cli

        tools_cli.main(["doctor"])
        out = capsys.readouterr().out
        assert "tested:" in out
        assert "no fixed version" in out  # ffmpeg/igir/ImageMagick

    def test_status_dict_reports_untested(self) -> None:
        from dataclasses import replace
        from types import SimpleNamespace

        from emupipeline.tools import cli as tools_cli
        from emupipeline.tools.manifest import Pin, get_tool

        tool = replace(get_tool("chdman"), pinned=Pin("1.0", "https://x/c.tgz", "c.tgz", "0" * 64))
        st = SimpleNamespace(
            tool=tool,
            found=True,
            version="2.0",
            version_ok=True,
            origin="managed",
            path=None,
            managed_version="2.0",
            binaries={},
        )
        d = tools_cli.status_dict(st)
        assert d["pinned_version"] == "1.0"
        assert d["untested"] is True


class TestPanelNeverAllowsUnverified:
    def test_build_command(self) -> None:
        from emupipeline.web.runner import EventLog
        from emupipeline.web.tools_jobs import ToolJobs

        cmd, _ = ToolJobs(EventLog()).build_command("install", ["chdman"], "user", latest=True)
        assert "--latest" in cmd
        assert "--allow-unverified" not in cmd
