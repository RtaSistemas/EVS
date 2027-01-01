"""
Tests for step_ports (PortsAutomator).

Focus on:
  - Folder of ports not found → early return
  - Dry-run → no file is made, stats["dry_run"] increases
  - Audit mode → AuditReport has records, no file is made
  - Linux port: autorun.sh and .desktop are correct
  - Windows port (Wine): autorun.sh with WINEPREFIX
  - No executable → warning and skipped_no_exec
  - gamemode and mangohud in the Linux autorun.sh
  - I/O error → in the log, stats["error"] increases, continues with the next port
  - name = "PortsAutomator" available as an attribute of the class and of the instance
"""

from __future__ import annotations

import stat
from pathlib import Path
from typing import Any

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode


@pytest.fixture
def ports_dir(tmp_project: Path) -> Path:
    d = tmp_project / "ports"
    d.mkdir(parents=True, exist_ok=True)
    return d


@pytest.fixture
def automator(config_factory, ports_dir):
    config_factory(
        {
            "ports": {
                "source_dir": str(ports_dir),
                "output_dir": "%(base_dir)s/output/ports_launchers",
                "windows_runner": "wine",
                "enable_gamemode": False,
                "enable_mangohud": False,
                "windows_extensions": [".exe"],
                "windows_environment": {},
            }
        }
    )
    from emupipeline.steps.step_ports import PortsAutomator

    return PortsAutomator()


def _make_linux_port(ports_dir: Path, name: str = "MyGame") -> Path:
    port_dir = ports_dir / name
    port_dir.mkdir()
    exe = port_dir / "mygame"
    exe.write_bytes(b"#!/bin/bash\necho hi")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return port_dir


def _make_windows_port(ports_dir: Path, name: str = "WinGame") -> Path:
    port_dir = ports_dir / name
    port_dir.mkdir()
    exe = port_dir / "game.exe"
    exe.write_bytes(b"MZ")
    return port_dir


# ---------------------------------------------------------------------------
# Attribute name
# ---------------------------------------------------------------------------


class TestName:
    def test_instance_attribute_name(self, config_factory):
        config_factory()
        from emupipeline.steps.step_ports import PortsAutomator

        inst = PortsAutomator()
        assert inst.name == "PortsAutomator"

    def test_meta_id(self):
        from emupipeline.steps.step_ports import PortsAutomator

        assert PortsAutomator.meta.id == "ports_launchers"


# ---------------------------------------------------------------------------
# Folder not found
# ---------------------------------------------------------------------------


class TestSourceDirMissing:
    def test_missing_src_dir_returns_early(self, config_factory, tmp_project):
        config_factory(
            {
                "ports": {
                    "source_dir": str(tmp_project / "nonexistent_ports"),
                    "output_dir": str(tmp_project / "output" / "ports_launchers"),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        automator = PortsAutomator()
        automator.run()
        assert automator.get_stats() == {}


# ---------------------------------------------------------------------------
# Dry-run
# ---------------------------------------------------------------------------


class TestDryRun:
    def test_dry_run_creates_no_files(self, config_factory, ports_dir, tmp_project):
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(tmp_project / "output" / "ports_launchers"),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir)
        automator = PortsAutomator(mode=ExecutionMode.DRY_RUN)
        automator.run()

        out_dir = tmp_project / "output" / "ports_launchers"
        # In dry_run, the output folder must not be made
        assert not out_dir.exists()

    def test_dry_run_increments_stat(self, config_factory, ports_dir, tmp_project):
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(tmp_project / "output" / "ports_launchers"),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "GameA")
        _make_linux_port(ports_dir, "GameB")
        automator = PortsAutomator(mode=ExecutionMode.DRY_RUN)
        automator.run()

        stats = automator.get_stats()
        assert stats.get("dry_run", 0) == 2


# ---------------------------------------------------------------------------
# Audit mode
# ---------------------------------------------------------------------------


class TestAuditMode:
    def test_audit_records_launchers(self, config_factory, ports_dir, tmp_project):
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(tmp_project / "output" / "ports_launchers"),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "GameAudit")
        report = AuditReport()
        automator = PortsAutomator(mode=ExecutionMode.AUDIT, audit=report)
        automator.run()

        assert report.total == 1
        entry = report.entries()[0]
        assert entry.action == "create_launcher"
        assert entry.step == "PortsAutomator"

    def test_audit_creates_no_files(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir)
        report = AuditReport()
        automator = PortsAutomator(mode=ExecutionMode.AUDIT, audit=report)
        automator.run()

        # out_dir can be made (it is not a dry-run), but without autorun.sh and .desktop
        for f in out_dir.rglob("*.desktop"):
            pytest.fail(f".desktop file made in audit mode: {f}")
        for f in out_dir.rglob("autorun.sh"):
            pytest.fail(f"autorun.sh made in audit mode: {f}")


