"""
ImageMagick: the only image engine of the project (EVS-WO-003, D13/D14).

Each `magick` goes through `run_magick`, which:
- finds the program with `tools.locate` (without it: an error with the installation instruction;
  there is no alternative path);
- applies the policy of the project (core/magick/policy.xml: only the used formats, no URL, script,
  or vector) and the limits of `imaging.limits`;
- with `parallel=True`, limits ImageMagick to one thread (the step already uses all the cores with
  more than one file at the same time).

Files always go as an absolute path (`file_arg`): a name such as `msl:x` or `-write` never becomes
an option or a format. A name with `%` never gets to magick, which replaces `%d`/`%o`/`%x` with the
number of the scene (`50%d off.png` becomes `500 off.png`). `_SafeNames` gives it a name without `%`
in a temporary folder.
"""

from __future__ import annotations

import functools
import itertools
import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.exec import run as run_program
from emupipeline.core.verify import Failed, Result, Verified

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import TracebackType

    from emupipeline.core.config_schema import ImagingLimits
    from emupipeline.core.presets import Chain

POLICY_DIR = Path(__file__).with_name("magick")
INSTALL_HINT = "Install it with: emupipeline tools install imagemagick"
GRACE_S = 30  # more than imaging.limits.time: magick stops itself before


class ImagingError(RuntimeError):
    """ImageMagick is not available, or could not process the picture."""


class NothingLeftError(ImagingError):
    """The preset would delete the full picture: not a defect, the picture stays as it was."""


@dataclass(frozen=True)
class ImageStats:
    """Measures of the triage (core/triage.py)."""

    format: str
    width: int
    height: int
    colors: int  # different colors
    stddev: float  # deviation of the brightness, 0–1 (≈ 0: blank picture)
    contrast: float  # from the darkest to the lightest point, 0–1
    sharpness: float  # fine detail ÷ medium detail (sharp: above 0.55; blurred: below 0.45)
    hard_edges: bool  # the colors change at once, without an intermediate tone (pixel art)
    look: bytes  # the picture in 16x16 (the R, the G, and the B), to find similar ones


@dataclass(frozen=True)
class ImageInfo:
    """Format and size of a picture."""

    format: str
    width: int
    height: int


def _binary() -> str:
    from emupipeline.tools.locate import binary_path, missing_tool

    path = binary_path("magick")
    if path is None:
        # The same message as a step that checks at the start (D13): reason and installation.
        raise ImagingError(str(missing_tool("imagemagick")))
    return path


def _limits() -> ImagingLimits:
    """The limits of the run in progress (a save in the middle does not change what it uses)."""
    from emupipeline.core.run_context import run_config

    return run_config().schema.imaging.limits


def _limits_env(parallel: bool) -> dict[str, str]:
    limits = _limits()
    env = {
        "MAGICK_CONFIGURE_PATH": str(POLICY_DIR),
        "MAGICK_MEMORY_LIMIT": limits.memory,
        "MAGICK_MAP_LIMIT": limits.map,
        "MAGICK_DISK_LIMIT": limits.disk,
        "MAGICK_TIME_LIMIT": str(limits.time),  # 0 = no limit ("unlimited" stops immediately)
        "MAGICK_WIDTH_LIMIT": str(limits.width),
        "MAGICK_HEIGHT_LIMIT": str(limits.height),
        "MAGICK_AREA_LIMIT": limits.area,
    }
    if parallel:
        env["MAGICK_THREAD_LIMIT"] = "1"
    return env


def run_magick(
    args: Sequence[str], *, parallel: bool = False, text: bool = True
) -> subprocess.CompletedProcess[Any]:
    """Run `magick <args>` with the policy and the limits of the project."""
    limit = _limits().time
    return run_program(
        [_binary(), *args],
        timeout=limit + GRACE_S if limit else None,
        env=_limits_env(parallel),
        text=text,
    )


def file_arg(path: Path, *, fmt: str | None = None) -> str:
    """
    Absolute path for `magick`; with `fmt`, the format is explicit (webp:/x).

    Refuse `%` in the path: magick would expand it (use `_SafeNames`).
    """
    if not path.is_absolute():
        raise ValueError(f"a picture path must be absolute: {path}")
    if "%" in str(path):
        raise ValueError(f"a path with % cannot go to magick: {path}")
    return f"{fmt}:{path}" if fmt else str(path)


