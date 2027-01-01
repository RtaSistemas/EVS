"""
upscayl-bin real (EVS-WO-003 T6), numa GPU de verdade ou no Vulkan por software
do Mesa (lavapipe), que é o que o CI usa.

Precisa de: `upscayl-bin` no PATH, os modelos em EMUPIPELINE_TEST_UPSCAYL_MODELS
(o CI instala com `emupipeline tools install upscayl`), ImageMagick e Vulkan.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from emupipeline.core import imaging

pytestmark = pytest.mark.integration


@pytest.fixture
def models() -> Path:
    raw = os.environ.get("EMUPIPELINE_TEST_UPSCAYL_MODELS")
    if not raw or not (Path(raw) / "realesrgan-x4plus.param").is_file():
        pytest.fail(
            "Set EMUPIPELINE_TEST_UPSCAYL_MODELS (the folder models of the installed upscayl)"
        )
    return Path(raw)


def test_real_upscale_doubles_and_sharpens(
    models: Path, tmp_project: Path, config_factory: Any
) -> None:
    src = tmp_project / "output" / "images"  # paths.images: no lugar (WO-005)
    src.mkdir(parents=True, exist_ok=True)
    config_factory(
        {
            "upscale": {
                "model": "realesrgan-x4plus",
                "models_dir": str(models),
                "scale": 2,
                "post_preset": "sharpen_upscaled",
            },
        }
    )
    imaging.run_magick(["-size", "24x24", "gradient:red-blue", f"png:{src / 'g.png'}"])

    from emupipeline.steps.step_upscale import Upscaler

    up = Upscaler()
    up.run()

    assert up.get_stats().get("upscaled") == 1, up.get_stats()
    result = src / "g.webp"
    assert imaging.decode_check(result)
    info = imaging.identify(result)
    assert (info.format, info.width, info.height) == ("WEBP", 48, 48)
    hidden = [p.name for p in src.iterdir() if p.name.startswith(".")]
    assert hidden == [".emupipeline-original"]  # o PNG anterior; nenhum .raw sobrou


def test_route_keeps_pixel_art_colors_exactly(
    models: Path, tmp_project: Path, config_factory: Any
) -> None:
    """Sprite 32x32 ampliado 4x pela rota: nenhuma cor nova (a rede neural criaria)."""
    src = tmp_project / "output" / "images"  # paths.images: no lugar (WO-005)
    src.mkdir(parents=True, exist_ok=True)
    config_factory(
        {
            "upscale": {
                "models_dir": str(models),
                "scale": 4,
                "route": True,
                "post_preset": None,
                "output_format": "png",
            },
        }
    )
    sprite = src / "sprite.png"
    imaging.run_magick(
        ["-size", "32x32", "xc:white", "-fill", "blue", "-draw", "rectangle 4,4 15,15",
         "-fill", "red", "-draw", "rectangle 18,8 28,26", f"png:{sprite}"]
    )  # fmt: skip

    from emupipeline.steps.step_upscale import Upscaler

    up = Upscaler()
    up.run()
    assert up.get_stats().get("nearest_scaled") == 1, up.get_stats()
    result = src / "sprite.png"
    (kept,) = src.glob(".emupipeline-original/*/files/sprite.png")
    info = imaging.identify(result)
    assert (info.width, info.height) == (128, 128)

    def colors(path: Path) -> str:
        r = imaging.run_magick(["identify", "-format", "%k", imaging.file_arg(path)])
        return r.stdout.strip()

    assert colors(result) == colors(kept) == "3"
