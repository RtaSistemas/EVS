"""
Step optimize_videos — makes videos smaller with FFmpeg H.265/H.264.

Differences from v4:
  - atomic_write: a damaged file never replaces the original
  - smart_skip with ffprobe before any work
  - Control of CPU oversubscription: python_workers = global_threads // 2, to leave half of the
    cores for the ffmpeg processes
  - The original is removed SEPARATELY and AFTER a successful commit
  - Time limit for the process, with a kill of the group (no zombies)
  - ExecutionMode: dry_run and audit
"""

from __future__ import annotations

import re
import subprocess
import time
from typing import TYPE_CHECKING, Any

from emupipeline.core import done, limits, space, verify
from emupipeline.core.exec import STOP_SIGNALS, was_stopped
from emupipeline.core.exec import run as run_program
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.media import Media, last_frame, probe
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.progress import human_duration, size_change
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.tools.locate import binary_or_name

if TYPE_CHECKING:
    from pathlib import Path

# Selected codec → the ones that the smart-skip leaves as they are (names of ffprobe). AV1 is more
# efficient than H.265: to encode it again would only lose quality.
_CODEC_NAMES: dict[str, set[str]] = {
    "libx265": {"hevc", "h265", "av1"},
    "libx264": {"h264", "avc"},
}

# Audio that MP4 can contain and the players play: copied. All other types (PCM, ADPCM, WMA…) become
# AAC.
_MP4_AUDIO = {"aac", "mp3", "mp2", "ac3", "eac3", "dts", "opus", "vorbis", "flac", "alac"}

# Name that the user sees
_CODEC_PRETTY: dict[str, str] = {"libx265": "H.265", "libx264": "H.264"}


