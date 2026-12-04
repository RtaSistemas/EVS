"""
A suíte de testes não lê nem grava as pastas do config.yaml real (WO-001 T6).

Roda a suíte inteira num subprocesso, a partir de uma pasta que tem um
config.yaml "real" cujas pastas apontam para uma sentinela. No fim, a sentinela
tem que estar vazia.

A raiz do repositório também recebe esse config.yaml, mas só quando não existe
nenhum lá (como no CI). Nunca substituímos o config.yaml de quem desenvolve.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INNER = "EMUPIPELINE_ISOLATION_GUARD_INNER"

_REAL_CONFIG = """\
global:
  base_dir: "{base}"
paths:
  dat_file: "dats/test.dat"
  input_roms: "roms"
  input_imgs: "images"
  output_roms: "out/roms"
  output_imgs: "out/images"
  output_xml: "out/gamelist.xml"
  output_dats: "out/dats"
  output_reports: "out/reports"
  output_logs: "out/logs"
"""


@pytest.mark.slow
def test_suite_never_touches_the_real_config_paths(tmp_path: Path) -> None:
    if os.environ.get(INNER):
        pytest.skip("execução interna do próprio guarda")

    sentinel = tmp_path / "sentinela"
    sentinel.mkdir()
    fake_cwd = tmp_path / "cwd"
    fake_cwd.mkdir()
    config_text = _REAL_CONFIG.format(base=sentinel)
    (fake_cwd / "config.yaml").write_text(config_text, encoding="utf-8")

    repo_config = ROOT / "config.yaml"
    wrote_repo_config = not repo_config.exists()
    if wrote_repo_config:
        repo_config.write_text(config_text, encoding="utf-8")

    env = {k: v for k, v in os.environ.items() if not k.startswith("EMUPIPELINE_")}
    env[INNER] = "1"
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                # O mesmo conjunto do job de testes do CI. A integração (ferramentas
                # reais: ImageMagick, upscayl, ffmpeg…) roda no job dela.
                str(ROOT / "tests" / "unit"),
                str(ROOT / "tests" / "e2e"),
                str(ROOT / "tests" / "conventions"),
                "-q",
                "-p",
                "no:cacheprovider",
                "-o",
                "addopts=",
            ],
            cwd=fake_cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=900,
        )
    finally:
        if wrote_repo_config:
            repo_config.unlink(missing_ok=True)

    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
    touched = sorted(str(p.relative_to(sentinel)) for p in sentinel.rglob("*"))
    assert touched == [], f"a suíte gravou nas pastas do config real: {touched}"
