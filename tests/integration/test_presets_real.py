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

    assert alpha(50, 20) == 1.0  # o branco de dentro é do logo (letra): fica
    assert alpha(0, 0) == 1.0  # a borda vermelha continua opaca


def _ask(path: Path, what: str) -> str:
    return imaging.run_magick(["identify", "-format", what, imaging.file_arg(path)]).stdout.strip()


def _red_circle(path: Path, *args: str) -> None:
    """Um círculo vermelho num fundo branco: os cantos sobram depois do corte da margem."""
    imaging.run_magick(
        ["-size", "120x120", "xc:white", "-fill", "red", "-draw", "circle 60,60 60,20",
         "-fill", "white", "-draw", "rectangle 50,50 70,70", *args, str(path)]
    )  # fmt: skip


@pytest.mark.parametrize(("inside", "middle"), [(False, "1"), (True, "0")])
def test_only_the_background_becomes_transparent(
    tmp_path: Path, config_factory: Any, inside: bool, middle: str
) -> None:
    config_factory()
    src, out = tmp_path / "c.png", tmp_path / "o.png"
    _red_circle(src)
    chain = presets.parse([{"trim": {}}, {"transparent": {"inside": inside}}])
    imaging.apply(src, out, chain, fmt="png")
    assert _ask(out, "%w %[fx:p{0,0}.a] %[fx:p{w/2,h/2}.a] %[fx:p{w/2,8}.a]") == f"81 0 {middle} 1"


def test_a_white_logo_without_background_stays_whole(tmp_path: Path, config_factory: Any) -> None:
    """Visto com a arte do box3d: o logo branco sumia inteiro."""
    config_factory()
    src, out = tmp_path / "branco.png", tmp_path / "o.png"
    imaging.run_magick(
        ["-size", "200x80", "xc:none", "-fill", "white", "-draw", "rectangle 20,20 179,59",
         f"png:{src}"]
    )  # fmt: skip
    imaging.apply(src, out, presets.resolve("logo_transparente"), fmt="png")
    assert _ask(out, "%w %h %[opaque]") == "160 40 True"


@pytest.mark.parametrize("preset", ["logo_transparente", "scan_antigo", "normalizar_logo"])
@pytest.mark.parametrize("color", ["white", "navy", "none"])
def test_a_plain_picture_is_refused(
    tmp_path: Path, config_factory: Any, preset: str, color: str
) -> None:
    """O corte da margem de uma imagem de uma cor só deixava 1 pixel vazio."""
    config_factory()
    src = tmp_path / "lisa.png"
    imaging.run_magick(["-size", "200x80", f"xc:{color}", f"png:{src}"])
    with pytest.raises(imaging.NothingLeftError):
        imaging.apply(src, tmp_path / "o.png", presets.resolve(preset), fmt="png")


def test_lossless_webp_stays_lossless(tmp_path: Path, config_factory: Any) -> None:
    config_factory()
    src = tmp_path / "a.webp"
    draw = ["-size", "64x64", "gradient:red-blue", "-fill", "lime", "-draw", "rectangle 9,9 30,30"]
    imaging.run_magick([*draw, "-define", "webp:lossless=true", str(src)])
    chain = presets.parse([{"modulate": {}}])
    imaging.apply(src, tmp_path / "o.webp", chain, fmt="webp")
    assert imaging.rmse(src, tmp_path / "o.webp") == 0


def test_pixel_art_preset_adds_no_color(tmp_path: Path, config_factory: Any) -> None:
    config_factory()
    src = tmp_path / "a.webp"
    imaging.run_magick(
        ["-size", "32x32", "xc:navy", "-fill", "red", "-draw", "rectangle 9,9 20,20",
         "-quality", "80", str(src)]
    )  # fmt: skip
    imaging.apply(src, tmp_path / "o.webp", presets.resolve("pixel_art"), fmt="webp")
    assert _ask(tmp_path / "o.webp", "%k") == _ask(src, "%k")


@pytest.mark.parametrize("ext", ["jpg", "bmp", "png", "webp"])
def test_step_saves_the_transparent_logo_where_it_can_be_transparent(
    tmp_path: Path, config_factory: Any, ext: str
) -> None:
    """Em JPEG o fundo voltava branco, sem aviso."""
    from emupipeline.steps.step_presets import ImagePresets

    folder = tmp_path / "imgs" / "marquees"
    folder.mkdir(parents=True)
    _red_circle(folder / f"a.{ext}")
    config_factory(
        {"paths": {"images": str(tmp_path / "imgs")},
         "imaging": {"apply": {"preset": "logo_transparente"}}}
    )  # fmt: skip
    step = ImagePresets()
    step.run()
    assert step.get_stats()["applied"] == 1
    (out,) = (p for p in folder.iterdir() if p.is_file())
    assert out.name == ("a.webp" if ext == "webp" else "a.png")
    assert _ask(out, "%[fx:p{0,0}.a]") == "0"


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