# ---------------------------------------------------------------------------
# Port Linux
# ---------------------------------------------------------------------------


class TestLinuxPort:
    def test_creates_autorun_sh(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "CoolGame")
        automator = PortsAutomator()
        automator.run()

        autorun = out_dir / "CoolGame" / "autorun.sh"
        assert autorun.exists(), "autorun.sh was not made"
        content = autorun.read_text()
        assert "#!/bin/bash" in content
        assert "CoolGame" in content or "mygame" in content

    def test_creates_desktop_file(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "CoolGame")
        automator = PortsAutomator()
        automator.run()

        desktop = out_dir / "CoolGame.desktop"
        assert desktop.exists(), ".desktop was not made"
        content = desktop.read_text()
        assert "[Desktop Entry]" in content
        assert "Type=Application" in content

    def test_autorun_is_executable(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "CoolGame")
        automator = PortsAutomator()
        automator.run()

        autorun = out_dir / "CoolGame" / "autorun.sh"
        assert autorun.stat().st_mode & 0o111, "autorun.sh cannot be executed"

    def test_created_stat_incremented(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "Game1")
        _make_linux_port(ports_dir, "Game2")
        automator = PortsAutomator()
        automator.run()

        assert automator.get_stats().get("created") == 2


# ---------------------------------------------------------------------------
# Port Windows (Wine)
# ---------------------------------------------------------------------------


class TestCommandLine:
    @pytest.mark.parametrize(
        ("gamemode", "mangohud", "expected"),
        [
            (False, False, ["./mygame"]),
            (True, False, ["gamemoderun", "./mygame"]),
            (True, True, ["mangohud", "gamemoderun", "./mygame"]),
        ],
    )
    def test_wrappers_are_separate_words(
        self, config_factory, ports_dir, tmp_project, gamemode, mangohud, expected
    ):
        """'"gamemoderun mygame"' in quotation marks was one program only, which does not exist."""
        import shlex

        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "enable_gamemode": gamemode,
                    "enable_mangohud": mangohud,
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "Cool Game")
        PortsAutomator().run()
        lines = ["", *(out_dir / "Cool Game" / "autorun.sh").read_text().splitlines()]
        assert shlex.split(lines[-1]) == expected
        assert shlex.split(lines[2]) == ["cd", str(ports_dir / "Cool Game"), "||", "exit", "1"]

    def test_a_folder_name_with_a_line_break_is_skipped(
        self, config_factory, ports_dir, tmp_project
    ):
        """A line break in the name would become a second Exec= line in the .desktop."""
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory({"ports": {"source_dir": str(ports_dir), "output_dir": str(out_dir)}})
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "Game\nExec=rm -rf ~")
        automator = PortsAutomator()
        automator.run()
        assert not list(out_dir.rglob("*.desktop"))
        assert automator.get_stats()["skipped_bad_name"] == 1


