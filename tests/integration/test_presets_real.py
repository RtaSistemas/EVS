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


def _damaged(tmp_path: Path) -> dict[str, Path]:
    """Imagem limpa e versões estragadas de propósito (desbotada, ruidosa, JPEG forte)."""
    clean = tmp_path / "clean.png"
    imaging.run_magick(
        ["-size", "300x200", "xc:white", "-fill", "navy", "-draw", "rectangle 30,30 150,170",
         "-fill", "red", "-draw", "circle 220,100 260,140", f"png:{clean}"]
    )  # fmt: skip
    faded, noisy, jpeg = tmp_path / "faded.png", tmp_path / "noisy.png", tmp_path / "j.jpg"
    imaging.run_magick([str(clean), "-fill", "rgb(200,170,90)", "-colorize", "35%", "-level",
                        "15%,85%", f"png:{faded}"])  # fmt: skip
    imaging.run_magick([str(clean), "-seed", "7", "-attenuate", "0.6", "+noise", "Gaussian",
                        f"png:{noisy}"])  # fmt: skip
    imaging.run_magick([str(clean), "-quality", "8", f"jpg:{jpeg}"])
    # Scan: fundo em degradê (sem borda lisa, o trim não corta), tinta preta, desbotado
    # e com ruído.
    scan_clean, scan = tmp_path / "scan_clean.png", tmp_path / "scan.png"
    imaging.run_magick(
        ["-size", "300x200", "gradient:white-lightblue", "-fill", "navy",
         "-draw", "rectangle 30,30 150,170", "-fill", "black",
         "-draw", "rectangle 180,60 270,75", "-draw", "rectangle 180,90 250,105",
         f"png:{scan_clean}"]
    )  # fmt: skip
    imaging.run_magick([str(scan_clean), "-fill", "rgb(200,170,90)", "-colorize", "35%", "-level",
                        "15%,85%", "-seed", "7", "-attenuate", "0.6", "+noise", "Gaussian",
                        f"png:{scan}"])  # fmt: skip
    return {"clean": clean, "faded": faded, "noisy": noisy, "jpeg": jpeg,
            "scan": scan, "scan_clean": scan_clean}  # fmt: skip


@pytest.mark.parametrize(
    ("preset", "damage", "must_reach"),
    [
        ("capa_desbotada", "faded", 0.02),  # erro de 0,088 → abaixo de 0,02
        ("jpeg_ruim", "noisy", 0.03),  # 0,044 → abaixo de 0,03
        ("jpeg_ruim", "jpeg", 0.039),  # 0,040 → abaixo de 0,039
        ("scan_antigo", "scan", 0.07),  # 0,11 → abaixo de 0,07
    ],
)
def test_restoration_gets_closer_to_the_clean_image(
    preset: str, damage: str, must_reach: float, tmp_path: Path, config_factory: Any
) -> None:
    config_factory()
    files = _damaged(tmp_path)
    clean = files["scan_clean"] if damage == "scan" else files["clean"]
    before = imaging.rmse(files[damage], clean)
    out = tmp_path / "restored.png"
    imaging.apply(files[damage], out, presets.resolve(preset), fmt="png")
    after = imaging.rmse(out, clean)
    assert after < before, (preset, damage, before, after)
    assert after < must_reach, (preset, damage, before, after)


def test_normalize_logo_comes_out_trimmed_with_alpha(tmp_path: Path, config_factory: Any) -> None:
    """Logo (dois blocos com vão branco) num fundo branco largo: sai cortado e com alpha."""
    src = tmp_path / "imgs" / "snes" / "marquees"
    src.mkdir(parents=True)
    logo = src / "mario.jpg"
    imaging.run_magick(
        ["-size", "600x300", "xc:white", "-fill", "red", "-draw", "rectangle 200,100 279,179",
         "-draw", "rectangle 320,100 399,179",
         "-quality", "95", f"jpg:{logo}"]
    )  # fmt: skip
    out = tmp_path / "out"
    config_factory(
        {"imaging": {"normalize": {"folder": str(tmp_path / "imgs"), "output_dir": str(out)}}}
    )
    from emupipeline.steps.step_normalize import ImageNormalize

    step = ImageNormalize()
    step.run()
    assert step.get_stats()["normalized"] == 1
    result = out / "snes" / "marquees" / "mario.png"
    info = imaging.identify(result)
    assert (info.format, info.width, info.height) == ("PNG", 200, 80)  # só o logo sobrou
    corners = imaging.run_magick(
        [str(result), "-alpha", "extract", "-format", "%[fx:minima.r]", "info:"], text=True
    )
    assert float(corners.stdout.strip()) == 0.0  # o vão branco entre os blocos ficou transparente
