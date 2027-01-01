"""
Real ImageMagick (EVS-WO-003 T4/T5). It needs `magick` in the PATH, or installed with
`emupipeline tools install imagemagick` (the CI installs the pinned version).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from emupipeline.core import imaging

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _real_magick(config_factory: Any) -> None:
    config_factory()
    try:
        imaging.run_magick(["-version"])
    except imaging.ImagingError as exc:
        pytest.fail(f"The integration tests need the real ImageMagick: {exc}")


def _copy(name: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURES / name, dest)
    return dest


class TestDecode:
    @pytest.mark.parametrize("name", ["valid.png", "valid.webp"])
    def test_valid_images_pass(self, tmp_path: Path, name: str) -> None:
        assert imaging.decode_check(_copy(name, tmp_path / name))

    def test_truncated_webp_fails(self, tmp_path: Path) -> None:
        result = imaging.decode_check(_copy("truncated.webp", tmp_path / "t.webp"))
        assert not result

    def test_truncated_jpeg_fails(self, tmp_path: Path) -> None:
        """ImageMagick only gives a WARNING ("premature end of data segment") and ends with 0."""
        full = tmp_path / "full.jpg"
        imaging.run_magick(["-size", "64x64", "gradient:red-blue", f"jpg:{full}"])
        data = full.read_bytes()
        cut = tmp_path / "cut.jpg"
        cut.write_bytes(data[: len(data) * 2 // 3])
        assert imaging.decode_check(full)
        result = imaging.decode_check(cut)
        assert not result
        assert "jpeg" in str(result).lower() or "premature" in str(result).lower()

    def test_brackets_in_the_name_are_part_of_the_name(self, tmp_path: Path) -> None:
        """'Game (USA) [!].png' is usual in ROM sets; it must not become a selection of a frame."""
        img = _copy("valid.png", tmp_path / "Game (USA) [!].png")
        assert imaging.decode_check(img)


class TestConvert:
    def test_png_to_webp_keeps_transparency(self, tmp_path: Path) -> None:
        src = tmp_path / "rgba.png"
        imaging.run_magick(["-size", "8x8", "xc:rgba(255,0,0,0.5)", f"png32:{src}"])
        before = imaging.run_magick(["identify", "-format", "%A", imaging.file_arg(src)])
        assert before.stdout.strip().lower() in ("true", "blend")  # the source has an alpha channel
        out = tmp_path / "out.tmp"
        imaging.to_webp(src, out, quality=85)
        assert imaging.decode_check(out)
        assert imaging.identify(out).format == "WEBP"
        alpha = imaging.run_magick(["identify", "-format", "%A", imaging.file_arg(out)])
        assert alpha.stdout.strip().lower() in ("true", "blend")  # the WebP keeps the alpha
        # It is still red with 50% of transparency: no white background painted below it.
        rgba = imaging.run_magick(
            ["identify", "-format", "%[fx:int(255*p{0,0}.r+0.5)] %[fx:int(255*p{0,0}.g+0.5)] "
             "%[fx:int(255*p{0,0}.a+0.5)]", imaging.file_arg(out)]
        )  # fmt: skip
        r, g, a = (int(x) for x in rgba.stdout.split())
        assert r >= 240 and g <= 15 and 110 <= a <= 145, (r, g, a)

    def test_unsharp_output_decodes(self, tmp_path: Path) -> None:
        src = _copy("valid.png", tmp_path / "a.png")
        out = tmp_path / "b.tmp"
        from emupipeline.core import presets

        imaging.apply(src, out, presets.resolve("sharpen_upscaled"), fmt="png")
        assert imaging.decode_check(out)


class TestPolicyAndLimits:
    def test_msl_script_is_refused(self, tmp_path: Path) -> None:
        msl = tmp_path / "x.msl"
        msl.write_text('<?xml version="1.0"?><image><read filename="xc:red"/></image>')
        r = imaging.run_magick([f"msl:{msl}", f"png:{tmp_path / 'o.png'}"])
        assert r.returncode != 0
        # "not authorized" or "not allowed by the security policy", depending on the build.
        assert "security policy" in r.stderr.lower() or "notauthorized" in r.stderr.lower()
        assert not (tmp_path / "o.png").exists()

    def test_url_is_refused(self, tmp_path: Path) -> None:
        r = imaging.run_magick(["https://example.invalid/a.png", f"png:{tmp_path / 'o.png'}"])
        assert r.returncode != 0
        assert not (tmp_path / "o.png").exists()

    def test_postscript_is_refused(self, tmp_path: Path) -> None:
        ps = tmp_path / "a.ps"
        ps.write_text("%!PS\nshowpage\n")
        r = imaging.run_magick([f"ps:{ps}", f"png:{tmp_path / 'o.png'}"])
        assert r.returncode != 0
        assert not (tmp_path / "o.png").exists()

    def test_width_limit(self, tmp_path: Path) -> None:
        r = imaging.run_magick(["-size", "60000x2", "xc:red", f"png:{tmp_path / 'o.png'}"])
        assert r.returncode != 0
        assert "limit" in r.stderr.lower()
