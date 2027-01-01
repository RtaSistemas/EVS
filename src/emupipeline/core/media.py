"""What a video file contains, from `ffprobe`: the tracks and the duration (read only)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from emupipeline.core.exec import run as run_program
from emupipeline.tools.locate import binary_or_name

if TYPE_CHECKING:
    from pathlib import Path

_TIMEOUT_S = 120


@dataclass(frozen=True)
class Stream:
    """A track of the file."""

    kind: str  # video, audio, subtitle, attachment, data
    codec: str
    tag: str = ""
    width: int = 0
    height: int = 0
    is_cover: bool = False  # cover in the file: a picture, not a video
    filename: str = ""  # name of an attachment (font of a subtitle)


@dataclass(frozen=True)
class Media:
    """The tracks, in the sequence of the file, and the duration that the header tells."""

    streams: tuple[Stream, ...]
    duration: float | None = None

    def of(self, kind: str) -> list[Stream]:
        """The tracks of one type, in the sequence of the file."""
        return [s for s in self.streams if s.kind == kind]

    @property
    def video(self) -> Stream | None:
        """The first video track that is not the cover."""
        return next((s for s in self.of("video") if not s.is_cover), None)


def probe(path: Path) -> Media | None:
    """
    Read the header of `path`. None: ffprobe does not recognize the file (it is not media, or it is
    cut before the index).

    Raises:
        OSError, subprocess.SubprocessError: ffprobe did not run (the file can be good).
    """
    result = run_program(
        [
            binary_or_name("ffprobe"), "-v", "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,codec_tag_string,width,height"
            ":stream_disposition=attached_pic:stream_tags=filename",
            "-of", "json", str(path),
        ],
        timeout=_TIMEOUT_S,
    )  # fmt: skip
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return None
    streams = tuple(_stream(s) for s in data.get("streams", []))
    return Media(streams, _number(data.get("format", {}).get("duration")))


def _stream(raw: dict[str, Any]) -> Stream:
    return Stream(
        kind=raw.get("codec_type", ""),
        codec=raw.get("codec_name", ""),
        tag=raw.get("codec_tag_string", ""),
        width=int(raw.get("width", 0)),
        height=int(raw.get("height", 0)),
        is_cover=raw.get("disposition", {}).get("attached_pic") == 1,
        filename=raw.get("tags", {}).get("filename", ""),
    )


def last_frame(path: Path) -> float | None:
    """The time (s) of the last frame that is really in the file. It reads the full file."""
    result = run_program(
        [
            binary_or_name("ffprobe"), "-v", "error", "-select_streams", "v:0",
            "-show_entries", "packet=pts_time", "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        timeout=_TIMEOUT_S,
    )  # fmt: skip
    times = [t for line in result.stdout.split() if (t := _number(line)) is not None]
    return max(times, default=None)


def _number(text: object) -> float | None:
    """A number from ffprobe; "N/A" and empty are None."""
    try:
        return float(str(text))
    except ValueError:
        return None
