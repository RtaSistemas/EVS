"""emupipeline upscale-bench: selects the model and tile with numbers of the computer (WO-003 T7)."""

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
            "paths": {"images": str(imgs)},
            "upscale": {"models_dir": str(models)},
        }
    )

    def upscayl(cmd: list[str]) -> None:
        # Marks in the contents which model enlarged it (`compare` only sees files).
        Path(cmd[cmd.index("-o") + 1]).write_bytes(cmd[cmd.index("-n") + 1].encode())

    def magick(cmd: list[str]) -> Any:
        if cmd[1] == "compare":
            enlarged = Path(cmd[4]).read_bytes()  # the reduced one, enlarged again
            return (1, "", "10 (0.25)" if enlarged == b"realesrgan-x4plus" else "10 (0.5)")
        return fake_magick(cmd)

    programs.on("upscayl-bin", upscayl)
    programs.on("magick", magick)
    return programs


def test_every_model_and_tile_is_measured(bench_env: Any, tmp_project: Path, capsys: Any) -> None:
    from emupipeline.upscale_bench import main

    assert main(["--images", "2", "--tiles", "0,128"]) == 0
    calls = bench_env.called("upscayl-bin")
    assert len(calls) == 2 * 2 * 2  # models × tiles × pictures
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

    assert main(["--models", "does-not-exist"]) == 1
    assert bench_env.called("upscayl-bin") == []
    assert "does-not-exist" in capsys.readouterr().err


def test_dispatched_by_the_main_cli(bench_env: Any, monkeypatch: Any) -> None:
    import sys

    from emupipeline import cli

    monkeypatch.setattr(sys, "argv", ["emupipeline", "upscale-bench", "--images", "1"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0


def test_image_name_with_percent(bench_env: Any, tmp_project: Path, capsys: Any) -> None:
    """`50%d.png`: magick must not see the `%` (it would read `500.png`)."""
    from emupipeline.upscale_bench import main

    imgs = tmp_project / "source" / "images"
    for p in imgs.iterdir():
        p.rename(imgs / f"50%d {p.name}")
    assert main(["--images", "1", "--models", "realesrgan-x4plus"]) == 0
    assert "failed" not in capsys.readouterr().out
    paths = [a for c in bench_env.called("magick") for a in c[1:] if "/" in a]
    assert paths and all("%" not in a for a in paths), paths


def test_gpu_and_threads_come_from_the_config(
    bench_env: Any, config_factory: Any, tmp_project: Path
) -> None:
    """The benchmark ignored upscale.gpu_id and upscale.threads (it measured a different
    configuration)."""
    from emupipeline.core.config import get_config
    from emupipeline.upscale_bench import main

    current = get_config().schema.model_dump(mode="json", by_alias=True)
    current["upscale"].update({"gpu_id": "1", "threads": "2:4:4"})
    config_factory(current)
    assert main(["--images", "1", "--models", "realesrgan-x4plus"]) == 0
    (cmd,) = bench_env.called("upscayl-bin")
    assert cmd[cmd.index("-g") + 1] == "1"
    assert cmd[cmd.index("-j") + 1] == "2:4:4"


def test_default_gpu_is_not_passed(bench_env: Any) -> None:
    from emupipeline.upscale_bench import main

    assert main(["--images", "1", "--models", "realesrgan-x4plus"]) == 0
    (cmd,) = bench_env.called("upscayl-bin")
    assert "-g" not in cmd and cmd[cmd.index("-j") + 1] == "1:2:2"


def test_failure_shows_stderr(bench_env: Any, capsys: Any) -> None:
    """upscayl-bin writes the error to stderr; the benchmark showed the stdout (empty)."""
    from emupipeline.upscale_bench import main

    bench_env.on("upscayl-bin", lambda cmd: (255, "progresso 0%", "vkCreateInstance failed -9"))
    assert main(["--images", "1", "--models", "realesrgan-x4plus"]) == 1
    out = capsys.readouterr().out
    assert "failed: upscayl-bin failed on a.png: vkCreateInstance failed -9" in out


def test_failure_without_stderr_shows_stdout(bench_env: Any, capsys: Any) -> None:
    from emupipeline.upscale_bench import main

    bench_env.on("upscayl-bin", lambda cmd: (1, "only on stdout", ""))
    main(["--images", "1", "--models", "realesrgan-x4plus"])
    assert "upscayl-bin failed on a.png: only on stdout" in capsys.readouterr().out


def test_all_models_failing_is_a_failure(bench_env: Any, tmp_project: Path, capsys: Any) -> None:
    """Before: it ended with 0 and the panel showed "Completed" with an empty report."""
    from emupipeline.upscale_bench import main

    bench_env.on("upscayl-bin", lambda cmd: (255, "", "no Vulkan"))
    assert main(["--images", "1"]) == 1
    assert "No model operated correctly" in capsys.readouterr().err
    assert not list(tmp_project.rglob("upscale-bench-*.csv"))


def test_one_model_failing_is_not(bench_env: Any, capsys: Any) -> None:
    from emupipeline.upscale_bench import main

    def upscayl(cmd: list[str]) -> Any:
        if cmd[cmd.index("-n") + 1] == "realesrgan-x4plus":
            return (255, "", "no memory")
        Path(cmd[cmd.index("-o") + 1]).write_bytes(b"ok")
        return None

    bench_env.on("upscayl-bin", upscayl)
    assert main(["--images", "1"]) == 0


def test_says_which_images_were_used(bench_env: Any, capsys: Any) -> None:
    from emupipeline.upscale_bench import main

    assert main(["--images", "2"]) == 0
    assert "2 of 3 picture(s): a.png, b.png" in capsys.readouterr().out


def test_time_limit_comes_from_the_config(
    bench_env: Any, tmp_project: Path, config_factory: Any
) -> None:
    from emupipeline.core.config import get_config
    from emupipeline.upscale_bench import main

    cfg = get_config().schema
    config_factory(
        {
            "tools": {"upscayl": {"path": cfg.tools["upscayl"].path}},
            "paths": {"images": str(cfg.paths.images)},
            "upscale": {"models_dir": str(tmp_project / "models"), "timeout_min": 0},
        }
    )
    main(["--images", "1"])
    used = [
        kw["timeout"]
        for cmd, kw in zip(bench_env.calls, bench_env.kwargs, strict=True)
        if Path(cmd[0]).name == "upscayl-bin"
    ]
    assert used and set(used) == {None}
