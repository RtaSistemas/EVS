"""emupipeline upscale-bench: escolhe modelo e tile com números da máquina (WO-003 T7)."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def bench_env(tmp_project: Path, config_factory: Any, programs: Any, fake_magick: Any) -> Any:
    exe = tmp_project / "bin" / "upscayl-bin"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    models = tmp_project / "models"
    models.mkdir()
    for name in ("realesrgan-x4plus", "realesr-animevideov3-x2"):
        (models / f"{name}.param").write_text("7767517\n", encoding="utf-8")
        (models / f"{name}.bin").write_bytes(b"\0")
    imgs = tmp_project / "source" / "images"
    imgs.mkdir(parents=True, exist_ok=True)
    for name in ("a.png", "b.png", "c.png"):
        (imgs / name).write_bytes((FIXTURES / "valid.png").read_bytes())
    config_factory(
        {
            "tools": {"upscayl": {"path": str(exe)}},
            "paths": {"upscale_input": str(imgs)},
            "upscale": {"models_dir": str(models)},
        }
    )

    def upscayl(cmd: list[str]) -> None:
        # Marca no conteúdo qual modelo ampliou (o `compare` só vê arquivos).
        Path(cmd[cmd.index("-o") + 1]).write_bytes(cmd[cmd.index("-n") + 1].encode())

    def magick(cmd: list[str]) -> Any:
        if cmd[1] == "compare":
            ampliada = Path(cmd[4]).read_bytes()  # a reduzida e ampliada de volta
            return (1, "", "10 (0.25)" if ampliada == b"realesrgan-x4plus" else "10 (0.5)")
        return fake_magick(cmd)

    programs.on("upscayl-bin", upscayl)
    programs.on("magick", magick)
    return programs


def test_every_model_and_tile_is_measured(bench_env: Any, tmp_project: Path, capsys: Any) -> None:
    from emupipeline.upscale_bench import main

    assert main(["--images", "2", "--tiles", "0,128"]) == 0
    calls = bench_env.called("upscayl-bin")
    assert len(calls) == 2 * 2 * 2  # modelos × tiles × imagens
    assert {c[c.index("-n") + 1] for c in calls} == {
        "realesrgan-x4plus",
        "realesr-animevideov3-x2",
    }
    assert {c[c.index("-t") + 1] for c in calls} == {"0", "128"}
    out = capsys.readouterr().out
    assert "realesrgan-x4plus" in out and "RMSE" in out
    (report,) = (tmp_project / "output" / "reports").glob("upscale-bench-*.csv")
    rows = list(csv.DictReader(report.open(encoding="utf-8")))
    assert len(rows) == 4
    best = min(rows, key=lambda r: float(r["rmse"]))
    assert best["model"] == "realesrgan-x4plus"


def test_unknown_model_is_refused(bench_env: Any, capsys: Any) -> None:
    from emupipeline.upscale_bench import main

    assert main(["--models", "nao-existe"]) == 1
    assert bench_env.called("upscayl-bin") == []
    assert "nao-existe" in capsys.readouterr().err


def test_dispatched_by_the_main_cli(bench_env: Any, monkeypatch: Any) -> None:
    import sys

    from emupipeline import cli

    monkeypatch.setattr(sys, "argv", ["emupipeline", "upscale-bench", "--images", "1"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
