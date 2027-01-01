"""Ports: the generated autorun.sh really runs in bash (strange names do not become a command)."""

from __future__ import annotations

import shutil
import stat
import subprocess
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from pathlib import Path

BASH = shutil.which("bash")


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_autorun_runs_the_game_and_nothing_else(config_factory: Any, tmp_project: Path) -> None:
    """Folder `Game $(touch PWNED) "x"`: the game runs from its folder, and nothing else runs."""
    ports = tmp_project / "ports"
    game = ports / 'Game $(touch PWNED) "x"'
    game.mkdir(parents=True)
    exe = game / "mygame"
    exe.write_text('#!/bin/bash\ntouch "$PWD/ran"\n', encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    out = tmp_project / "output" / "ports_launchers"
    config_factory({"ports": {"source_dir": str(ports), "output_dir": str(out)}})
    from emupipeline.steps.step_ports import PortsAutomator

    PortsAutomator().run()
    autorun = next(out.rglob("autorun.sh"))
    work = tmp_project / "cwd"
    work.mkdir()
    result = subprocess.run(  # noqa: S603 — bash of the system with the script that the test makes
        [BASH, str(autorun)], cwd=work, capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stderr
    assert (game / "ran").exists()  # it ran the ./mygame of the folder of the game
    assert not list(tmp_project.rglob("PWNED"))  # the $(…) of the name did not run


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_the_exec_line_works_as_es_de_reads_it(config_factory: Any, tmp_project: Path) -> None:
    """ES-DE gives the Exec= to the shell and keeps the escape: the `command` of the name ran."""
    ports = tmp_project / "ports"
    names = ["Game `touch PWNED`", "Price $HOME", 'Diga "oi"', "slash\\n", ("100%_Éclair & Co (2)")]
    for name in names:
        (ports / name).mkdir(parents=True)
        # Without permission to run, as it comes out of a zip.
        (ports / name / "game.sh").write_text("#!/bin/bash\ntouch ran\n", encoding="utf-8")
    out = tmp_project / "output" / "ports_launchers"
    config_factory({"ports": {"source_dir": str(ports), "output_dir": str(out)}})
    from emupipeline.steps.step_ports import PortsAutomator

    PortsAutomator().run()
    launchers = sorted(out.glob("*.desktop"))
    assert len(launchers) == len(names)
    for launcher in launchers:
        lines = launcher.read_text(encoding="utf-8").splitlines()
        (command,) = [ln.removeprefix("Exec=") for ln in lines if ln.startswith("Exec=")]
        result = subprocess.run(  # noqa: S603 — bash of the system with the launcher that the test makes
            [BASH, "-c", command.replace("%%", "%")],
            cwd=tmp_project, capture_output=True, text=True, timeout=30, check=False,
        )  # fmt: skip
        assert result.returncode == 0, result.stderr
    assert all((ports / name / "ran").exists() for name in names)
    assert not list(tmp_project.rglob("PWNED"))