class TestWindowsPort:
    def test_wine_autorun_contains_wineprefix(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_windows_port(ports_dir, "WinGame")
        automator = PortsAutomator()
        automator.run()

        autorun = out_dir / "WinGame" / "autorun.sh"
        assert autorun.exists()
        content = autorun.read_text()
        assert "WINEPREFIX" in content
        assert "game.exe" in content

    def test_wine_autorun_calls_runner(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_windows_port(ports_dir, "WinGame")
        automator = PortsAutomator()
        automator.run()

        autorun = out_dir / "WinGame" / "autorun.sh"
        content = autorun.read_text()
        assert "wine" in content


# ---------------------------------------------------------------------------
# No executable → skipped
# ---------------------------------------------------------------------------


class TestNoExecutable:
    def test_port_without_executable_skipped(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        # Make a folder without an executable
        empty_port = ports_dir / "EmptyGame"
        empty_port.mkdir()
        (empty_port / "readme.txt").write_text("no exe here")

        automator = PortsAutomator()
        automator.run()

        stats = automator.get_stats()
        assert stats.get("created", 0) == 0
        assert stats.get("skipped_no_exec", 0) == 1


# ---------------------------------------------------------------------------
# gamemode / mangohud
# ---------------------------------------------------------------------------


class TestLaunchWrappers:
    def test_gamemode_in_autorun(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": True,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "PerfGame")
        automator = PortsAutomator()
        automator.run()

        content = (out_dir / "PerfGame" / "autorun.sh").read_text()
        assert "gamemoderun" in content

    def test_mangohud_in_autorun(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": True,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "HUDGame")
        automator = PortsAutomator()
        automator.run()

        content = (out_dir / "HUDGame" / "autorun.sh").read_text()
        assert "mangohud" in content

    def test_gamemode_and_mangohud_work_with_wine_too(self, config_factory, ports_dir, tmp_project):
        """On in the config and ignored in the Windows games, without a message."""
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": True,
                    "enable_mangohud": True,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from emupipeline.steps.step_ports import PortsAutomator

        _make_windows_port(ports_dir, "WinPerfGame")
        automator = PortsAutomator()
        automator.run()

        content = (out_dir / "WinPerfGame" / "autorun.sh").read_text()
        assert content.splitlines()[-1] == "mangohud gamemoderun wine game.exe"


# ---------------------------------------------------------------------------
# I/O error
# ---------------------------------------------------------------------------


class TestIOError:
    def test_io_error_sets_error_stat(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from unittest.mock import patch

        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "FailGame")
        automator = PortsAutomator()

        with patch("pathlib.Path.write_bytes", side_effect=OSError("permission denied")):
            automator.run()

        stats = automator.get_stats()
        assert stats.get("error", 0) >= 1

    def test_io_error_continues_to_next_port(self, config_factory, ports_dir, tmp_project):
        out_dir = tmp_project / "output" / "ports_launchers"
        config_factory(
            {
                "ports": {
                    "source_dir": str(ports_dir),
                    "output_dir": str(out_dir),
                    "windows_runner": "wine",
                    "enable_gamemode": False,
                    "enable_mangohud": False,
                    "windows_extensions": [".exe"],
                    "windows_environment": {},
                }
            }
        )
        from unittest.mock import patch

        from emupipeline.steps.step_ports import PortsAutomator

        _make_linux_port(ports_dir, "AAA_FailGame")
        _make_linux_port(ports_dir, "ZZZ_OkGame")

        automator = PortsAutomator()

        write_calls = [0]

        original_write = Path.write_text

        def selective_fail(self, content, **kwargs):
            write_calls[0] += 1
            if "AAA_FailGame" in str(self):
                raise OSError("permission denied")
            original_write(self, content, **kwargs)

        with patch.object(Path, "write_text", selective_fail):
            automator.run()

        # ZZZ_OkGame must be processed after the failure in AAA_FailGame
        assert (out_dir / "ZZZ_OkGame.desktop").exists()


# ---------------------------------------------------------------------------
# _find_executable
# ---------------------------------------------------------------------------


class TestFindExecutable:
    def test_finds_linux_executable_no_suffix(self, tmp_path):
        from emupipeline.steps.step_ports import PortsAutomator

        port_dir = tmp_path / "game"
        port_dir.mkdir()
        exe = port_dir / "game"
        exe.write_bytes(b"#!/bin/bash")
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)

        result = next(iter(PortsAutomator._executables(port_dir, {".exe"})), None)
        assert result == exe

    def test_finds_sh_script(self, tmp_path):
        from emupipeline.steps.step_ports import PortsAutomator

        port_dir = tmp_path / "game"
        port_dir.mkdir()
        script = port_dir / "run.sh"
        script.write_bytes(b"#!/bin/bash")

        result = next(iter(PortsAutomator._executables(port_dir, {".exe"})), None)
        assert result == script

    def test_finds_exe_when_no_linux_exec(self, tmp_path):
        from emupipeline.steps.step_ports import PortsAutomator

        port_dir = tmp_path / "game"
        port_dir.mkdir()
        exe = port_dir / "game.exe"
        exe.write_bytes(b"MZ")

        result = next(iter(PortsAutomator._executables(port_dir, {".exe"})), None)
        assert result == exe

    def test_returns_none_for_empty_dir(self, tmp_path):
        from emupipeline.steps.step_ports import PortsAutomator

        port_dir = tmp_path / "empty"
        port_dir.mkdir()

        result = next(iter(PortsAutomator._executables(port_dir, {".exe"})), None)
        assert result is None


# ---------------------------------------------------------------------------
# .desktop: Exec= as in the Desktop Entry Specification; AppImage
# ---------------------------------------------------------------------------


def _desktop_exec_argv(line: str) -> list[str]:
    """Reads Exec= as the graphical environment does: string escape, %%, and quotation marks of the
    specification."""
    import re

    assert line.startswith("Exec=")
    value = re.sub(
        r"\\(.)",
        lambda m: {"s": " ", "n": "\n", "t": "\t", "r": "\r"}.get(m[1], m[1]),
        line[len("Exec=") :],
    )
    assert "%" not in value.replace("%%", ""), value  # a % alone is a field code
    assert re.search(r"(?<!\\)[$`]", value) is None, value  # the specification asks for \$ and \`
    return _exec_split(value.replace("%%", "%"))


def _exec_split(value: str) -> list[str]:
    """Separates the arguments: a space outside quotation marks; in them, `\\` before " ` $ \\."""
    args: list[str] = []
    word, quoted, i = "", False, 0
    while i < len(value):
        c = value[i]
        if quoted and c == "\\" and value[i + 1 : i + 2] in ('"', "`", "$", "\\"):
            word, i = word + value[i + 1], i + 2
            continue
        if c == '"':
            quoted = not quoted
        elif c == " " and not quoted:
            args.append(word)
            word = ""
        else:
            word += c
        i += 1
    assert not quoted, value
    return [*args, word]


@pytest.fixture
def out_automator(config_factory, ports_dir, tmp_project):
    """PortsAutomator with the output in tmp_project/output/ports_launchers."""
    out = tmp_project / "output" / "ports_launchers"
    config_factory({"ports": {"source_dir": str(ports_dir), "output_dir": str(out)}})
    from emupipeline.steps.step_ports import PortsAutomator

    return PortsAutomator(), out


class TestDesktopExec:
    @pytest.mark.parametrize(
        "name",
        ["100%_Orange_Juice", "Game $HOME", 'Diga "oi"', "Backtick `id`", "Slash \\ n", "Simples"],
    )
    def test_exec_opens_the_autorun_of_the_port(self, out_automator, ports_dir, name):
        """ES-DE gives the Exec to the shell as it is: with `id` in the path, it ran `id`."""
        import re

        _make_linux_port(ports_dir, name)
        automator, out = out_automator
        automator.run()
        safe = re.sub(r'["$`\\\\]', "_", name)
        lines = (out / f"{safe}.desktop").read_text(encoding="utf-8").splitlines()
        (exec_line,) = [ln for ln in lines if ln.startswith("Exec=")]
        assert _desktop_exec_argv(exec_line) == ["bash", str(out / safe / "autorun.sh")]
        assert lines[1] == "Name=" + name.replace("_", " ").replace("\\", "\\\\")

    def test_percent_is_doubled(self, out_automator, ports_dir):
        _make_linux_port(ports_dir, "100%_Orange_Juice")
        automator, out = out_automator
        automator.run()
        text = (out / "100%_Orange_Juice.desktop").read_text()
        assert "100%%_Orange_Juice/autorun.sh" in text

    def test_reserved_characters_are_escaped_inside_quotes(self):
        from emupipeline.steps.step_ports import _desktop_arg

        assert _desktop_arg("simples") == "simples"
        assert _desktop_arg("a b") == '"a b"'
        assert _desktop_arg('x"$`\\') == '"x\\\\"\\\\$\\\\`\\\\\\\\"'
        assert _desktop_arg("50%") == "50%%"
        assert _desktop_arg("a'b") == '"a\'b"'

    def test_backslash_in_name_is_escaped(self, out_automator, ports_dir):
        _make_linux_port(ports_dir, "Slash\\Name")
        automator, out = out_automator
        automator.run()
        text = (out / "Slash_Name.desktop").read_text()
        assert "Name=Slash\\\\Name\n" in text


class TestAppImage:
    @pytest.mark.parametrize("filename", ["Game.AppImage", "game.appimage"])
    def test_appimage_is_found(self, tmp_path, filename):
        """Before: suffix.lower() was never equal to '.AppImage'."""
        from emupipeline.steps.step_ports import PortsAutomator

        port_dir = tmp_path / "Game"
        port_dir.mkdir()
        (port_dir / filename).write_bytes(b"\x7fELF")
        assert PortsAutomator._executables(port_dir, {".exe"}) == [port_dir / filename]


class TestSeveralExecutables:
    def test_the_choice_is_told_and_does_not_change(self, tmp_path: Path) -> None:
        """It took the first one that the disk gave, and did not tell that there were others."""
        from emupipeline.steps.step_ports import PortsAutomator

        for name in ("setup.exe", "game.exe", "open.sh"):
            (tmp_path / name).write_bytes(b"x")
        found = PortsAutomator._executables(tmp_path, {".exe"})
        assert [p.name for p in found] == ["open.sh", "game.exe", "setup.exe"]

    def test_the_log_names_the_others(
        self, config_factory: Any, tmp_project: Path, caplog: Any
    ) -> None:
        from emupipeline.core.execution_mode import ExecutionMode
        from emupipeline.core.logger import add_global_handler, remove_global_handler
        from emupipeline.steps.step_ports import PortsAutomator

        source = tmp_project / "ports_src"
        for name in ("setup.exe", "game.exe"):
            (source / "My_Game").mkdir(parents=True, exist_ok=True)
            (source / "My_Game" / name).write_bytes(b"x")
        config_factory({"ports": {"source_dir": str(source), "output_dir": str(tmp_project / "o")}})
        add_global_handler(caplog.handler)
        try:
            PortsAutomator(mode=ExecutionMode.DRY_RUN).run()
        finally:
            remove_global_handler(caplog.handler)
        assert (
            "My_Game: game.exe is in use. These can also start the game: setup.exe" in caplog.text
        )


class TestEditedLaunchers:
    def test_an_edited_launcher_goes_to_the_originals(self, out_automator, ports_dir):
        """Before: the edit of the user was overwritten, without a warning and without a copy."""
        from unittest.mock import patch

        from emupipeline.steps.step_ports import PortsAutomator

        step, out = out_automator
        _make_linux_port(ports_dir, "Game")
        step.run()
        autorun, desktop = out / "Game" / "autorun.sh", out / "Game.desktop"
        generated = autorun.read_bytes()
        autorun.write_bytes(generated + b"# mine\n")
        desktop.write_text("[Desktop Entry]\nName=Mine\n", encoding="utf-8")
        again = PortsAutomator()
        with patch.object(again.logger, "warning") as warning:
            again.run()
        assert autorun.read_bytes() == generated and autorun.stat().st_mode & 0o111
        (kept,) = autorun.parent.glob(".emupipeline-original/*/files/autorun.sh")
        assert kept.read_bytes().endswith(b"# mine\n")
        (kept,) = out.glob(".emupipeline-original/*/files/Game.desktop")
        assert "Name=Mine" in kept.read_text(encoding="utf-8")
        said = " ".join(str(c.args[0]) for c in warning.call_args_list)
        assert "autorun.sh" in said and "Game.desktop" in said and "kept files" in said

    def test_an_unchanged_launcher_is_not_rewritten(self, out_automator, ports_dir):
        from emupipeline.steps.step_ports import PortsAutomator

        step, out = out_automator
        _make_linux_port(ports_dir, "Game")
        step.run()
        files = (out / "Game" / "autorun.sh", out / "Game.desktop")
        inodes = [f.stat().st_ino for f in files]
        again = PortsAutomator()
        again.run()
        assert [f.stat().st_ino for f in files] == inodes
        assert not list(out.rglob(".emupipeline-original"))
        assert again.get_stats() == {"up_to_date": 1}


class TestEsDe:
    def test_the_autorun_folder_is_not_listed_as_a_game(self, automator, ports_dir):
        """ES-DE shows .desktop and .sh of the ports folder: the autorun.sh was shown as one more
        game."""
        _make_linux_port(ports_dir)
        automator.run()
        out = Path(str(automator.config.get("ports", "output_dir")))
        assert (out / "MyGame.desktop").is_file()
        assert (out / "MyGame" / "noload.txt").is_file()
        assert not (out / "noload.txt").exists()  # the folder of the launchers is read


ELF = b"\x7fELF"


class TestTheGameIsFound:
    """What starts the game, from the contents and not only from the name."""

    def _found(self, folder: Path, **files: Any) -> list[str]:
        from emupipeline.steps.step_ports import PortsAutomator

        for name, (data, mode) in files.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(mode)
        found = PortsAutomator._executables(folder, {".exe"})
        return [str(p.relative_to(folder)) for p in found]

    def test_a_text_with_the_execute_bit_is_not_a_game(self, tmp_path):
        """On an NTFS disk each file is executable: LICENSE was selected."""
        files = {"LICENSE": (b"MIT", 0o777), "game": (ELF, 0o777)}
        assert self._found(tmp_path, **files) == ["game"]

    @pytest.mark.parametrize("name", ["game", "openarena-0.8.8", "game.x86"])
    def test_a_linux_program_without_the_execute_bit(self, tmp_path, name):
        """Downloaded in a zip, the program loses its permission: "No executable"."""
        assert self._found(tmp_path, **{name: (ELF, 0o644)}) == [name]

    def test_libraries_are_not_games(self, tmp_path):
        files = {"libfoo.so": (ELF, 0o755), "libbar.so.1": (ELF, 0o755)}
        assert self._found(tmp_path, **files) == []

    def test_broken_links_and_unreadable_files(self, tmp_path):
        from unittest.mock import patch

        (tmp_path / "game").symlink_to(tmp_path / "lost")
        (tmp_path / "locked").write_bytes(ELF)
        with patch("pathlib.Path.open", side_effect=PermissionError):
            assert self._found(tmp_path) == []

    def test_helpers_come_last(self, tmp_path):
        """The crash reporter of Unity came before the game, by the alphabetical order."""
        files = {
            "UnityCrashHandler64.exe": (b"MZ", 0o644),
            "Zelda.exe": (b"MZ", 0o644),
            "unins000.exe": (b"MZ", 0o644),
        }
        assert self._found(tmp_path, **files)[0] == "Zelda.exe"
        linux = {"UnityCrashHandler64": (ELF, 0o755), "Game.x86_64": (ELF, 0o755)}
        assert self._found(tmp_path / "linux", **linux)[0] == "Game.x86_64"

    def test_the_name_of_the_folder_wins(self, tmp_path):
        files = {"Editor.exe": (b"MZ", 0o644), "mygame.exe": (b"MZ", 0o644)}
        assert self._found(tmp_path / "My_Game", **files)[0] == "mygame.exe"

    def test_a_game_inside_an_inner_folder(self, tmp_path):
        """An extracted zip usually gives Game/Game-1.0/…: it told "No executable"."""
        files = {"Game-1.0/bin/game": (ELF, 0o755), "Game-1.0/bin/x/other": (ELF, 0o755)}
        assert self._found(tmp_path, **files) == ["Game-1.0/bin/game"]


def _run_ports(config_factory: Any, source: Path, out: Path, mode: Any = None, **ports: Any) -> Any:
    """Runs the step; returns the step and the lines of warnings and errors."""
    from unittest.mock import patch

    from emupipeline.steps.step_ports import PortsAutomator

    config_factory({"ports": {"source_dir": str(source), "output_dir": str(out), **ports}})
    step = PortsAutomator(mode=mode or ExecutionMode.NORMAL, audit=AuditReport())
    with (
        patch.object(step.logger, "warning") as warning,
        patch.object(step.logger, "error") as error,
    ):
        step.run()
    said = [str(c.args[0]) for c in (*warning.call_args_list, *error.call_args_list)]
    return step, said


class TestNothingIsSilent:
    def test_a_folder_name_that_is_not_utf8(self, config_factory, ports_dir, tmp_path):
        """Before: UnicodeEncodeError, and the next ports got no launcher."""
        import os

        _make_linux_port(ports_dir, os.fsdecode(b"a\xe7ao"))
        _make_linux_port(ports_dir, "zelda")
        step, said = _run_ports(config_factory, ports_dir, tmp_path / "o")
        assert step.get_stats() == {"created": 1, "skipped_bad_name": 1}
        assert (tmp_path / "o/zelda.desktop").is_file()
        assert any("UTF-8" in line for line in said)

    @pytest.mark.parametrize("out", [".", "launchers"])
    def test_the_output_is_never_a_port(self, config_factory, ports_dir, out):
        """In the same folder, the autorun.sh went into the game and, later, opened itself."""
        _make_linux_port(ports_dir, "Game")
        before = sorted(p.name for p in (ports_dir / "Game").iterdir())
        for _ in range(2):
            step, said = _run_ports(config_factory, ports_dir, ports_dir / out)
        assert sorted(p.name for p in (ports_dir / "Game").iterdir()) == before
        if out == ".":
            assert step.get_stats() == {"error": 1}
            assert "ports.output_dir" in said[0]
        else:
            assert step.get_stats() == {"up_to_date": 1} and said == []

    def test_hidden_folders_are_not_ports(self, config_factory, ports_dir, tmp_path):
        _make_linux_port(ports_dir, ".emupipeline-original")
        step, _ = _run_ports(config_factory, ports_dir, tmp_path / "o")
        assert step.get_stats() == {}

    def test_loose_files_are_told(self, config_factory, ports_dir, tmp_path):
        (ports_dir / "Loose.AppImage").write_bytes(ELF)
        _, said = _run_ports(config_factory, ports_dir, tmp_path / "o")
        assert any("Loose.AppImage" in line and "in its folder" in line for line in said)

    def test_a_missing_program_is_told(self, config_factory, ports_dir, tmp_path):
        """The launcher was "made" and opened nothing: command not found."""
        _make_windows_port(ports_dir)
        _make_linux_port(ports_dir)
        ports = {"windows_runner": "wine-that-does-not-exist", "enable_gamemode": True}
        from unittest.mock import patch

        with patch("emupipeline.steps.step_ports.binary_path", return_value=None):
            _, said = _run_ports(config_factory, ports_dir, tmp_path / "o", **ports)
        assert sum("Cannot find wine-that-does-not-exist" in line for line in said) == 1
        assert sum("Cannot find gamemoderun" in line for line in said) == 1

    def test_programs_that_are_there_are_not_mentioned(self, config_factory, ports_dir, tmp_path):
        from unittest.mock import patch

        _make_windows_port(ports_dir)
        with patch("emupipeline.steps.step_ports.binary_path", return_value="/usr/bin/wine"):
            _, said = _run_ports(config_factory, ports_dir, tmp_path / "o")
        assert said == []

    def test_a_variable_name_that_cannot_be_used(self, config_factory, ports_dir, tmp_path):
        _make_windows_port(ports_dir)
        env = {"ESYNC": "1", "A-B": "2"}
        _, said = _run_ports(config_factory, ports_dir, tmp_path / "o", windows_environment=env)
        text = (tmp_path / "o/WinGame/autorun.sh").read_text()
        assert "export ESYNC=1" in text and "A-B" not in text
        assert any("A-B" in line for line in said)

    def test_extensions_as_people_write_them(self, config_factory, ports_dir, tmp_path):
        _make_windows_port(ports_dir)
        step, _ = _run_ports(config_factory, ports_dir, tmp_path / "o", windows_extensions=["EXE"])
        assert step.get_stats() == {"created": 1}

    def test_a_launcher_without_its_game_is_told(self, config_factory, ports_dir, tmp_path):
        import shutil

        out = tmp_path / "o"
        _make_linux_port(ports_dir, "Old")
        _make_linux_port(ports_dir, "New")
        _run_ports(config_factory, ports_dir, out)
        (out / "my folder").mkdir()  # it is not ours: it is not named
        shutil.rmtree(ports_dir / "Old")
        _, said = _run_ports(config_factory, ports_dir, out)
        assert [line for line in said if "Old" in line and "without a game" in line]
        assert not any("my folder" in line for line in said)
        assert (out / "Old.desktop").is_file()

    def test_two_names_that_become_the_same_file(self, config_factory, ports_dir, tmp_path):
        out = tmp_path / "o"
        for name in ("A$", "A_"):
            _make_linux_port(ports_dir, name)
        _run_ports(config_factory, ports_dir, out)
        folders = {p.name: (p / "autorun.sh").read_text() for p in out.iterdir() if p.is_dir()}
        assert len(folders) == 2
        assert str(ports_dir / "A_") in folders["A_"]

    def test_the_wine_folder_is_hidden_from_es_de(self, config_factory, ports_dir, tmp_path):
        """ES-DE shows hidden folders: each .exe of the Windows of Wine became a "game"."""
        _make_windows_port(ports_dir)
        _run_ports(config_factory, ports_dir, tmp_path / "o")
        assert (tmp_path / "o/.wine_ports/noload.txt").is_file()


class TestTheSimulationIsTheRun:
    @pytest.mark.parametrize("mode", [ExecutionMode.DRY_RUN, ExecutionMode.AUDIT])
    def test_what_is_ready_is_not_announced(self, config_factory, ports_dir, tmp_path, mode):
        out = tmp_path / "o"
        _make_linux_port(ports_dir, "Ready")
        _run_ports(config_factory, ports_dir, out)
        _make_linux_port(ports_dir, "New")
        step, _ = _run_ports(config_factory, ports_dir, out, mode)
        announced = "dry_run" if mode is ExecutionMode.DRY_RUN else "audit_recorded"
        assert step.get_stats() == {"up_to_date": 1, announced: 1}
        assert not (out / "New.desktop").exists()