@register
class VideoOptimizer(BaseProcessor):
    meta = StepMeta(
        id="optimize_videos",
        label="Optimize videos (H.265)",
        group="Videos & Metadata",
        description="Encodes videos to H.265/H.264 and skips the videos that are ready.",
        pipeline_order=80,
        destructive=True,
        needs=("paths.videos",),
    )

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("VideoOptimizer", mode=mode, audit=audit)

        vid = self.config.get("videos")
        self.codec = getattr(vid, "codec", "libx265")
        self.crf = getattr(vid, "crf", 28)
        self.preset = getattr(vid, "preset", "fast")
        self.smart_skip = getattr(vid, "smart_skip", True)
        self._limit = int(getattr(vid, "timeout_min", 0))
        self.skip_hints["skipped_codec"] = "to encode them also: videos.smart_skip=false"
        self._extensions: set[str] = set(
            getattr(vid, "extensions", [".mp4", ".avi", ".mkv", ".mov", ".webm"])
        )
        self._good_codecs = _CODEC_NAMES.get(self.codec, set())
        pretty = _CODEC_PRETTY.get(self.codec, self.codec)
        better = " or AV1" if "av1" in self._good_codecs else ""
        self.stat_labels.update(
            {
                "skipped_codec": f"skipped — already in {pretty}{better}",
                "already_done": "encoded with these options already",
                "optimized": f"encoded to {pretty}",
            }
        )

        global_threads = self.threads
        self._python_workers = self._python_workers_formula(global_threads)
        self._ffmpeg_threads = str(max(1, global_threads // self._python_workers))

    @staticmethod
    def _python_workers_formula(global_threads: int) -> int:
        """Half of the workers for Python; the other half is free for ffmpeg."""
        return max(1, global_threads // 2)

    def run(self, **kwargs: Any) -> None:
        if not self.require_tools():  # D13: without ffmpeg, stop here (each mode)
            return
        videos_dir = self._resolve_dir(
            self.config.get("paths", "videos"), "Folder of videos (paths.videos)"
        )
        if videos_dir is None:
            return
        files = self.scan(videos_dir, extensions=self._extensions)
        self.remove_leftovers(files, dests=[f.with_suffix(".mp4") for f in files])
        # intro.avi becomes intro.mp4: if there is a different intro.mp4, one of them is left out.
        files = self.unique_outputs(files, lambda p: p.with_suffix(".mp4"))
        self.announce_space(files)
        self.run_parallel(files, threads=self._python_workers)

    def process_file(self, file_path: Path) -> str:
        """Read the tracks of the video, decide, and only then encode it (or report, or simulate)."""
        try:
            media = None if file_path.stat().st_size == 0 else probe(file_path)
        except (OSError, subprocess.SubprocessError) as exc:  # the tool, not the file
            return self._failed(file_path, f"ffprobe did not run: {exc}")
        if media is None or media.video is None:
            return self._bad(file_path, _why_bad(file_path, media))
        current = media.video.codec

        # Smart-skip in each mode, thus simulate and audit count as the real run does.
        if self.smart_skip and current.lower() in self._good_codecs:
            self.note(detail=f"current codec: {current}")
            return "skipped_codec"
        if state := self._known(file_path):
            return state
        if left_out := _left_out(media):
            self.logger.warning(
                f"{file_path.name}: {left_out} cannot go into an MP4 and stay(s) only in the "
                "original."
            )
        return self._act(file_path, media)

    def _key(self, result: str) -> str:
        """Key of the record (core.done): the options that change the video, and its result."""
        options = {"codec": self.codec, "crf": self.crf, "preset": self.preset}
        return done.settings_key(options if result == "kept" else {**options, "result": result})

    def _known(self, file_path: Path) -> str:
        """What a previous run with these options already found about this video."""
        if self.already_done(file_path, self._key("kept")):  # does not use hours again
            self.note(detail="in a run before this one, the new file was larger")
            return "kept_smaller"
        if self.already_done(file_path, self._key("bad")):
            return self._bad(file_path, "cut (found in a run before this one)")
        if self.already_done(file_path, self._key("made")):
            return "already_done"
        return ""

    def _bad(self, file_path: Path, why: str) -> str:
        """The defect is of the file: skip it with the reason, and do not count it to stop the
        batch."""
        self.logger.warning(f"{file_path.name}: {why}; not changed.")
        self.note(detail=why)
        return "skipped_bad_video"

    def _failed(self, file_path: Path, why: str) -> str:
        self.logger.error(f"{file_path.name}: {why}")
        self.note(detail=why[:200])
        return "error"

    def _act(self, file_path: Path, media: Media) -> str:  # noqa: PLR0911 — one status for each result
        final_out = file_path.with_suffix(".mp4")
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="optimize_video",
                source=str(file_path),
                dest=str(final_out),
                reason=f"→ {self.codec} crf={self.crf}",
                would_delete=True,
            )

        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.debug(f"[DRY] Would encode: {file_path.name}")
            return "dry_run"

        try:
            before = file_path.stat().st_size
            start = time.monotonic()
            reason = f"encoded to {_CODEC_PRETTY.get(self.codec, self.codec)}"

            # In place (WO-005): the previous video (the same .mp4, or the .avi/.mkv) goes to
            # .emupipeline-original only after the new one passes the check. With the smart-skip,
            # the codec already tells that it was done: the output is not read for a record.
            made = None if self.smart_skip else self._key("made")
            self.replace_in_place(
                file_path, final_out, lambda tmp: self._write_new(file_path, media, tmp),
                reason=reason, done_key=made,
            )  # fmt: skip
            after = final_out.stat().st_size
            self._report_done(file_path, before, after, media, time.monotonic() - start)
            return "optimized"

        except _NotSmaller as exc:
            self.mark_done(file_path, self._key("kept"))
            self.logger.info(f"{file_path.name}: {exc}; the original was kept")
            self.note(detail=str(exc))
            return "kept_smaller"
        except _BadVideo as exc:
            self.mark_done(file_path, self._key("bad"))
            return self._bad(file_path, str(exc))
        except _Interrupted:
            # Ctrl+C (or SIGTERM) also gets to ffmpeg: it is not a defect of the file.
            self.logger.warning(f"{file_path.name}: interrupted (Ctrl+C); the original was kept")
            self.note(detail="interrupted")
            return "interrupted"
        except subprocess.TimeoutExpired:
            return self._failed(file_path, limits.exceeded(self._limit, "videos.timeout_min"))
        except (RuntimeError, space.NotEnoughSpace) as exc:
            return self._failed(file_path, str(exc))
        except Exception as exc:
            self.logger.error(f"Unexpected error in {file_path.name}: {exc}", exc_info=True)
            self.note(detail=f"{type(exc).__name__}: {exc}")
            return "error"

    def _write_new(self, file_path: Path, media: Media, tmp: Path) -> None:
        """Write the new video to `tmp` and check it; raise if it cannot replace the previous one."""
        before = file_path.stat().st_size
        self._run_ffmpeg(file_path, tmp, media)
        # ffmpeg can end with 0 and make an empty file. Without this check, a file of 0 bytes would
        # replace an .mp4.
        if tmp.stat().st_size == 0:
            raise RuntimeError("ffmpeg stopped without an error, but made an empty file")
        # D2: check the new video before it replaces anything.
        checked = verify.video(tmp, file_path)
        if not checked:
            if cut := self._cut_short(file_path, media):
                raise _BadVideo(cut)
            raise RuntimeError(f"the output did not pass the check: {checked}")

        if tmp.stat().st_size >= before:
            raise _NotSmaller(f"the new file would have {size_change(before, tmp.stat().st_size)}")

    def _report_done(
        self, src: Path, before: int, after: int, media: Media, seconds: float
    ) -> None:
        """One line in the log, and the sizes for the summary and the report."""
        was = media.video.codec if media.video else "?"
        detail = f"{was} → {_CODEC_PRETTY.get(self.codec, self.codec)}"
        sounds = sorted({a.codec for a in media.of("audio") if a.codec not in _MP4_AUDIO})
        if sounds:
            detail += f", audio {', '.join(sounds)} → AAC"
        self.note(before=before, after=after, detail=detail)
        self.logger.info(
            f"{src.name}: {size_change(before, after)} in {human_duration(seconds)} ({detail})"
        )

    def _cut_short(self, path: Path, media: Media) -> str:
        """Does the video end before the time that the header tells (half of a download or copy)?"""
        end = last_frame(path)
        if end is None or media.duration is None:
            return ""
        if media.duration - end <= verify.DURATION_TOLERANCE_S:
            return ""
        return f"cut: it has {end:.0f} s of {media.duration:.0f} s"

    def _run_ffmpeg(self, src: Path, tmp: Path, media: Media) -> None:
        cmd = [
            binary_or_name("ffmpeg"),
            "-y",
            "-i",
            str(src),
            # All the video, audio, and subtitle tracks (without -map, ffmpeg takes one of each and
            # the check fails). Attachments and data stay out: MP4 cannot contain them.
            "-map",
            "0:v",
            "-map",
            "0:a?",
            "-map",
            "0:s?",
            "-c:v",
            self.codec,
            "-crf",
            str(self.crf),
            "-preset",
            self.preset,
            "-threads",
            self._ffmpeg_threads,
            "-c:a",
            "copy",
            # The output is always .mp4: a text subtitle becomes mov_text. A picture subtitle (PGS,
            # VobSub) does not fit in MP4; ffmpeg fails and the original stays.
            "-c:s",
            "mov_text",
            *_per_stream(media),
            str(tmp),
        ]
        self.logger.debug(f"ffmpeg: {' '.join(cmd)}")

        # At the time limit ffmpeg is killed and TimeoutExpired is raised (core.exec).
        result = run_program(cmd, timeout=limits.seconds(self._limit), text=False)
        if result.returncode != 0:
            stderr = (result.stderr or b"").decode(errors="replace")
            if _interrupted(result.returncode, stderr):
                raise _Interrupted
            raise RuntimeError(f"ffmpeg failed ({result.returncode}): {_ffmpeg_reason(stderr)}")


def _per_stream(media: Media) -> list[str]:
    """What a track needs more than the general options (in the output, the nth one of each type)."""
    args: list[str] = []
    for n, video in enumerate(media.of("video")):
        if video.is_cover:  # a picture: copied as a cover, it does not become a video
            args += [f"-c:v:{n}", "copy", f"-disposition:v:{n}", "attached_pic"]
        elif video.width % 2 or video.height % 2:  # the encoder accepts only an even size
            args += [f"-filter:v:{n}", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
    for n, audio in enumerate(media.of("audio")):
        if audio.codec not in _MP4_AUDIO:
            args += [f"-c:a:{n}", "aac", f"-b:a:{n}", "192k"]
    return args


def _why_bad(path: Path, media: Media | None) -> str:
    """Why `path` is not a video that can be encoded again."""
    if path.stat().st_size == 0:
        return "empty"
    if media is None:
        return "not a video, or cut"
    return "has no video" + (" (audio only)" if media.of("audio") else "")


def _left_out(media: Media) -> str:
    """What the file has and MP4 cannot contain: attachments (fonts) and data tracks."""
    attached = media.of("attachment")
    names = [s.filename for s in attached if s.filename]
    # Chapters (bin_data) and time code (tmcd): ffmpeg makes them again, or they are not necessary.
    data = [s for s in media.of("data") if s.codec != "bin_data" and s.tag != "tmcd"]
    parts = []
    if attached:
        shown = f" ({', '.join(names)})" if names else ""
        parts.append(f"{len(attached)} attachment(s){shown}")
    if data:
        parts.append(f"{len(data)} data track(s)")
    return " and ".join(parts)


_SIGNAL_LINE = re.compile(r"received signal (\d+)")


class _Interrupted(Exception):  # noqa: N818 — it is a status, not an error of the file
    """ffmpeg stopped because of Ctrl+C (SIGINT) or SIGTERM."""


class _BadVideo(Exception):  # noqa: N818 — it is a status of the file, not a failure
    """The source video is cut."""


class _NotSmaller(Exception):  # noqa: N818 — it is a status, not an error of the file
    """The new video is not smaller: to replace it would lose quality and space."""


def _interrupted(returncode: int, stderr: str) -> bool:
    """Did ffmpeg end because of Ctrl+C/SIGTERM? Killed by the signal (negative code), or ended with
    255 and "received signal 2" (it gets the signal and ends itself)."""
    if was_stopped(returncode):
        return True
    found = _SIGNAL_LINE.search(stderr)
    return returncode == 255 and found is not None and int(found.group(1)) in STOP_SIGNALS


_REASON_LINES = 2  # ffmpeg ends with the reason; the line before it gives the context
_REASON_CHARS = 300


def _ffmpeg_reason(stderr: str) -> str:
    """The last lines with text of the stderr of ffmpeg, complete and with 300 characters at most
    (cut at the end, with "…"); the progress and the list of tracks before them are left out."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    text = " — ".join(lines[-_REASON_LINES:]) or "(no message)"
    if len(text) > _REASON_CHARS:
        text = text[: _REASON_CHARS - 1] + "…"
    return text
