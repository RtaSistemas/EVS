"""
Calibration of the triage with the real ImageMagick (EVS-WO-003 T8, D12).

Synthetic set, made at the time of the test (no art of games in the repository), each picture with
its expected class. The default limits of imaging.triage are the ones that classify this set
correctly.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import pytest

from emupipeline.core import imaging

pytestmark = pytest.mark.integration

SHAPES = [
    "-fill", "black", "-draw", "rectangle 100,100 300,300",
    "-draw", "circle 500,300 600,400", "-fill", "red", "-draw", "rectangle 350,50 700,150",
]  # fmt: skip

# Photo with grain, soft edges, and slanted "letters": such as a real cover.
LETTERS = " ".join(
    f"polygon {x},{y} {x + 22},{y + 4} {x + 15},{y + 30} {x - 5},{y + 24}"
    for y in range(40, 560, 52)
    for x in range(40, 760, 44)
)
COVER = [
    "-size", "800x600", "-seed", "7", "xc:gray50", "+noise", "random", "-blur", "0x14",
    "-auto-level", "-attenuate", "0.3", "+noise", "gaussian", "-fill", "black",
    "-draw", "rectangle 0,0 400,600", "-fill", "white", "-draw", LETTERS, "-blur", "0x0.6",
]  # fmt: skip
SPRITE = [
    "-size", "48x40", "xc:white", "-fill", "blue", "-draw", "rectangle 4,4 20,20", "-fill", "red",
    "-draw", "rectangle 24,8 40,12", "-draw", "rectangle 28,20 32,36", "-draw", "line 2,38 20,24",
]  # fmt: skip
CLEAR = ["-size", "800x600", "xc:none", "-fill", "white", "-draw"]

# name → (command to make it, expected classes)
LABELS: dict[str, tuple[list[str], str]] = {
    "sharp.png": (["-size", "800x600", "xc:white", *SHAPES], ""),
    "sharp_half.png": (["-size", "800x600", "xc:white", *SHAPES, "-resize", "50%"], "small"),
    "blurred.png": (["-size", "800x600", "xc:white", *SHAPES, "-blur", "0x12"], "blurry"),
    "degrade.png": (["-size", "800x600", "gradient:navy-orange"], "blurry"),
    "blank.png": (["-size", "800x600", "xc:gray50"], "blank"),
    "sprite.png": (SPRITE, "pixel_art small"),
    "sprite_20x.png": ([*SPRITE, "-scale", "2000%"], "pixel_art"),
    # Real cases that had a wrong result (step image_triage with the art of box3d,
    # docs/EVIDENCE.md):
    "cover.png": (COVER, ""),
    "cover_blurred.png": ([*COVER, "-blur", "0x6"], "blurry"),  # the old sharpness told no
    "cover_enlarged.png": ([*COVER, "-resize", "12%", "-resize", "800x600!"], "blurry"),
    "cover_gray.png": ([*COVER, "-colorspace", "gray", "-depth", "8"], ""),  # it was pixel art
    "cover_256.png": ([*COVER, "-colors", "256"], ""),  # it was pixel art
    "logo_white.png": ([*CLEAR, "rectangle 100,200 700,400"], ""),
    "mark_left.png": ([*CLEAR, "rectangle 40,40 160,120"], ""),
    "mark_right.png": ([*CLEAR, "circle 700,500 740,540"], ""),
    "transparent.png": (["-size", "800x600", "xc:none"], "blank"),
}


def test_calibration_set(tmp_project: Path, config_factory: Any) -> None:
    folder = tmp_project / "calibration"
    folder.mkdir()
    config_factory({"paths": {"images": str(folder)}})
    for name, (cmd, _) in LABELS.items():
        r = imaging.run_magick([*cmd, f"png:{folder / name}"])
        assert r.returncode == 0, r.stderr

    whole = (folder / "cover.png").read_bytes()
    (folder / "cut.png").write_bytes(whole[: len(whole) // 2])

    from emupipeline.steps.step_triage import ImageTriage

    ImageTriage().run()

    (report,) = (tmp_project / "output" / "reports").glob("triage-*.csv")
    rows = {Path(r["file"]).name: r for r in csv.DictReader(report.open(encoding="utf-8"))}
    got = {name: rows[name]["classes"] for name in rows}
    assert got == {**{name: expected for name, (_, expected) in LABELS.items()},
                   "cut.png": "broken"}  # fmt: skip
    # The same picture in a different size, in gray, or with fewer colors is a duplicate; different
    # shapes on a transparent background are not (64 templates of box3d were one group).
    groups: dict[str, set[str]] = {}
    for name, row in rows.items():
        groups.setdefault(row["duplicate_group"], set()).add(name)
    alone = groups.pop("")
    assert {"mark_left.png", "mark_right.png", "logo_white.png", "blank.png",
            "transparent.png", "degrade.png"} <= alone  # fmt: skip
    assert any({"sharp.png", "sharp_half.png"} <= g for g in groups.values())
    assert any({"cover.png", "cover_256.png"} <= g for g in groups.values())
    assert {"sprite.png", "sprite_20x.png"} in groups.values()
