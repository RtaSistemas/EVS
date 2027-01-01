"""
What the image steps must not damage, with the real ImageMagick (D33).

Animation, photo with a rotation mark (EXIF), color profile, CMYK, and the quality of the
compression. The enlarged picture must also be the same picture (a defective GPU writes black).
"""

from __future__ import annotations

import struct
import subprocess
from typing import TYPE_CHECKING, Any

import pytest

from emupipeline.core import imaging, presets
from emupipeline.core.execution_mode import AuditReport, ExecutionMode

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration


@pytest.fixture
def images(tmp_project: Path, config_factory: Any) -> Path:
    config_factory()
    folder = tmp_project / "output" / "images" / "covers"
    folder.mkdir(parents=True)
    return folder


def _make(path: Path, *args: str) -> Path:
    # Direct, without the policy of the program: it refuses (correctly) plasma: and the loose
    # profile.
    magick = imaging._binary()
    subprocess.run([magick, *args, str(path)], check=True, capture_output=True)
    return path


def _ask(path: Path, what: str) -> str:
    return str(imaging.run_magick(["identify", "-format", f"{what}\\n", str(path)]).stdout).split(
        "\n"
    )[0]


def _animated(folder: Path, kind: str) -> Path:
    frames = ["-delay", "20", "-size", "80x60", "xc:#f00", "xc:#0f0", "xc:#00f"]
    path = _make(folder / f"anim.{'gif' if kind == 'gif' else 'webp'}", *frames)
    if kind != "apng":
        return path
    path.unlink()
    png = _make(folder / "anim.png", "-size", "80x60", "xc:#f00").read_bytes()
    chunk = struct.pack(">I", 8) + b"acTL" + struct.pack(">II", 2, 0) + b"\0\0\0\0"
    (folder / "anim.png").write_bytes(png[:33] + chunk + png[33:])
    return folder / "anim.png"


def _sideways(folder: Path) -> Path:
    """JPEG of 200x100 with the mark "rotate 90 degrees" (orientation 6), such as from a phone."""
    path = _make(folder / "photo.jpg", "-size", "200x100", "gradient:#a00-#00a")
    data = path.read_bytes()
    tiff = b"MM\0*\0\0\0\x08\0\x01" + struct.pack(">HHIHH", 0x112, 3, 1, 6, 0) + b"\0" * 4
    app1 = b"Exif\0\0" + tiff
    path.write_bytes(data[:2] + b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + data[2:])
    assert _ask(path, "%[orientation]") == "RightTop"
    return path


def _step(name: str, mode: ExecutionMode = ExecutionMode.NORMAL) -> Any:
    from emupipeline.steps.step_convert import WebPConverter
    from emupipeline.steps.step_normalize import ImageNormalize
    from emupipeline.steps.step_presets import ImagePresets

    steps: dict[str, Any] = {
        "webp": WebPConverter, "preset": ImagePresets, "normalize": ImageNormalize,
    }  # fmt: skip
    return steps[name](mode=mode, audit=AuditReport())


class TestAnimated:
    @pytest.mark.parametrize("mode", list(ExecutionMode))
    @pytest.mark.parametrize("kind", ["gif", "webp", "apng"])
    @pytest.mark.parametrize("step", ["preset", "normalize"])
    def test_is_not_reduced_to_one_frame(
        self, images: Path, step: str, kind: str, mode: ExecutionMode
    ) -> None:
        path = _animated(images, kind)
        before = path.read_bytes()
        run = _step(step, mode)
        run.run()
        assert path.read_bytes() == before
        assert run.get_stats()["skipped_animated"] == 1

    def test_webp_skips_an_animated_png(self, images: Path) -> None:
        path = _animated(images, "apng")
        run = _step("webp")
        run.run()
        assert path.exists()
        assert run.get_stats()["skipped_animated"] == 1

    def test_still_images_are_not_animated(self, images: Path) -> None:
        for ext in ("gif", "webp", "png", "jpg", "bmp"):
            still = _make(images / f"s.{ext}", "-size", "9x9", "xc:#f00")
            assert not imaging.is_animated(still), ext


