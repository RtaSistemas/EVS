"""Ports: o autorun.sh gerado roda de verdade num bash (nomes estranhos não viram comando)."""

from __future__ import annotations

import shutil
import stat
import subprocess
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from pathlib import Path

BASH = shutil.which("bash")


@pytest.mark.skipif(BASH is None, reason="bash não instalado")
def test_autorun_runs_the_game_and_nothing_else(config_factory: Any, tmp_project: Path) -> None:
    """Pasta `Jogo $(touch PWNED) "x"`: o jogo roda a partir da pasta dele, e nada mais."""
    ports = tmp_project / "ports"
    game = ports / 'Jogo $(touch PWNED) "x"'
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
    result = subprocess.run(  # noqa: S603 — bash do sistema com o script gerado pelo teste
        [BASH, str(autorun)], cwd=work, capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stderr
    assert (game / "ran").exists()  # rodou o ./mygame da pasta do jogo
    assert not list(tmp_project.rglob("PWNED"))  # o $(…) do nome não foi executado
