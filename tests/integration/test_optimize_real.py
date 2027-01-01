"""Step optimize_videos with the real ffmpeg: the difficult videos of an old library."""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from pathlib import Path

FFMPEG, FFPROBE = shutil.which("ffmpeg") or "", shutil.which("ffprobe") or ""
pytestmark = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg is not installed")

_PICTURE = ["-f", "lavfi", "-i", "testsrc2=size=160x120:rate=15:duration=2"]
_SOUND = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=22050:duration=2"]
_ALL = [".mp4", ".avi", ".mkv", ".mov", ".webm"]
_OLD = ["-c:v", "mpeg4", "-q:v", "2"]  # much larger than the H.265


def _ffmpeg(*args: str | Path) -> None:
    subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-y", *map(str, args)], check=True)


def _streams(path: Path) -> list[dict[str, Any]]:
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_streams", "-of", "json", str(path)],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    streams: list[dict[str, Any]] = json.loads(out)["streams"]
    return streams


@pytest.fixture
def videos(tmp_path: Path) -> Path:
    folder = tmp_path / "videos"
    folder.mkdir()
    return folder


def _run(videos: Path, config_factory: Any, **options: Any) -> dict[str, int]:
    config_factory(
        {
            "paths": {"videos": str(videos)},
            "videos": {"preset": "ultrafast", "extensions": _ALL, **options},
        }
    )
    from emupipeline.steps.step_optimize import VideoOptimizer

    step = VideoOptimizer()
    step.run()
    stats: dict[str, int] = step.get_stats()
    return stats


def test_an_odd_size_video(videos: Path, config_factory: Any) -> None:
    """Capture of 161x121: the encoder accepts only an even size."""
    _ffmpeg(*_PICTURE, "-vf", "scale=161:121", *_OLD, videos / "a.avi")
    assert _run(videos, config_factory).get("optimized") == 1
    (video,) = _streams(videos / "a.mp4")
    assert (video["width"], video["height"]) == (162, 122)


def test_the_embedded_cover_stays_a_cover(videos: Path, config_factory: Any) -> None:
    cover = videos.parent / "cover.jpg"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=90x121", "-frames:v", "1", cover)
    _ffmpeg(*_PICTURE, "-i", cover, "-map", "0", "-map", "1", *_OLD, "-c:v:1", "copy",
            "-disposition:v:1", "attached_pic", videos / "a.mp4")  # fmt: skip
    assert _run(videos, config_factory).get("optimized") == 1
    video, picture = _streams(videos / "a.mp4")
    assert video["codec_name"] == "hevc"
    assert picture["codec_name"] == "mjpeg" and picture["disposition"]["attached_pic"] == 1


@pytest.mark.parametrize(
    ("audio", "kept"), [("adpcm_ms", "aac"), ("pcm_s16le", "aac"), ("libmp3lame", "mp3")]
)
def test_the_sound_fits_in_the_mp4(
    videos: Path, config_factory: Any, audio: str, kept: str
) -> None:
    _ffmpeg(*_PICTURE, *_SOUND, *_OLD, "-c:a", audio, videos / "a.avi")
    assert _run(videos, config_factory).get("optimized") == 1
    assert [s["codec_name"] for s in _streams(videos / "a.mp4")] == ["hevc", kept]


def test_bad_files_do_not_stop_the_good_ones(videos: Path, config_factory: Any) -> None:
    """Three damaged files stopped the batch, and a new run stopped at the same place."""
    good = videos / "z.avi"
    _ffmpeg(*_PICTURE, *_OLD, good)
    (videos / "a.mp4").write_bytes(b"")
    (videos / "b.mp4").write_text("<html>404</html>")
    _ffmpeg(*_SOUND, "-c:a", "aac", videos / "c.mp4")
    (videos / "d.avi").write_bytes(b"junk" * 99)
    for name in ("e.mkv", "f.mkv"):  # cut in the middle: the header tells 20 s
        _ffmpeg("-stream_loop", "9", "-i", good, *_OLD, videos / name)
        whole = (videos / name).read_bytes()
        (videos / name).write_bytes(whole[: len(whole) // 2] + name.encode())
    before = {p.name: p.read_bytes() for p in videos.iterdir() if p.name != "z.avi"}
    stats = _run(videos, config_factory)
    assert "error" not in stats
    assert (stats["optimized"], stats["skipped_bad_video"]) == (1, 6)
    after = {p.name: p.read_bytes() for p in videos.iterdir() if p.is_file() and p.stem != "z"}
    assert after == before


def test_without_smart_skip_a_result_is_not_encoded_again(
    videos: Path, config_factory: Any
) -> None:
    """With smart_skip=false, each run compressed its own result again: a loss without end."""
    _ffmpeg(*_PICTURE, *_OLD, videos / "a.avi")
    assert _run(videos, config_factory, smart_skip=False).get("optimized") == 1
    made = (videos / "a.mp4").read_bytes()
    stats = _run(videos, config_factory, smart_skip=False)
    assert stats.get("already_done") == 1 and "optimized" not in stats
    assert (videos / "a.mp4").read_bytes() == made


@pytest.mark.parametrize(("codec", "state"), [("libx265", "skipped_codec"), ("libx264", "done")])
def test_av1_is_already_better_than_h265(
    videos: Path, config_factory: Any, codec: str, state: str
) -> None:
    encoders = subprocess.run([FFMPEG, "-v", "error", "-encoders"], capture_output=True).stdout
    if b"libsvtav1" not in encoders:
        pytest.skip("this ffmpeg does not write AV1")
    _ffmpeg(*_PICTURE, "-c:v", "libsvtav1", "-preset", "12", "-crf", "5", videos / "a.webm")
    stats = _run(videos, config_factory, codec=codec)
    assert ("skipped_codec" in stats) is (state == "skipped_codec")