class TestOrientation:
    @pytest.mark.parametrize("step", ["webp", "preset", "normalize"])
    def test_the_picture_is_turned_and_not_only_unmarked(self, images: Path, step: str) -> None:
        path = _sideways(images)
        _step(step).run()
        out = path if path.exists() else path.with_suffix(".webp")
        info = imaging.identify(out)
        assert info.height == 2 * info.width, info
        assert _ask(out, "%[orientation]") in ("Undefined", "TopLeft")


class TestColor:
    def test_strip_keeps_the_color_profile(self, images: Path) -> None:
        src = _make(images / "a.png", "-size", "20x20", "xc:#a53")
        fake = images.parent / "profile.icc"
        fake.write_bytes(_icc())
        tagged = _make(images / "b.png", str(src), "-profile", str(fake))
        assert _ask(tagged, "%[profile:icc]") != ""
        out = images / "c.png"
        imaging.apply(tagged, out, presets.parse(["strip"]), fmt="png")
        assert _ask(out, "%[profile:icc]") == _ask(tagged, "%[profile:icc]")

    @pytest.mark.parametrize("step", ["webp", "preset", "normalize"])
    def test_cmyk_becomes_srgb(self, images: Path, step: str) -> None:
        path = _make(images / "c.jpg", "-size", "40x40", "xc:#c84010", "-colorspace", "CMYK")
        _step(step).run()
        out = path if path.exists() else path.with_suffix(".webp")
        assert _ask(out, "%[colorspace]") == "sRGB"


class TestQuality:
    def test_presets_write_webp_with_the_configured_quality(
        self, images: Path, config_factory: Any
    ) -> None:
        src = _make(images / "a.png", "-size", "300x300", "plasma:#f00-#00f")
        chain = presets.parse(["srgb"])
        sizes = []
        for quality in (30, 95):
            config_factory({"webp": {"quality": quality}})
            imaging.apply(src, images / "o.webp", chain, fmt="webp")
            sizes.append((images / "o.webp").stat().st_size)
        assert sizes[1] > 2 * sizes[0]


class TestSamePicture:
    """The enlarged picture must be the original: a defective GPU writes black or noise, and this
    decodes without an error."""

    @pytest.fixture
    def src(self, images: Path) -> Path:
        return _make(images / "src.png", "-seed", "3", "-size", "90x120", "plasma:#f80-#024")

    @pytest.mark.parametrize("how", ["xc:#000", "xc:#888", "xc:#fff", "plasma:#0f0-#f0f"])
    def test_another_picture_is_refused(self, images: Path, src: Path, how: str) -> None:
        out = _make(images / "o.png", "-seed", "9", "-size", "180x240", how)
        assert not imaging.same_picture(src, out, scale=2)

    @pytest.mark.parametrize("args", [["-resize", "200%"], ["-sample", "200%"],
                                      ["-resize", "200%", "-unsharp", "0x1+1+0.02"]])  # fmt: skip
    def test_the_enlarged_picture_passes(self, images: Path, src: Path, args: list[str]) -> None:
        assert imaging.same_picture(src, _make(images / "o.png", str(src), *args), scale=2)

    def test_the_wrong_size_is_refused(self, images: Path, src: Path) -> None:
        checked = imaging.same_picture(src, _make(images / "o.png", str(src)), scale=2)
        assert not checked
        assert "180x240" in str(checked)

    def test_dark_flat_and_transparent_pictures_pass(self, images: Path) -> None:
        for i, args in enumerate((
            ["-size", "60x60", "gradient:#000-#111"], ["-size", "60x60", "xc:#000"],
            ["-size", "60x60", "xc:none", "-fill", "#f00", "-draw", "circle 30,30 30,5"],
        )):  # fmt: skip
            src = _make(images / f"d{i}.png", *args)
            out = _make(images / f"e{i}.png", str(src), "-resize", "200%")
            assert imaging.same_picture(src, out, scale=2), args


def _icc() -> bytes:
    """A minimum RGB ICC profile (only the header and one tag), to go with the picture."""
    text = b"desc\0\0\0\0\0\0\0\x05Teste"[:20].ljust(20, b"\0")
    tags = struct.pack(">I", 1) + b"desc" + struct.pack(">II", 144, len(text))
    size = 128 + len(tags) + len(text)
    head = struct.pack(">I", size) + b"\0\0\0\0\x02\x10\0\0mntrRGB XYZ " + b"\0" * 12 + b"acsp"
    return head.ljust(128, b"\0") + tags + text