class _SafeNames:
    """
    Names without `%` for magick (it expands `%d`, `%o`, `%x` in names).

    `src(p)`: a hard link to `p` (a copy, if the link is not possible) in a temporary folder of its
    own. `dest(p)`: a name in the same folder; at the end without an error, the written file goes to
    `p`. A path without `%` passes as it is. The temporary folder is removed at the end, with or
    without an error.
    """

    def __init__(self) -> None:
        self._tmp: tempfile.TemporaryDirectory[str] | None = None
        self._outputs: list[tuple[Path, Path]] = []
        self._count = 0

    def __enter__(self) -> _SafeNames:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if exc_type is None:
                for staged, final in self._outputs:
                    try:
                        shutil.move(staged, final)
                    except OSError as err:
                        raise ImagingError(f"cannot write {final}: {err}") from None
        finally:
            if self._tmp is not None:
                self._tmp.cleanup()

    def _private(self, path: Path) -> Path:
        """A new name, without `%`, in the temporary folder (made the first time)."""
        if self._tmp is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="emupipeline-magick-")
        if "%" in self._tmp.name:
            raise ImagingError(
                f"the temporary folder {self._tmp.name} has a %: magick does not read names "
                f"with % ({path.name}); select a different folder in TMPDIR"
            )
        self._count += 1
        return Path(self._tmp.name) / f"{self._count}{path.suffix.replace('%', '')}"

    def src(self, path: Path) -> Path:
        """Path that magick can read, with the contents of `path`."""
        if "%" not in str(path):
            return path
        safe = self._private(path)
        try:
            # os.link does not follow a symbolic link on Linux: a relative link (the step
            # organize_images makes them) would be broken, or would point to a different file, here.
            os.link(path.resolve(), safe)
        except OSError:
            try:
                shutil.copyfile(path, safe)
            except OSError as err:
                raise ImagingError(
                    "magick does not read a name with %, and it was not possible to link or "
                    f"copy {path}: {err}"
                ) from None
        return safe

    def dest(self, path: Path) -> Path:
        """Path where magick writes; it goes to `path` at the end without an error."""
        if "%" not in str(path):
            return path
        safe = self._private(path)
        self._outputs.append((safe, path))
        return safe


def _error(result: subprocess.CompletedProcess[str]) -> str:
    text = " ".join((result.stderr or "").split()) or " ".join((result.stdout or "").split())
    return text[-300:] or f"magick stopped with code {result.returncode}"


# same_picture: accepted difference (0 to 1) = this part of the variation of the original, with a
# minimum.
_SAME_SHARE = 0.6
_SAME_FLOOR = 0.05

_SAMPLE_SIDE = 512  # the measures of the triage use this size (pixels of the side)
_FEW_COLORS = 4096  # up to here, it examines the edges (limit of pixel_art_max_colors)


def identify(path: Path, *, parallel: bool = False) -> ImageInfo:
    """Format, width, and height (first frame), only from the header of the file."""
    with _SafeNames() as names:
        return _identify(file_arg(names.src(path)), parallel=parallel)


def _identify(arg: str, *, parallel: bool) -> ImageInfo:
    """`identify` with the file already as an argument of magick."""
    result = run_magick(
        ["identify", "-ping", "-format", "%m %w %h\n", f"{arg}[0]"], parallel=parallel
    )
    if result.returncode != 0:
        raise ImagingError(_error(result))
    fmt, width, height = result.stdout.split()[:3]
    return ImageInfo(fmt, int(width), int(height))


def decode_check(path: Path, *, parallel: bool = False) -> Result:
    """
    Decode the full picture; any warning is also a failure.

    Finds a cut or damaged file, which the header alone does not show. Without ImageMagick, the
    result is Failed (never "approved without a check").
    """
    try:
        with _SafeNames() as names:
            result = run_magick(
                [
                    "-regard-warnings",
                    file_arg(names.src(path)),
                    "-format",
                    "%m %w %h\n",
                    "-write",
                    "info:-",
                    "null:",
                ],
                parallel=parallel,
            )
    except ImagingError as exc:
        return Failed(str(exc))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Failed(f"magick did not run: {exc}")
    # A warning is also a failure: a cut JPEG gives only a warning and ends with 0, also with
    # -regard-warnings (ImageMagick 7.1.2).
    if result.returncode != 0 or (result.stderr or "").strip():
        return Failed(f"the picture is not valid: {_error(result)}")
    fmt, width, height = (result.stdout.split() + ["?", "?", "?"])[:3]
    return Verified(f"{fmt} {width}x{height}")


