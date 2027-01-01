"""
emupipeline upscale-bench — measures models and tile sizes of upscayl on this computer (EVS-WO-003
T7).

For each picture: make it smaller by the scale, enlarge it back with the model, and compare it with
the original (RMSE of ImageMagick: 0 = equal). It shows the average time and error of each model and
tile, and writes a CSV to paths.output_reports. The defaults of upscale.model and upscale.tile come
from this table.
"""

from __future__ import annotations

import argparse
import csv
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from emupipeline.core import imaging, limits
from emupipeline.core.exec import run as run_program
from emupipeline.core.paths import walk_files
from emupipeline.steps.step_upscale import (
    IMAGE_EXTS,
    INSTALL_HINT,
    available_models,
    device_options,
    model_problem,
    models_folder,
    upscayl_command,
)
from emupipeline.tools.locate import binary_path, installed_data_dir


def _parse(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="emupipeline upscale-bench", description=__doc__)
    p.add_argument("--models", help="Models with a comma between them (default: all)")
    p.add_argument(
        "--tiles", default="0", help=("Tiles with a comma between them (example: 0,128,256)")
    )
    p.add_argument("--images", type=int, default=5, help="Number of input pictures to use")
    p.add_argument("--scale", type=int, choices=(2, 3, 4), help="Default: upscale.scale")
    return p.parse_args(argv)


@dataclass(frozen=True)
class _Bench:
    binary: str
    models_dir: Path
    scale: int
    work: Path
    timeout: float | None  # seconds for each picture (upscale.timeout_min)
    device: dict[str, str]  # gpu and jobs of upscale (the same as in the step)


def _one(bench: _Bench, model: str, tile: int, img: Path) -> tuple[float, float]:
    """(seconds, rmse) of a picture: make it smaller, enlarge it back, and compare."""
    binary, models_dir, scale, work = bench.binary, bench.models_dir, bench.scale, bench.work
    info = imaging.identify(img)
    run_dir = Path(tempfile.mkdtemp(prefix=f"{model}-{tile}-", dir=work))  # unique names
    small = run_dir / "small.png"
    imaging.resize(img.resolve(), small, f"{100 / scale:.4f}%")
    out = run_dir / "up.png"
    cmd = upscayl_command(
        binary,
        small,
        out,
        model=model,
        models_dir=models_dir,
        scale=scale,
        fmt="png",
        tile=tile,
        **bench.device,
    )
    started = time.monotonic()
    result = run_program(cmd, timeout=bench.timeout)
    seconds = time.monotonic() - started
    if result.returncode != 0 or not out.is_file():
        # upscayl-bin writes the error to the stderr (the stdout has only the progress).
        why = (result.stderr or "").strip() or (result.stdout or "").strip()
        raise imaging.ImagingError(f"upscayl-bin failed on {img.name}: {why[-200:]}")
    same = run_dir / "same.png"
    imaging.resize(out, same, f"{info.width}x{info.height}!")
    return seconds, imaging.rmse(same, img.resolve())


def main(argv: list[str] | None = None) -> int:  # noqa: C901 — steps of the command, in sequence
    """Entry point of `emupipeline upscale-bench`."""
    from emupipeline.core.config import get_config

    args = _parse(sys.argv[2:] if argv is None else argv)
    cfg = get_config()
    up = cfg.get("upscale")
    binary = binary_path("upscayl-bin")
    configured = getattr(up, "models_dir", None)
    models_dir = Path(str(configured)) if configured else installed_data_dir("upscayl", "models")
    if binary is None or models_dir is None:
        print(f"Cannot find upscayl-bin or its models. {INSTALL_HINT}", file=sys.stderr)
        return 1
    models = args.models.split(",") if args.models else available_models(models_dir)
    for model in models:
        problem = model_problem(models_dir, model)
        if problem:
            print(problem, file=sys.stderr)
            return 1
    src = Path(str(cfg.get("paths", "images") or ""))
    found = [p for p in walk_files(src) if p.suffix.lower() in IMAGE_EXTS]
    images = found[: args.images]
    if not images:
        print(f"There are no pictures in {src} (paths.images).", file=sys.stderr)
        return 1
    scale = args.scale or int(getattr(up, "scale", 2))
    tiles = [int(t) for t in args.tiles.split(",")]

    rows: list[dict[str, str]] = []
    print(
        f"{len(images)} of {len(found)} picture(s): {', '.join(p.name for p in images)}  "
        "(--images changes the number)"
    )
    print(f"\n{'Model':<30} {'tile':>5} {'s/picture':>9} {'RMSE':>8}")
    with (
        tempfile.TemporaryDirectory(prefix="upscale-bench-") as tmp,
        models_folder(models_dir) as usable,
    ):
        bench = _Bench(
            binary, usable, scale, Path(tmp), limits.seconds(up.timeout_min), device_options(up)
        )
        for model in models:
            for tile in tiles:
                try:
                    runs = [_one(bench, model, tile, img) for img in images]
                except (imaging.ImagingError, OSError, subprocess.TimeoutExpired) as exc:
                    print(f"{model:<30} {tile:>5}  failed: {exc}")
                    continue
                secs = sum(r[0] for r in runs) / len(runs)
                err = sum(r[1] for r in runs) / len(runs)
                print(f"{model:<30} {tile:>5} {secs:>9.2f} {err:>8.4f}")
                rows.append(
                    {
                        "model": model,
                        "tile": str(tile),
                        "seconds": f"{secs:.3f}",
                        "rmse": f"{err:.5f}",
                    }
                )
    if not rows:
        print(
            "No model operated correctly (see the reasons above); there is no report.",
            file=sys.stderr,
        )
        return 1
    reports = Path(str(cfg.get("paths", "output_reports")))
    reports.mkdir(parents=True, exist_ok=True)
    report = reports / f"upscale-bench-{datetime.now():%Y%m%d-%H%M%S}.csv"
    with report.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["model", "tile", "seconds", "rmse"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nA lower RMSE is nearer to the original. Report: {report}")
    return 0
