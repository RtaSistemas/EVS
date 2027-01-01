"""
Check of the contents before an original is discarded (EVS-WO-001, T3; decision D2).

Each function really reads the file and returns `Verified` or `Failed(reason)`. The size or the exit
code 0 are not sufficient: a cut file passes the two.

| Format         | How                                                             |
|----------------|-----------------------------------------------------------------|
| PNG/JPEG/WebP  | ImageMagick decodes all of it, warning = error (`core.imaging`) |
| Video          | `ffprobe`: a video stream; the number of video/audio/subtitle streams and the duration (± 1 s) equal to the source |
| CHD            | `chdman verify -i`                                              |
| RVZ            | `dolphin-tool verify -a sha1`: the same disc as the source      |
| CSO/ZSO        | `basic`: CISO/ZISO header; `full`: decompresses and compares the SHA-256 |

It never raises an exception: any problem becomes `Failed`.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from emupipeline.core import limits
from emupipeline.core.exec import run as run_program
from emupipeline.core.hashing import file_digest, file_sha256
from emupipeline.tools.locate import binary_or_name

DURATION_TOLERANCE_S = 1.0


@dataclass(frozen=True)
class Verified:
    """The file passed the check."""

    detail: str = ""

    def __str__(self) -> str:
        return self.detail  # goes into the messages for the user

    def __bool__(self) -> bool:
        return True


@dataclass(frozen=True)
class Failed:
    """The file did not pass; `reason` tells why."""

    reason: str

    def __str__(self) -> str:
        return self.reason  # goes into the messages for the user

    def __bool__(self) -> bool:
        return False


Result = Verified | Failed


def _run(cmd: list[str], timeout: float | None) -> subprocess.CompletedProcess[str]:
    return run_program(cmd, timeout=timeout)


def _tail(text: str, n: int = 200) -> str:
    return " ".join(text.split())[-n:]


# ---------------------------------------------------------------------------
# Pictures
# ---------------------------------------------------------------------------


def image(path: Path) -> Result:
    """Decode the full picture with ImageMagick (core.imaging.decode_check)."""
    from emupipeline.core.imaging import decode_check

    return decode_check(path)


# ---------------------------------------------------------------------------
# Video
# ---------------------------------------------------------------------------


def _duration(path: Path) -> float | None:
    r = _run(
        [
            binary_or_name("ffprobe"),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        timeout=120,
    )
    if r.returncode != 0:
        raise RuntimeError(_tail(r.stderr) or f"ffprobe stopped with {r.returncode}")
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None  # "N/A": the container does not tell the duration


# Types of stream that the output must keep, one by one (not attachments and data: MP4 cannot
# contain them, and the step optimize_videos does not map them).
STREAM_TYPES = ("video", "audio", "subtitle")


def _stream_counts(path: Path) -> dict[str, int]:
    """How many streams of each type of STREAM_TYPES the file has."""
    r = _run(
        [
            binary_or_name("ffprobe"),
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        timeout=120,
    )
    if r.returncode != 0:
        raise RuntimeError(_tail(r.stderr) or f"ffprobe stopped with {r.returncode}")
    types = r.stdout.split()
    return {kind: types.count(kind) for kind in STREAM_TYPES}


def _stream_mismatch(path: Path, source: Path | None) -> str | None:
    """Reason for a failure from the streams (no video; number different from the source)."""
    streams = _stream_counts(path)
    if not streams["video"]:
        return "ffprobe did not find a video stream"
    if source is not None:
        expected = _stream_counts(source)
        for kind in STREAM_TYPES:
            if streams[kind] != expected[kind]:
                return f"{streams[kind]} {kind} stream(s); the source has {expected[kind]}"
    return None


def video(path: Path, source: Path | None = None) -> Result:
    """
    Readable video, with a video stream. With the source: the same numbers of video, audio, and
    subtitle streams (a lost audio or subtitle track is a failure) and the same duration.
    """
    try:
        mismatch = _stream_mismatch(path, source)
        if mismatch is not None:
            return Failed(mismatch)
        new = _duration(path)
        old = _duration(source) if source is not None else None
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return Failed(f"ffprobe failed: {exc}")
    if old is None:
        return Verified("no duration in the source; there is a video stream")
    if new is None:
        return Failed("the output does not give its duration")
    if abs(new - old) > DURATION_TOLERANCE_S:
        return Failed(f"duration {new:.1f} s; the source has {old:.1f} s")
    return Verified(f"duration {new:.1f} s")


# ---------------------------------------------------------------------------
# Disc images
# ---------------------------------------------------------------------------


def _limit() -> int:
    """compress.timeout_min of the run in progress (minutes; 0 = no limit)."""
    from emupipeline.core.run_context import run_config

    return run_config().schema.compress.timeout_min


def _too_long() -> str:
    return limits.exceeded(_limit(), "compress.timeout_min")


def _tool_verify(tool: str, path: Path) -> Result:
    try:
        r = _run([binary_or_name(tool), "verify", "-i", str(path)], limits.seconds(_limit()))
    except subprocess.TimeoutExpired:
        return Failed(f"{tool} verify: {_too_long()}")
    except (OSError, subprocess.SubprocessError) as exc:
        return Failed(f"{tool} verify did not run: {exc}")
    if r.returncode != 0:
        output = f"{r.stderr}\n{r.stdout}"  # separate: the last word does not join the first one
        return Failed(f"{tool} verify: {_tail(output) or r.returncode}")
    return Verified(f"{tool} verify ok")


def chd(path: Path, source: Path | None = None) -> Result:
    """
    `chdman verify` (checks the hashes recorded in the CHD itself).

    With the source ISO and a DVD CHD, it also proves that it is the same disc: the SHA-1 of the
    data is the one of the ISO. A CD CHD has nothing to compare (the sector is kept in a different
    format).
    """
    checked = _tool_verify("chdman", path)
    if not checked or source is None or source.suffix.lower() != ".iso":
        return checked
    return _same_dvd(path, source, checked)


def _same_dvd(path: Path, source: Path, checked: Result) -> Result:
    """Is the SHA-1 of the data of a DVD CHD the one of the ISO? `checked` if the CHD is of a CD."""
    try:
        r = _run([binary_or_name("chdman"), "info", "-i", str(path)], limits.seconds(_limit()))
        digest = re.search(r"^Data SHA1:\s+([0-9a-f]{40})", r.stdout, re.MULTILINE)
        if r.returncode != 0 or digest is None:
            return Failed("chdman info did not give the SHA-1 of the disc")
        if "Tag='DVD" not in r.stdout:
            return checked
        ours = file_digest(source, "sha1")  # pragma: no mutate — "SHA1" is the same
        if ours != digest[1]:
            return Failed("the disc in the CHD is different from the source")
    except subprocess.TimeoutExpired:
        return Failed(f"chdman info: {_too_long()}")
    except (OSError, subprocess.SubprocessError) as exc:
        return Failed(f"cannot compare with the source: {exc}")
    return Verified("same disc as the source (SHA-1)")


def dolphin_user_dir() -> tempfile.TemporaryDirectory[str]:
    """
    User folder of dolphin-tool (`-u`), for one call only.

    Without it, it makes files in the folder of the Dolphin emulator of the user.
    """
    return tempfile.TemporaryDirectory(prefix="emupipeline-dolphin-")


def _disc_sha1(path: Path) -> str:
    """
    SHA-1 of the full disc in `path` (ISO, GCZ, WBFS, RVZ), from dolphin-tool.

    Raises:
        RuntimeError: it did not read the file.
    """
    with dolphin_user_dir() as user:
        r = _run(
            [binary_or_name("dolphin-tool"), "verify", "-i", str(path), "-a", "sha1", "-u", user],
            limits.seconds(_limit()),
        )
    digest = r.stdout.strip()
    if re.fullmatch("[0-9a-f]{40}", digest):
        return digest  # also if it crashes at its end: the comparison decides
    if r.returncode != 0:
        raise RuntimeError(_tail(f"{r.stderr}\n{r.stdout}") or str(r.returncode))
    raise RuntimeError("did not give the SHA-1")


def rvz(path: Path, source: Path | None = None) -> Result:
    """
    The disc in the RVZ is the same as the source (SHA-1 of the contents, calculated by
    dolphin-tool).

    The exit code is not usable: `dolphin-tool verify` ends with 0 also for an RVZ that is damaged
    in the middle.
    """
    if source is None:
        return Failed("the check of an RVZ needs the source file")
    digests = []
    for file in (path, source):
        try:
            digests.append(_disc_sha1(file))
        except subprocess.TimeoutExpired:
            return Failed(f"dolphin-tool verify: {_too_long()}")
        except RuntimeError as exc:
            return Failed(f"dolphin-tool verify of {file.name}: {exc}")
        except (OSError, subprocess.SubprocessError) as exc:
            return Failed(f"dolphin-tool verify did not run: {exc}")
    if digests[0] != digests[1]:
        return Failed("the disc in the RVZ is different from the source")
    return Verified("same disc as the source (SHA-1)")


def _same_when_decompressed(path: Path, source: Path) -> Result:
    """Decompress the CSO/ZSO to a temporary file next to it and compare the SHA-256 with the
    source."""
    with tempfile.TemporaryDirectory(prefix=".verify_", dir=path.parent) as tmp:
        raw = Path(tmp) / "raw.iso"
        try:
            r = _run(
                [binary_or_name("maxcso"), "--decompress", str(path), "-o", str(raw)],
                limits.seconds(_limit()),
            )
        except subprocess.TimeoutExpired:
            return Failed(f"maxcso: {_too_long()}")
        except (OSError, subprocess.SubprocessError) as exc:
            return Failed(f"maxcso did not run: {exc}")
        if r.returncode != 0 or not raw.exists():
            return Failed(f"maxcso --decompress: {_tail(r.stderr) or r.returncode}")
        if file_sha256(raw) != file_sha256(source):
            return Failed("the decompressed contents are different from the source")
    return Verified("decompressed = source (SHA-256)")


def cso(path: Path, source: Path | None = None, *, level: str = "basic") -> Result:  # noqa: PLR0911 — long function that existed; a split needs tests for each branch (pending)
    """
    CSO/ZSO. `basic`: header and size. `full`: decompresses to a temporary file and compares the
    SHA-256 with the source.
    """
    try:
        with path.open("rb") as fh:
            magic = fh.read(4)
        size = path.stat().st_size
    except OSError as exc:
        return Failed(f"cannot read it: {exc}")
    if magic not in (b"CISO", b"ZISO"):
        return Failed(f"the header is not valid: {magic!r}")
    if size <= 24:
        return Failed("file with no data")
    if level == "basic":
        return Verified(f"header {magic.decode()}")
    if level != "full":
        return Failed(f"unknown check level: {level!r} (use basic or full)")
    if source is None:
        return Failed("the full check needs the source file")
    return _same_when_decompressed(path, source)


def disc_image(fmt: str, path: Path, source: Path | None = None, *, level: str = "basic") -> Result:
    """Select the check from the output format of the compression step."""
    if fmt == "chd":
        return chd(path, source)
    if fmt == "rvz":
        return rvz(path, source)
    if fmt in ("cso", "zso"):
        return cso(path, source, level=level)
    return Failed(f"there is no check for this format: {fmt}")


_TAIL = 64 * 1024  # where to search for the end of the picture (some programs write data after it)


def quick_problem(path: Path) -> str | None:
    """
    Why the file cannot be a complete picture (None: it looks like one).

    It reads only the start and the end: it finds an empty file, a web page saved as .png, and a cut
    download. Only the full read finds damage in the middle (`imaging.decode_check`).
    """
    try:
        with path.open("rb") as fh:
            head = fh.read(12)
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - _TAIL))  # pragma: no mutate — 1: the start is already in head
            tail = fh.read()
    except OSError as exc:
        return f"cannot read it: {exc}"
    if not head:
        return "empty"
    if head.startswith(b"\x89PNG"):
        whole = b"IEND" in tail
    elif head.startswith(b"\xff\xd8\xff"):
        whole = b"\xff\xd9" in tail
    elif head.startswith(b"RIFF") and head.endswith(b"WEBP"):
        whole = size >= int.from_bytes(head[4:8], "little") + 8
    else:
        whole = True
        if not head.startswith((b"GIF8", b"BM")) and head[4:8] != b"ftyp":
            return "not a picture"
    return None if whole else "cut"