def is_animated(path: Path) -> bool:
    """
    Does the picture have more than one frame (GIF, animated WebP, APNG)?

    From the contents, not from the extension. The steps write one picture only: an animation would
    become its first frame, thus they leave it as it is.
    """
    with path.open("rb") as fh:
        head = fh.read(65536)  # pragma: no mutate — 1 more byte is equal: only the start counts
    if head.startswith(b"\x89PNG"):  # APNG: the acTL comes before the data; magick does not read it
        return b"acTL" in head.partition(b"IDAT")[0]
    if head[:4] == b"RIFF" and head[8:16] == b"WEBPVP8X":
        return bool(head[20] & 0x02)
    if not head.startswith(b"GIF8"):
        return False
    with _SafeNames() as names:
        args = ["identify", "-ping", "-format", "%n\n", file_arg(names.src(path))]
        result = _checked(args, parallel=True)
    return int(result.stdout.split()[0]) > 1


def _source(names: _SafeNames, path: Path, *, parallel: bool) -> list[str]:
    """
    The picture as a person sees it: rotated as the rotation mark (EXIF) tells, and in sRGB.

    The programs that read the output (ES-DE, upscayl-bin) ignore the mark, and `-strip` deleted it:
    the photo was on its side. CMYK (a JPEG for print) is written without its profile, which is not
    valid in RGB.
    """
    first = file_arg(names.src(path)) + "[0]"
    args = [first, "-auto-orient"]
    if _is_jpeg(path):  # of the formats that are read, only JPEG has CMYK
        ask = ["identify", "-ping", "-format", "%[colorspace]\n", first]
        if "CMYK" in _checked(ask, parallel=parallel).stdout:
            args += ["+profile", "icc", "-colorspace", "sRGB"]
    return args