@pytest.mark.parametrize("quality", ["15", "40"])
def test_jpeg_preset_helps_a_picture_with_detail(
    tmp_path: Path, config_factory: Any, quality: str
) -> None:
    """Com a arte do box3d, a mediana apagava o detalhe: o JPEG comum ficava pior."""
    config_factory()
    clean, bad, out = tmp_path / "c.png", tmp_path / "b.jpg", tmp_path / "o.png"
    imaging.run_magick(
        ["-size", "300x300", "-seed", "3", "xc:gray", "+noise", "Random", "-blur", "0x1.2",
         "-auto-level", "-posterize", "4", "-blur", "0x0.5", f"png:{clean}"]
    )  # fmt: skip
    imaging.run_magick([str(clean), "-quality", quality, str(bad)])
    imaging.apply(bad, out, presets.resolve("jpeg_ruim"), fmt="png")
    assert imaging.rmse(clean, out) < imaging.rmse(clean, bad)


def test_faded_preset_changes_a_good_cover_little(tmp_path: Path, config_factory: Any) -> None:
    """Uma capa que já usa a escala inteira quase não muda."""
    config_factory()
    clean, out = tmp_path / "c.png", tmp_path / "o.png"
    imaging.run_magick(["-size", "300x300", "gradient:", f"png:{clean}"])
    imaging.apply(clean, out, presets.resolve("capa_desbotada"), fmt="png")
    assert imaging.rmse(clean, out) < 0.001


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
    config_factory({"paths": {"images": str(tmp_path / "imgs")}})
    from emupipeline.steps.step_normalize import ImageNormalize

    step = ImageNormalize()
    step.run()
    assert step.get_stats()["normalized"] == 1
    result = src / "mario.png"  # no lugar; o JPEG foi para .emupipeline-original
    info = imaging.identify(result)
    assert (info.format, info.width, info.height) == ("PNG", 200, 80)  # só o logo sobrou
    corners = imaging.run_magick(
        [str(result), "-alpha", "extract", "-format", "%[fx:minima.r]", "info:"], text=True
    )
    assert float(corners.stdout.strip()) == 0.0  # o vão branco entre os blocos ficou transparente


def _normalize(images: Path, config_factory: Any) -> dict[str, int]:
    config_factory({"paths": {"images": str(images)}})
    from emupipeline.steps.step_normalize import ImageNormalize

    step = ImageNormalize()
    step.run()
    stats: dict[str, int] = step.get_stats()
    return stats


_ART = ["-seed", "3", "xc:gray", "+noise", "Random", "-blur", "0x2", "-auto-level"]
_LOGO = ["xc:none", "-fill", "white", "-draw", "roundrectangle 0,0 199,79 20,20", "-fill", "red",
         "-draw", "rectangle 40,20 80,60"]  # fmt: skip


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("covers/a.jpg", ["-size", "300x400", *_ART, "-quality", "70"]),
        ("covers/b.webp", ["-size", "1024x1024", *_ART, "-quality", "70"]),
        ("screenshots/c.png", ["-size", "320x224", *_ART]),
        ("marquees/d.png", ["-size", "200x80", *_LOGO]),
        ("marquees/e.webp", ["-size", "200x80", *_LOGO]),
    ],
)
def test_normalize_leaves_a_picture_that_is_already_right(
    name: str, args: list[str], tmp_path: Path, config_factory: Any
) -> None:
    """Regravar um JPEG ou WebP que já cabe só perdia qualidade e gastava disco."""
    pic = tmp_path / "imgs" / "snes" / name
    pic.parent.mkdir(parents=True)
    imaging.run_magick([*args, str(pic)])
    before = pic.read_bytes()
    stats = _normalize(tmp_path / "imgs", config_factory)
    assert stats.get("already_right") == 1 and "normalized" not in stats
    assert [p for p in pic.parent.rglob("*") if p.is_file()] == [pic]
    assert pic.read_bytes() == before


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("covers/wide.jpg", ["-size", "1025x100", *_ART]),
        ("covers/tall.jpg", ["-size", "100x1025", *_ART]),
        ("covers/cmyk.jpg", ["-size", "300x400", *_ART, "-colorspace", "CMYK"]),
        ("marquees/margin.png", ["-size", "260x120", *_LOGO]),
        ("marquees/white.png", ["-size", "200x80", *_LOGO, "-background", "white", "-flatten"]),
        ("marquees/large.webp", ["-size", "200x80", *_LOGO, "-resize", "900x"]),
    ],
)
def test_normalize_still_does_what_is_needed(
    name: str, args: list[str], tmp_path: Path, config_factory: Any
) -> None:
    pic = tmp_path / "imgs" / "snes" / name
    pic.parent.mkdir(parents=True)
    imaging.run_magick([*args, str(pic)])
    stats = _normalize(tmp_path / "imgs", config_factory)
    assert stats.get("normalized") == 1
    assert pic.is_file()  # um WebP guarda transparência: não vira PNG
