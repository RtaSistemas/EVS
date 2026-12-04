"""Presets embutidos no ImageMagick real (EVS-WO-003 T9)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from emupipeline.core import imaging, presets

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("name", sorted(presets.BUILTIN))
def test_builtin_preset_output_decodes(name: str, tmp_path: Path, config_factory: Any) -> None:
    config_factory()
    src = tmp_path / "a.png"
    imaging.run_magick(
        ["-size", "120x90", "xc:white", "-fill", "navy", "-draw", "rectangle 20,20 80,60",
         f"png:{src}"]
    )  # fmt: skip
    out = tmp_path / "b.png"
    imaging.apply(src, out, presets.resolve(name), fmt="png")
    assert imaging.decode_check(out)


def test_logo_preset_makes_the_background_transparent(tmp_path: Path, config_factory: Any) -> None:
    config_factory()
    src = tmp_path / "logo.png"
    imaging.run_magick(
        ["-size", "200x100", "xc:white", "-fill", "red", "-draw", "rectangle 50,30 150,70",
         "-fill", "white", "-draw", "rectangle 90,45 110,55", f"png:{src}"]
    )  # fmt: skip
    out = tmp_path / "logo_t.png"
    imaging.apply(src, out, presets.resolve("logo_transparente"), fmt="png")
    info = imaging.identify(out)
    assert (info.width, info.height) == (101, 41)  # margem branca cortada

    def alpha(x: int, y: int) -> float:
        r = imaging.run_magick(
            ["identify", "-format", f"%[fx:p{{{x},{y}}}.a]", imaging.file_arg(out)]
        )
        return float(r.stdout)

    assert alpha(50, 20) == 0.0  # o miolo branco virou transparente
    assert alpha(0, 0) == 1.0  # a borda vermelha continua opaca