def _is_jpeg(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(2) == b"\xff\xd8"
    except OSError:
        return False  # magick tells what is incorrect in the file


def same_picture(src: Path, out: Path, *, scale: int | None, parallel: bool = True) -> Result:
    """
    Is `out` the picture `src` enlarged `scale` times? Compares the size and the drawing.
    With `scale` None, only the drawing (the size can be any).

    A defective GPU (or one without memory) writes a black or damaged picture, which decodes without
    an error. The two are made smaller to the same size. The error between them must be much smaller
    than the variation of the original (an output of one color has this error or more).
    """
    if scale is not None:
        before, after = identify(src, parallel=parallel), identify(out, parallel=parallel)
        want = (before.width * scale, before.height * scale)
        if (after.width, after.height) != want:
            return Failed(
                f"the result is {after.width}x{after.height}; the correct size is "
                f"{want[0]}x{want[1]}"
            )
    view = ["-background", "#808080", "-alpha", "remove", "-alpha", "off"]
    view += ["-colorspace", "sRGB", "-resize", "128x128!"]
    with _SafeNames() as names:
        a, b = file_arg(names.src(src)) + "[0]", file_arg(names.src(out)) + "[0]"
        spread = _checked(
            [a, *view, "-format", "%[fx:standard_deviation]", "info:"], parallel=parallel
        )
        diff = _checked(
            ["(", a, *view, ")", "(", b, *view, ")", "-metric", "RMSE", "-compare",
             "-format", "%[distortion]", "info:"], parallel=parallel,
        )  # fmt: skip
    error, limit = float(diff.stdout), max(_SAME_FLOOR, _SAME_SHARE * float(spread.stdout))
    if error > limit:
        return Failed(
            f"the output does not look like the same picture (difference {error:.2f}; the "
            f"limit is {limit:.2f})"
        )
    return Verified(f"same picture (difference {error:.3f})")


def _checked(args: Sequence[str], *, parallel: bool) -> subprocess.CompletedProcess[str]:
    """Run magick; any failure (code, time, program) becomes an ImagingError."""
    try:
        result = run_magick(args, parallel=parallel)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ImagingError(f"magick did not run: {exc}") from None
    if result.returncode != 0:
        raise ImagingError(_error(result))
    return result


WEBP_MAX_SIDE = 16383  # the format cannot contain more than this


def max_side(fmt: str) -> int:
    """The longest side, in pixels, that a picture written as `fmt` can have."""
    limits = _limits()
    most = min(limits.width, limits.height)
    return min(most, WEBP_MAX_SIDE) if fmt == "webp" else most


# Color with a sharp edge (red letter on a dark background), for ~2% more space.
_SHARP = ("-define", "webp:use-sharp-yuv=true")
_TRY_LOSSLESS = 0.35  # WebP larger than this part of the original: the art has flat colors


def to_webp(src: Path, dest: Path, *, quality: int, parallel: bool = False) -> None:
    """
    Convert `src` to WebP in `dest` (explicit format, any extension).

    The transparency is kept (WebP has an alpha channel): a logo stays without a background. Art
    with flat colors stays lossless when this gives the smaller file.
    """
    with _SafeNames() as names:
        source = _source(names, src, parallel=parallel)
        _checked(
            [
                *source,
                "-quality",
                str(int(quality)),
                *_SHARP,
                "-define",
                "webp:method=4",
                file_arg(names.dest(dest), fmt="webp"),
            ],
            parallel=parallel,
        )
        if _is_jpeg(src) or not dest.exists():
            return
        lossy = dest.stat().st_size
        if lossy <= _TRY_LOSSLESS * src.stat().st_size:
            return
        with tempfile.TemporaryDirectory() as folder:
            whole = Path(folder) / "o"  # pragma: no mutate — name of a temporary file
            lossless = ["-define", "webp:lossless=true", file_arg(whole, fmt="webp")]
            _checked([*source, *lossless], parallel=parallel)
            if whole.stat().st_size < lossy:
                shutil.copyfile(whole, dest)


def resize(
    src: Path, dest: Path, geometry: str, *, fmt: str = "png", parallel: bool = False
) -> None:
    """Write the first frame of `src` to `dest` (format `fmt`) in the size `geometry`."""
    with _SafeNames() as names:
        args = [file_arg(names.src(src)) + "[0]", "-resize", geometry]
        _checked([*args, file_arg(names.dest(dest), fmt=fmt)], parallel=parallel)


def rmse(a: Path, b: Path) -> float:
    """
    Normalized root mean square error (0 = equal, 1 = opposite) between two pictures.

    `magick compare` ends with 1 when the pictures are different; only 2 is an error.
    """
    with _SafeNames() as names:
        args = ["compare", "-metric", "RMSE", file_arg(names.src(a)), file_arg(names.src(b))]
        result = run_magick([*args, "null:"])
    match = re.search(r"\(([0-9.eE+-]+)\)", result.stderr)
    if result.returncode > 1 or match is None:
        raise ImagingError(_error(result))
    return float(match.group(1))


def measure(path: Path, *, parallel: bool = False) -> ImageStats:
    """
    Measures for the triage, with one read of the picture (upright, on gray where it is
    transparent).

    - Colors: from a sample of up to 512 px (exact for a picture up to this size).
    - Sharpness: how much the picture (gray, up to 512 px) changes with a light blur (0x1), divided
      by how much it changes with a stronger blur (0x2). It does not depend on the contrast: a sharp
      dark cover and a sharp light cover give the same value.
    """
    with _SafeNames() as names:
        return _measure(file_arg(names.src(path)) + "[0]", parallel=parallel)


_LOOK_SIDE = 16
_LOOK_BYTES = _LOOK_SIDE * _LOOK_SIDE * 3
# After the picture is smaller: on the full picture, this was half of the time of the triage.
_OPAQUE = ("-background", "#808080", "-alpha", "remove", "-alpha", "off",
           "-colorspace", "sRGB")  # fmt: skip


def _changed_by_blur(sigma: int) -> list[str]:
    """Write how much the last picture of the list changes with a blur (and leave the list the
    same)."""
    return ["(", "+clone", "(", "+clone", "-blur", f"0x{sigma}", ")", "-metric", "RMSE",
            "-compare", "-format", "%[distortion] ", "-write", "info:-", "+delete", ")"]  # fmt: skip


def _measure(first: str, *, parallel: bool) -> ImageStats:
    """The call of `measure`: the measures as text and, at the end, the 16x16 pixels."""
    small = f"{_SAMPLE_SIDE}x{_SAMPLE_SIDE}>"
    r = run_magick(
        [first, "-auto-orient", "-format", "%m %w %h ", "-write", "info:-",
         "(", "+clone", "-sample", small, *_OPAQUE, "-format", "%k ", "-write", "info:-",
         "+delete", ")",
         "-resize", small, *_OPAQUE,
         "(", "+clone", "-colorspace", "gray", "-format",
         "%[fx:standard_deviation] %[fx:maxima-minima] ", "-write", "info:-",
         *_changed_by_blur(1), *_changed_by_blur(2), "+delete", ")",
         "-resize", f"{_LOOK_SIDE}x{_LOOK_SIDE}!", "-channel", "RGB", "-separate",
         "-append", "-depth", "8", "gray:-"],
        parallel=parallel,
        text=False,
    )  # fmt: skip
    out = bytes(r.stdout)
    fields = out[:-_LOOK_BYTES].split()
    if r.returncode != 0 or len(fields) != 8:
        err = bytes(r.stderr).decode(errors="replace").strip()[-200:]
        raise ImagingError(err or "magick did not give the size")
    fmt, w, h, k = fields[0].decode(), int(fields[1]), int(fields[2]), int(fields[3])
    spread, contrast, fine, coarse = map(float, fields[4:])
    hard = k <= _FEW_COLORS and _hard_edges(first, w, h, parallel=parallel)
    sharpness = fine / coarse if coarse else 0.0
    return ImageStats(fmt, w, h, k, spread, contrast, sharpness, hard, out[-_LOOK_BYTES:])


_ROWS = 128  # lines of the picture that are read to see the edges
_EDGE = 32  # difference of brightness (of 255) that counts as an edge
_NATIVE_SIDE = 1024  # above this, no console could draw it: pixel art only if it was enlarged
_SOFT_EDGES = (
    0.4  # edges with an intermediate tone: pixel art measures up to 0.16; a cover, 0.45 or more
)
_SOFT_LINES = (
    0.25  # the same, between two smooth areas (the soft edge of a logo): up to 0.19 × 0.40
)
_BUSY = 0.015  # changes of color for each pixel of the line: pixel art measures 0.02 or more
_GRADIENT = 0.05  # changes of up to 3 levels: pixel art measures up to 0.02


def _hard_edges(first: str, width: int, height: int, *, parallel: bool) -> bool:
    """
    Do the colors change at once, as in pixel art?

    Few colors are not sufficient: a gray photo has 256 at most, and a PNG reduced to 256 colors
    also. In these, the edge goes through an intermediate tone.
    """
    rows = min(height, _ROWS)
    r = run_magick(
        [first, "-auto-orient", "-sample", f"{width}x{rows}!", *_OPAQUE, "-colorspace", "gray", "-depth", "8",
         "gray:-"],
        parallel=parallel,
        text=False,
    )  # fmt: skip
    px = bytes(r.stdout)
    if r.returncode != 0 or len(px) != width * rows:
        raise ImagingError(bytes(r.stderr).decode(errors="replace").strip()[-200:])
    return _hard_lines([px[y * width : (y + 1) * width] for y in range(rows)])


def _hard_lines(lines: list[bytes]) -> bool:
    """`_hard_edges` from the gray lines."""
    width = len(lines[0])
    block = changes = slight = 0
    for line in lines:
        for x, (a, b) in enumerate(itertools.pairwise(line), 1):
            if a != b:
                block = math.gcd(block, x)
                changes += 1
                slight += abs(a - b) <= 3
        if block == 1 and width > _NATIVE_SIDE:
            return False
    if changes * block < _BUSY * width * len(lines):  # some rectangles are not a drawing
        return False
    if block > 1:  # each pixel became a block: pixel art enlarged by an integer
        return True
    return slight <= _GRADIENT * changes and _few_half_tones(lines)


def _few_half_tones(lines: list[bytes]) -> bool:
    """Do almost all edges go from one color to the other without an intermediate tone in the middle
    pixel?"""
    edges = soft = flat = soft_flat = 0
    for line in lines:
        five = zip(line, line[1:], line[2:], line[3:], line[4:], strict=False)  # pragma: no mutate — without strict it is equal  # fmt: skip
        for v, a, b, c, d in five:
            if abs(a - c) < _EDGE:
                continue
            middle = min(a, c) + 4 <= b <= max(a, c) - 4
            edges += 1
            soft += middle
            if v == a and c == d:
                flat += 1
                soft_flat += middle
    return soft <= _SOFT_EDGES * edges and soft_flat <= _SOFT_LINES * flat


@functools.lru_cache(maxsize=1)
def version() -> str:
    """Version of ImageMagick (key of the cache of the triage)."""
    r = run_magick(["-version"])
    match = re.search(r"ImageMagick (\S+)", r.stdout or "")
    return match.group(1) if match else "unknown"


# The `-strip` of magick also deletes the color profile, and the colors changed on the screen: the
# other metadata are removed, the profile stays.
_STRIP = ("+profile", "!icc,*", "+set", "comment")


def _output_args(fmt: str, *, lossless: bool) -> list[str]:
    """Quality of the WebP (`webp.quality`; without it magick used 75) and the background of a JPEG."""
    from emupipeline.core.run_context import run_config

    if fmt == "webp" and lossless:
        return ["-define", "webp:lossless=true"]
    if fmt == "webp":
        return ["-quality", str(run_config().schema.webp.quality), *_SHARP]
    if fmt in ("jpg", "jpeg"):  # it has no transparency: white in the place of black
        return ["-background", "white", "-alpha", "remove"]
    return []


def apply(
    src: Path, dest: Path, chain: Chain, *, fmt: str, parallel: bool = False, lossless: bool = False
) -> None:
    """
    Write to `dest` (format `fmt`) the picture `src` with the operations of the validated preset.

    Lossless WebP with `lossless`, with a lossless source, or for enlarged pixel art (the usual
    compression blurs the edges). A picture that is already transparent loses no more color: the
    white that is left is a part of the drawing (a white logo went away fully).

    Raises:
        NothingLeftError: the preset would delete the full picture.
    """
    lossless = lossless or chain.has("nearest_scale") or _is_lossless_webp(src)
    with _SafeNames() as names:
        source, out = _source(names, src, parallel=parallel), names.dest(dest)
        cleared = chain.has("transparent") and _ask(source[0], "%[opaque]", parallel) == "False"
        chosen = chain.args(without="transparent" if cleared else None)
        steps = [a for arg in chosen for a in (_STRIP if arg == "-strip" else (arg,))]
        args = [*source, *steps, *_output_args(fmt, lossless=lossless)]
        target = file_arg(out, fmt=fmt)
        if not chain.has("trim", "transparent"):
            _checked([*args, target], parallel=parallel)
            return
        # Write and, in the same read, tell the size and the largest opacity that are left.
        told = ["-write", target, "-alpha", "extract", "-format", "%w %h %[max]\n", "info:"]
        left = _checked([*args, *told], parallel=parallel).stdout.split()
        if left[:2] == ["1", "1"] or left[2:] == ["0"]:
            raise NothingLeftError(
                "the preset would erase the full picture (it has one color only)"
            )


_FITTING = {"trim", "transparent", "resize", "srgb", "strip"}  # what is_ready can check


def is_ready(path: Path, chain: Chain, *, parallel: bool) -> bool:
    """
    Is the picture already what this size preset would make of it (a new write would only lose
    quality)?

    Only for presets that fit a picture in a frame (`resize` that makes it smaller, with a margin
    cut, transparent background, and sRGB). With any other operation the answer is no.
    """
    values = {name: dict(params) for name, params in chain.steps}
    if "resize" not in values or not _FITTING.issuperset(values):
        return False
    box = values["resize"]
    with _SafeNames() as names:
        arg = file_arg(names.src(path)) + "[0]"
        ask = ["identify", "-ping", "-format", "%w %h %[orientation] %[colorspace]\n", arg]
        width, height, turn, space = _checked(ask, parallel=parallel).stdout.split()
        fits = (
            box["fit"] == "inside" and int(width) <= box["width"] and int(height) <= box["height"]
        )
        if not fits or turn not in ("TopLeft", "Undefined") or space not in ("sRGB", "Gray"):
            return False
        if "transparent" in values and _ask(arg, "%[opaque]", parallel) != "False":
            return False
        if "trim" not in values:
            return True
        seen = [arg, "-fuzz", f"{values['trim']['fuzz']:g}%", "-format", "%@\n", "info:"]
        kept = str(_checked(seen, parallel=parallel).stdout).strip()
    return kept == f"{width}x{height}+0+0"


def _ask(arg: str, what: str, parallel: bool) -> str:
    """A property of the picture, from a read of its pixels."""
    args = ["identify", "-format", f"{what}\n", arg]
    return str(_checked(args, parallel=parallel).stdout).strip()


def _is_lossless_webp(path: Path) -> bool:
    """Is the frame of the WebP lossless (VP8L)? It goes through the blocks of the file."""
    try:
        with path.open("rb") as fh:
            head = fh.read(12)
            if not (head.startswith(b"RIFF") and head.endswith(b"WEBP")):
                return False
            while len(block := fh.read(8)) == 8:
                if block.startswith(b"VP8L"):
                    return True
                size = int.from_bytes(block[4:], "little")
                fh.seek(size + size % 2, 1)
    except OSError:
        pass  # magick tells what is incorrect in the file
    return False
