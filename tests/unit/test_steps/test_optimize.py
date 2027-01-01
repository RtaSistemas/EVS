"""
Tests for step_optimize (VideoOptimizer).

Target coverage: 80%
Focus on:
  - smart_skip with ffprobe (no unnecessary call of ffmpeg)
  - correct ffmpeg command
  - atomic_write — a damaged file does not replace the original
  - dry-run and audit mode
  - control of oversubscription (python_workers = threads // 2)
  - a timeout of ffmpeg becomes an error of the file (core.exec kills the process)
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.media import Media, Stream
from emupipeline.core.verify import Failed, Verified
from tests.conftest import FakePrograms, probed

# The check of the video (ffprobe) has its own tests in test_verify.py.
_OK = Verified("simulated")


@pytest.fixture(autouse=True)
def _no_real_programs(programs, fake_ffmpeg):
    """ffprobe reads the tracks in each mode: no test here really runs it. ffmpeg counts as
    installed (D13), unless tools.ffmpeg.path is in the config."""
    programs.on("ffprobe", out=probed("h264"))
    return programs


@pytest.fixture
def optimizer(config_factory):
    config_factory()
    from emupipeline.steps.step_optimize import VideoOptimizer

    return VideoOptimizer()


@pytest.fixture
def optimizer_audit(config_factory):
    config_factory()
    from emupipeline.steps.step_optimize import VideoOptimizer

    report = AuditReport()
    return VideoOptimizer(mode=ExecutionMode.AUDIT, audit=report), report


# ---------------------------------------------------------------------------
# Smart-skip via ffprobe
# ---------------------------------------------------------------------------


class TestSmartSkip:
    @patch("emupipeline.core.exec.subprocess.run")
    def test_skips_file_already_in_target_codec(self, mock_run, optimizer, tmp_path):
        """A file that is already in hevc must be skipped without a call of ffmpeg."""
        mock_run.return_value = MagicMock(stdout=probed("hevc"), returncode=0)

        video = tmp_path / "game.mp4"
        video.write_bytes(b"X" * 100)

        result = optimizer.process_file(video)

        assert result == "skipped_codec"
        # ffprobe called, ffmpeg NOT called
        assert mock_run.call_count == 1
        assert "ffprobe" in str(mock_run.call_args)

    def test_does_not_skip_different_codec(self, programs, optimizer, tmp_path):
        """A file in mpeg4 must be processed."""
        programs.on("ffprobe", out=probed("mpeg4"))
        video = tmp_path / "game.avi"
        video.write_bytes(b"X" * 100)

        optimizer.process_file(video)

        assert programs.called("ffmpeg"), "ffmpeg must be called for a file that is not hevc"

    def test_smart_skip_disabled_always_processes(self, programs, optimizer, tmp_path):
        """With smart_skip=False, it is processed also if it is already in the correct codec."""
        optimizer.smart_skip = False
        programs.on("ffprobe", out=probed("hevc"))
        video = tmp_path / "game.mp4"
        video.write_bytes(b"X" * 100)

        optimizer.process_file(video)

        assert programs.called("ffmpeg")


# ---------------------------------------------------------------------------
# The ffmpeg command
# ---------------------------------------------------------------------------


class TestCommandConstruction:
    def test_codec_in_command(self, optimizer):
        assert optimizer.codec == "libx265"

    def test_crf_in_command(self, optimizer):
        assert optimizer.crf == 28

    def test_good_codecs_hevc(self, optimizer):
        assert "hevc" in optimizer._good_codecs

    def test_good_codecs_h264(self, config_factory):
        config_factory(
            {
                "videos": {
                    "codec": "libx264",
                    "crf": 23,
                    "smart_skip": True,
                    "extensions": [".mp4"],
                    "preset": "fast",
                }
            }
        )
        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer()
        assert "h264" in opt._good_codecs or "avc" in opt._good_codecs

    def test_every_video_audio_and_subtitle_stream_goes_to_the_mp4(
        self, optimizer, programs, tmp_path
    ):
        """Before: without -map, ffmpeg took 1 video and 1 audio (the 2nd track and the subtitles
        were lost)."""
        optimizer._run_ffmpeg(tmp_path / "a.mkv", tmp_path / "a.tmp.mp4", Media(()))
        (cmd,) = programs.called("ffmpeg")
        maps = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "-map"]
        # Attachment (font of the MKV) and data are left out: MP4 cannot contain them and ffmpeg
        # would fail.
        assert maps == ["0:v", "0:a?", "0:s?"]
        assert cmd[cmd.index("-c:s") + 1] == "mov_text"  # the only subtitle that MP4 accepts
        assert cmd[cmd.index("-c:a") + 1] == "copy"
        assert cmd.index("-map") > cmd.index("-i") and cmd[-1].endswith("a.tmp.mp4")

    def test_oversubscription_control(self, config_factory):
        """The Python workers must be threads // 2, to not compete with ffmpeg for the CPU."""
        config_factory(
            {"global": {"base_dir": "%(base_dir)s", "threads": 8, "logging_level": "DEBUG"}}
        )
        from emupipeline.steps.step_optimize import VideoOptimizer

        # An instance without paths is not possible, but we validate the formula
        assert VideoOptimizer._python_workers_formula(8) == 4

    def test_oversubscription_minimum_one(self, config_factory):
        config_factory()
        from emupipeline.steps.step_optimize import VideoOptimizer

        assert VideoOptimizer._python_workers_formula(1) == 1


# ---------------------------------------------------------------------------
# Atomic write — integrity
# ---------------------------------------------------------------------------


class TestAtomicWrite:
    @pytest.mark.parametrize("name", ["game.avi", "game.mp4"])
    def test_zero_byte_output_not_committed(self, programs, optimizer, tmp_path, name):
        """ffmpeg ends with 0 but writes nothing: the original does not change."""
        programs.on("ffprobe", out=probed("mpeg4"))
        programs.on("ffmpeg")  # code 0, no file written

        folder = tmp_path / "videos"
        folder.mkdir()
        original = folder / name
        original.write_bytes(b"original_content")

        result = optimizer.process_file(original)

        assert result == "error"
        assert original.read_bytes() == b"original_content"
        assert [p.name for p in folder.iterdir()] == [name]  # no empty .mp4 and no .tmp

    def test_ffmpeg_nonzero_return_is_error(self, programs, optimizer, tmp_path):
        """A return code != 0 of ffmpeg must give 'error'."""
        programs.on("ffprobe", out=probed("mpeg4"))

        def broken(cmd):
            Path(cmd[-1]).write_bytes(b"half a file")  # it writes something, but fails
            return (1, "", "ffmpeg error message")

        programs.on("ffmpeg", broken)

        folder = tmp_path / "videos"
        folder.mkdir()
        video = folder / "broken.avi"
        video.write_bytes(b"data")

        with patch.object(optimizer.logger, "error") as error:
            result = optimizer.process_file(video)
        assert result == "error"
        assert "ffmpeg failed (1): ffmpeg error message" in error.call_args.args[0]
        assert video.read_bytes() == b"data"
        assert sorted(p.name for p in folder.iterdir()) == ["broken.avi"]


# ---------------------------------------------------------------------------
# Dry-run and Audit
# ---------------------------------------------------------------------------


class TestExecutionModes:
    def test_dry_run_skips_io(self, config_factory, tmp_path, programs):
        """Simulate only reads the codec (ffprobe); it never runs ffmpeg and never writes."""
        config_factory()
        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer(mode=ExecutionMode.DRY_RUN)

        video = tmp_path / "game.mp4"
        video.write_bytes(b"X" * 100)
        programs.on("ffprobe", out=probed("mpeg4"))

        result = opt.process_file(video)

        assert result == "dry_run"
        assert programs.called("ffmpeg") == []
        assert video.read_bytes() == b"X" * 100
        assert [p.name for p in tmp_path.glob("*game*")] == ["game.mp4"]

    @pytest.mark.parametrize("mode", [ExecutionMode.DRY_RUN, ExecutionMode.AUDIT])
    def test_simulation_skips_videos_already_in_the_codec(
        self, config_factory, tmp_path, programs, mode
    ):
        """Before: simulate/audit counted as "would encode" what the real run skips."""
        config_factory()
        from emupipeline.steps.step_optimize import VideoOptimizer

        report = AuditReport()
        opt = VideoOptimizer(mode=mode, audit=report)
        video = tmp_path / "game.mp4"
        video.write_bytes(b"X" * 100)
        programs.on("ffprobe", out=probed("hevc"))

        assert opt.process_file(video) == "skipped_codec"
        assert report.total == 0
        assert programs.called("ffmpeg") == []

    def test_audit_records_operation(self, optimizer_audit, tmp_path):
        opt, report = optimizer_audit
        video = tmp_path / "game.avi"
        video.write_bytes(b"X" * 100)

        result = opt.process_file(video)

        assert result == "audit_recorded"
        assert report.total == 1
        entry = report.entries()[0]
        assert entry.action == "optimize_video"
        assert entry.step == "VideoOptimizer"

    def test_audit_marks_the_original_as_replaced(self, config_factory, tmp_path):
        """In place (WO-005): the original always goes out of the folder (to the kept files)."""
        config_factory(
            {
                "videos": {
                    "codec": "libx265",
                    "crf": 28,
                    "smart_skip": True,
                    "extensions": [".mp4"],
                    "preset": "fast",
                }
            }
        )
        from emupipeline.steps.step_optimize import VideoOptimizer

        report = AuditReport()
        opt = VideoOptimizer(mode=ExecutionMode.AUDIT, audit=report)

        video = tmp_path / "game.avi"
        video.write_bytes(b"X" * 100)
        opt.process_file(video)

        assert report.destructive_count == 1

    def test_audit_without_report_returns_error(self, config_factory, tmp_path):
        """AUDIT without an AuditReport must return 'error' and not raise an exception."""
        config_factory()
        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer(mode=ExecutionMode.AUDIT, audit=None)
        video = tmp_path / "game.mp4"
        video.write_bytes(b"X" * 100)
        result = opt.process_file(video)
        assert result == "error"


# ---------------------------------------------------------------------------
# run() — early return when videos_dir is missing
# ---------------------------------------------------------------------------


class TestSameDestination:
    def test_avi_and_mp4_with_the_same_name(self, config_factory, tmp_project):
        """intro.avi becomes intro.mp4, which is a different video: one of them is skipped with a
        warning."""
        config_factory()
        videos = tmp_project / "source" / "videos"
        videos.mkdir(parents=True, exist_ok=True)
        (videos / "intro.avi").write_bytes(b"avi")
        (videos / "intro.mp4").write_bytes(b"other video")

        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer()
        with patch.object(VideoOptimizer, "run_parallel") as batch:
            opt.run()
        assert [p.name for p in batch.call_args.args[0]] == ["intro.mp4"]
        assert opt.get_stats()["skipped_collision"] == 1


class TestRunEarlyReturn:
    def test_run_missing_videos_dir_returns_early(self, config_factory, tmp_project):
        """run() must process nothing when the folder of videos does not exist."""
        import shutil

        config_factory()
        shutil.rmtree(tmp_project / "source" / "videos", ignore_errors=True)

        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer()
        with patch("emupipeline.core.exec.subprocess.run") as run:
            opt.run()
            run.assert_not_called()

    def test_run_missing_videos_dir_stat_empty(self, config_factory, tmp_project):
        import shutil

        config_factory()
        shutil.rmtree(tmp_project / "source" / "videos", ignore_errors=True)

        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer()
        opt.run()
        assert opt.get_stats() == {}


class TestBadVideos:
    """A defect of the file is skipped with the reason, in each mode; only one of the program is an
    error."""

    AUDIO = {"codec_type": "audio", "codec_name": "aac"}
    COVER = {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}}

    @pytest.mark.parametrize("mode", list(ExecutionMode))
    @pytest.mark.parametrize(
        ("data", "answer", "why"),
        [
            (b"", (0, probed("h264"), ""), "empty"),
            (b"x", (1, "", "moov atom not found"), "not a video, or cut"),
            (b"x", (0, "nothing", ""), "not a video, or cut"),
            (b"x", (0, json.dumps({"streams": [AUDIO, COVER]}), ""), "has no video (audio only)"),
            (b"x", (0, "{}", ""), "has no video"),
        ],
    )
    def test_is_skipped_with_the_reason(  # noqa: PLR0913 — fixtures and parameters
        self, programs, config_factory, tmp_path, mode, data, answer, why
    ):
        config_factory()
        from emupipeline.steps.step_optimize import VideoOptimizer

        programs.on("ffprobe", lambda cmd: answer)
        video = tmp_path / "a.mp4"
        video.write_bytes(data)
        step = VideoOptimizer(mode=mode, audit=AuditReport())
        with patch.object(step.logger, "warning") as warning:
            assert step.process_file(video) == "skipped_bad_video"
        assert warning.call_args.args[0] == f"a.mp4: {why}; not changed."
        assert programs.called("ffmpeg") == [] and video.read_bytes() == data

    def test_ffprobe_that_does_not_run_is_an_error(self, optimizer, tmp_path):
        video = tmp_path / "a.mp4"
        video.write_bytes(b"x")
        with patch("emupipeline.core.exec.subprocess.run", side_effect=OSError("no ffprobe")):
            assert optimizer.process_file(video) == "error"

    @pytest.mark.parametrize(
        ("packets", "header", "state"),
        [
            ("0.0\nN/A\n4.0\n", "10.0", "skipped_bad_video"),
            ("0.0\n9.0\n", "10.0", "error"),  # the source is complete: the defect is of the output
            ("", "10.0", "error"),
            ("0.0\n4.0\n", "N/A", "error"),
        ],
    )
    def test_a_cut_source_is_told_from_a_bad_output(
        self, programs, optimizer, tmp_path, packets, header, state
    ):
        info = probed("h264", duration=header)
        programs.on("ffprobe", lambda c: (0, packets if "packet=pts_time" in c else info, ""))
        programs.on("ffmpeg", lambda cmd: Path(cmd[-1]).write_bytes(b"n") and None)
        video = tmp_path / "a.mkv"
        video.write_bytes(b"X" * 100)
        with (
            patch("emupipeline.steps.step_optimize.verify.video", return_value=Failed("short")),
            patch.object(optimizer.logger, "warning") as warning,
        ):
            assert optimizer.process_file(video) == state
            tries = len(programs.called("ffmpeg"))
            assert optimizer.process_file(video) == state
        # A cut file is remembered: the next run does not encode it again to find this.
        again = 0 if state == "skipped_bad_video" else 1
        assert len(programs.called("ffmpeg")) == tries + again
        if state == "skipped_bad_video":
            first = warning.call_args_list[0].args[0]
            assert first == "a.mkv: cut: it has 4 s of 10 s; not changed."
        assert video.read_bytes() == b"X" * 100


class TestPerStream:
    """What each track needs in the ffmpeg command."""

    def _args(self, *streams):
        from emupipeline.steps.step_optimize import _per_stream

        return _per_stream(Media(streams))

    def test_nothing_for_an_ordinary_video(self):
        assert (
            self._args(Stream("video", "h264", width=320, height=240), Stream("audio", "mp3")) == []
        )

    def test_each_case(self):
        assert self._args(
            Stream("video", "h264", width=320, height=240),
            Stream("video", "png", width=3, height=3, is_cover=True),
            Stream("video", "h264", width=321, height=240),
            Stream("video", "h264", width=320, height=241),
            Stream("audio", "aac"),
            Stream("audio", "adpcm_ms"),
        ) == [
            "-c:v:1", "copy", "-disposition:v:1", "attached_pic",
            "-filter:v:2", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
            "-filter:v:3", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
            "-c:a:1", "aac", "-b:a:1", "192k",
        ]  # fmt: skip

    def test_the_log_says_the_sound_changed(self, programs, optimizer, tmp_path):
        sound = {"codec_type": "audio", "codec_name": "adpcm_ms"}
        programs.on("ffprobe", out=probed("mpeg4", sound))
        programs.on("ffmpeg", lambda cmd: Path(cmd[-1]).write_bytes(b"n") and None)
        video = tmp_path / "a.avi"
        video.write_bytes(b"X" * 100)
        with (
            patch("emupipeline.steps.step_optimize.verify.video", return_value=_OK),
            patch.object(optimizer.logger, "info") as info,
        ):
            assert optimizer.process_file(video) == "optimized"
        assert "mpeg4 → H.265, audio adpcm_ms → AAC" in info.call_args.args[0]


# ---------------------------------------------------------------------------
# _run_ffmpeg — a timeout kills the group of processes
# ---------------------------------------------------------------------------


class TestRunFfmpegTimeout:
    def test_timeout_is_an_error_and_keeps_the_original(self, programs, config_factory, tmp_path):
        """core.exec kills ffmpeg at the timeout; the step counts an error and does not change the
        original."""
        import subprocess as sp

        config_factory()
        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer()
        programs.on("ffprobe", out=probed("mpeg4"))

        def hang(cmd):
            raise sp.TimeoutExpired(cmd, 3600)

        programs.on("ffmpeg", hang)
        video = tmp_path / "game.avi"
        video.write_bytes(b"X" * 100)
        with patch.object(opt.logger, "error") as error:
            result = opt.process_file(video)

        assert result == "error"
        assert "game.avi: it took more than the limit of 60 min" in error.call_args.args[0]
        assert video.read_bytes() == b"X" * 100


# ---------------------------------------------------------------------------
# Details of each file: log, sizes, readable names, and report
# ---------------------------------------------------------------------------


def _probe_by_name(cmd, **kw):
    """ffprobe: intro is already in hevc; ffmpeg: success (the write is simulated)."""
    if "ffprobe" in cmd[0]:
        return MagicMock(stdout=probed("hevc" if "intro" in cmd[-1] else "h264"), returncode=0)
    return MagicMock(stdout=b"", stderr=b"", returncode=0)


class TestFileDetails:
    def _run(self, config_factory, tmp_path, out_size: int):
        videos = tmp_path / "videos"
        videos.mkdir()
        (videos / "game.mkv").write_bytes(b"A" * 1000)
        (videos / "intro.mkv").write_bytes(b"B" * 500)
        config_factory(
            {
                "paths": {"videos": str(videos)},
                "videos": {"extensions": [".mkv"]},
            }
        )
        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer()

        def fake_ffmpeg(src, tmp, media):
            tmp.write_bytes(b"X" * out_size)

        with (
            patch("emupipeline.core.exec.subprocess.run", side_effect=_probe_by_name),
            patch.object(opt, "_run_ffmpeg", side_effect=fake_ffmpeg),
            patch("emupipeline.steps.step_optimize.verify.video", return_value=_OK),
            patch.object(opt.logger, "info") as info,
            patch.object(opt.logger, "warning") as warning,
        ):
            opt.run()
        return (
            opt,
            [c.args[0] for c in info.call_args_list],
            [c.args[0] for c in warning.call_args_list],
        )

    def test_logs_each_optimized_file_and_summary(self, config_factory, tmp_path):
        opt, infos, warnings = self._run(config_factory, tmp_path, out_size=400)
        stats = opt.get_stats()
        assert stats["optimized"] == 1
        assert stats["skipped_codec"] == 1
        assert (stats["bytes_before"], stats["bytes_after"]) == (1000, 400)
        assert any(m.startswith("game.mkv: 1000 B → 400 B (−60%) in") for m in infos)
        assert not any("intro.mkv" in m for m in infos)  # skipped ones get no line
        assert any("skipped — already in H.265 or AV1" in m for m in infos)
        assert any(m.strip().startswith("Decrease: 600 B") for m in infos)
        assert warnings == []

    def test_csv_has_skip_reason(self, config_factory, tmp_path):
        import csv

        opt, _, _ = self._run(config_factory, tmp_path, out_size=400)
        assert opt.last_file_report is not None
        rows = {
            r["file"].rsplit("/", 1)[-1]: r
            for r in csv.DictReader(opt.last_file_report.read_text(encoding="utf-8").splitlines())
        }
        assert rows["intro.mkv"]["detail"] == "current codec: hevc"
        assert rows["game.mkv"]["detail"] == "h264 → H.265"

    def test_a_bigger_result_does_not_replace_the_video(self, config_factory, tmp_path):
        opt, _, _ = self._run(config_factory, tmp_path, out_size=2000)
        assert opt.get_stats()["kept_smaller"] == 1
        assert opt.get_stats().get("optimized", 0) == 0
        kept = [p.name for p in tmp_path.rglob("game.*") if p.is_file()]
        assert kept == ["game.mkv"]  # in place, and nothing in the folder of kept files

    def test_labels_follow_configured_codec(self, config_factory):
        config_factory({"videos": {"codec": "libx264"}})
        from emupipeline.steps.step_optimize import VideoOptimizer

        assert VideoOptimizer().stat_label("skipped_codec") == "skipped — already in H.264"


class TestVerifyBeforeReplace:
    """The output replaces the original only after its check (WO-001 T3b)."""

    def _run_one(self, config_factory, tmp_path, name: str, verdict):
        config_factory()
        from emupipeline.steps.step_optimize import VideoOptimizer

        folder = tmp_path / "videos"
        folder.mkdir()
        src = folder / name
        src.write_bytes(b"ORIGINAL" * 100)
        opt = VideoOptimizer()
        programs = FakePrograms()
        programs.on("ffprobe", out=probed("h264"))
        programs.on("ffmpeg", lambda cmd: Path(cmd[-1]).write_bytes(b"CUT") and None)

        with (
            patch("emupipeline.core.exec.subprocess.run", programs),
            patch("emupipeline.steps.step_optimize.verify.video", return_value=verdict),
        ):
            result = opt.process_file(src)
        return result, src, folder

    @pytest.mark.parametrize("name", ["game.avi", "game.mp4"])
    def test_failed_verification_keeps_original(self, config_factory, tmp_path, name):
        result, src, folder = self._run_one(
            config_factory, tmp_path, name, Failed("duration 3.0 s; the source has 60.0 s")
        )
        assert result == "error"
        assert src.read_bytes() == b"ORIGINAL" * 100
        assert [p.name for p in folder.iterdir()] == [name]

    def test_verified_output_replaces(self, config_factory, tmp_path):
        result, src, folder = self._run_one(config_factory, tmp_path, "game.avi", _OK)
        assert result == "optimized"
        assert (folder / "game.mp4").read_bytes() == b"CUT"
        assert not src.exists()
        (kept,) = folder.glob(".emupipeline-original/*/files/game.avi")
        assert kept.read_bytes() == b"ORIGINAL" * 100


class TestStalePartials:
    """Only the temporary files of the program itself, only in the folders that the step writes to."""

    @staticmethod
    def _old(path: Path) -> Path:
        import os
        import time

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        then = time.time() - 7200
        os.utime(path, (then, then))
        return path

    def test_user_partial_files_are_kept(self, config_factory, tmp_project):
        config_factory()
        videos = tmp_project / "source" / "videos"
        (videos / "sf2").mkdir(parents=True, exist_ok=True)
        (videos / "sf2" / "intro.mp4").write_bytes(b"video")
        user = self._old(videos / "sf2" / "Game (Disc 1).partial.iso")
        user_tmp = self._old(videos / "sf2" / ".tmp_notes.mkv")
        ours = self._old(videos / "sf2" / ".emupipeline-partial-intro-1a2b3c4d.mp4")
        legacy = self._old(videos / "sf2" / ".tmp_intro_k3_9zq0a.mp4")  # previous version
        elsewhere = self._old(videos / "no-video" / ".emupipeline-partial-x.mp4")

        from emupipeline.steps.step_optimize import VideoOptimizer

        with patch.object(VideoOptimizer, "run_parallel"):
            VideoOptimizer().run()
        assert user.exists() and user_tmp.exists()
        assert not ours.exists() and not legacy.exists()
        assert elsewhere.exists()

    def test_dry_run_removes_nothing(self, config_factory, tmp_project):
        config_factory()
        videos = tmp_project / "source" / "videos"
        videos.mkdir(parents=True, exist_ok=True)
        (videos / "intro.mp4").write_bytes(b"video")
        ours = self._old(videos / ".emupipeline-partial-intro.mp4")

        from emupipeline.steps.step_optimize import VideoOptimizer

        with patch.object(VideoOptimizer, "run_parallel"):
            VideoOptimizer(mode=ExecutionMode.DRY_RUN).run()
        assert ours.exists()


class TestRequiresFfmpeg:
    """D13: without ffmpeg, the step stops at the start of run(), in each mode (not one error for
    each file until the breaker)."""

    @pytest.mark.parametrize("mode", list(ExecutionMode))
    def test_missing_ffmpeg_stops_before_any_file(
        self, config_factory, tmp_project, programs, mode
    ):
        config_factory({"tools": {"ffmpeg": {"path": "/does/not/exist/ffmpeg"}}})
        (tmp_project / "source" / "videos" / "intro.avi").write_bytes(b"AVI")
        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer(mode=mode, audit=AuditReport())
        with (
            patch.object(opt.logger, "error") as error,
            patch.object(VideoOptimizer, "scan", side_effect=AssertionError("scanned")),
        ):
            opt.run()
        messages = [c.args[0] for c in error.call_args_list]
        assert len(messages) == 1, messages
        assert "emupipeline tools install ffmpeg" in messages[0]
        assert programs.calls == []
        assert opt.get_stats() == {}

    def test_found_ffmpeg_goes_on(self, config_factory, tmp_project, programs, tmp_path):
        exe = tmp_path / "bin" / "ffmpeg"
        exe.parent.mkdir()
        for path in (exe, exe.with_name("ffprobe")):  # ffprobe is the one next to it
            path.write_text("#!/bin/sh\n", encoding="utf-8")
            path.chmod(0o755)
        config_factory({"tools": {"ffmpeg": {"path": str(exe)}}})
        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer(mode=ExecutionMode.DRY_RUN)
        with patch.object(VideoOptimizer, "scan", return_value=[]) as scan:
            opt.run()
        scan.assert_called_once()


class TestFfmpegFailureText:
    """The reason from ffmpeg: the last lines with text, complete (before: the last 300 characters,
    cut in the middle of a word: "rsing failed")."""

    def _fail(self, programs, optimizer, tmp_path, rc, stderr):
        programs.on("ffprobe", out=probed("mpeg4"))
        programs.on("ffmpeg", lambda cmd: (rc, "", stderr))
        video = tmp_path / "long.mkv"
        video.write_bytes(b"data")
        with (
            patch.object(optimizer.logger, "error") as error,
            patch.object(optimizer.logger, "warning") as warning,
        ):
            result = optimizer.process_file(video)
        assert video.read_bytes() == b"data"
        return result, [c.args[0] for c in error.call_args_list], warning

    def test_last_meaningful_lines(self, programs, optimizer, tmp_path):
        noise = "\n".join(
            f"  Stream #0:{i}: Video: h264 (High), yuv420p, 1920x1080" for i in range(9)
        )
        stderr = (
            f"{noise}\n[matroska @ 0x55] EBML header parsing failed\n"
            "Error opening input file long.mkv.\n"
            "Error opening input files: Invalid data found when processing input\n\n"
        )
        result, errors, _ = self._fail(programs, optimizer, tmp_path, 1, stderr)
        assert result == "error"
        (msg,) = errors
        assert msg.endswith(
            "ffmpeg failed (1): Error opening input file long.mkv. — Error opening input "
            "files: Invalid data found when processing input"
        )
        assert "Stream #0" not in msg

    def test_long_line_is_cut_at_the_end(self, programs, optimizer, tmp_path):
        line = "Error " + "x" * 500
        result, errors, _ = self._fail(programs, optimizer, tmp_path, 1, f"{line}\n")
        (msg,) = errors
        assert "ffmpeg failed (1): Error xxx" in msg and msg.endswith("…")
        assert len(msg.split("ffmpeg failed (1): ")[1]) == 300

    def test_empty_stderr(self, programs, optimizer, tmp_path):
        result, errors, _ = self._fail(programs, optimizer, tmp_path, 1, "\n  \n")
        (msg,) = errors
        assert msg.endswith("ffmpeg failed (1): (no message)")


class TestInterrupted:
    """Ctrl+C in the middle of ffmpeg: "interrupted", not an error of the file."""

    @pytest.mark.parametrize(
        ("rc", "stderr"),
        [
            (255, "frame= 10 fps=1\nExiting normally, received signal 2.\n"),
            (255, "Exiting normally, received signal 15.\n"),
            (-2, ""),
            (-15, ""),
        ],
    )
    def test_interrupt_is_not_a_file_error(self, programs, optimizer, tmp_path, rc, stderr):
        result, errors, warning = TestFfmpegFailureText()._fail(
            programs, optimizer, tmp_path, rc, stderr
        )
        assert result == "interrupted"
        assert errors == []
        assert "interrupted" in warning.call_args.args[0]

    @pytest.mark.parametrize(
        ("rc", "stderr"), [(255, "received signal 9.\n"), (-9, ""), (1, "received signal 2.\n")]
    )
    def test_other_endings_are_errors(self, programs, optimizer, tmp_path, rc, stderr):
        result, errors, _ = TestFfmpegFailureText()._fail(programs, optimizer, tmp_path, rc, stderr)
        assert result == "error" and len(errors) == 1


class TestWhatTheMp4CannotHold:
    """Attached fonts and data tracks do not fit in MP4: the user is told."""

    STREAMS = (
        '{"streams": ['
        '{"codec_type": "video", "codec_name": "h264"},'
        '{"codec_type": "attachment", "tags": {"filename": "font.ttf"}},'
        '{"codec_type": "attachment"},'
        '{"codec_type": "data", "codec_name": "bin_data"},'
        '{"codec_type": "data", "codec_tag_string": "tmcd"},'
        '{"codec_type": "data", "codec_tag_string": "gpmd"}]}'
    )

    def _probe(self, answer):
        def probe(cmd):
            return answer

        return probe

    def _run(self, programs, config_factory, tmp_path, answer, mode=ExecutionMode.NORMAL):
        config_factory()
        from emupipeline.steps.step_optimize import VideoOptimizer

        programs.on("ffprobe", self._probe(answer))
        programs.on("ffmpeg", lambda cmd: Path(cmd[-1]).write_bytes(b"new") and None)
        video = tmp_path / "a.mkv"
        video.write_bytes(b"X" * 100)
        step = VideoOptimizer(mode=mode)
        with (
            patch("emupipeline.steps.step_optimize.verify.video", return_value=_OK),
            patch.object(step.logger, "warning") as warning,
        ):
            result = step.process_file(video)
        return result, [str(c.args[0]) for c in warning.call_args_list]

    @pytest.mark.parametrize(
        ("mode", "result"),
        [(ExecutionMode.NORMAL, "optimized"), (ExecutionMode.DRY_RUN, "dry_run")],
    )
    def test_attachments_and_data_are_named(self, programs, config_factory, tmp_path, mode, result):
        got, said = self._run(programs, config_factory, tmp_path, (0, self.STREAMS, ""), mode)
        assert got == result
        (line,) = [s for s in said if "cannot go into" in s]
        assert (
            "a.mkv" in line and "2 attachment(s) (font.ttf)" in line and "1 data track(s)" in line
        )

    def test_nothing_to_say(self, programs, config_factory, tmp_path):
        got, said = self._run(programs, config_factory, tmp_path, (0, probed("h264"), ""))
        assert got == "optimized"
        assert not [s for s in said if "cannot go into" in s]


class TestTimeLimit:
    @pytest.mark.parametrize(("minutes", "seconds"), [(None, 3600), (90, 5400), (0, None)])
    def test_comes_from_the_config(self, programs, config_factory, tmp_path, minutes, seconds):
        config_factory({} if minutes is None else {"videos": {"timeout_min": minutes}})
        from emupipeline.steps.step_optimize import VideoOptimizer

        VideoOptimizer()._run_ffmpeg(tmp_path / "a.avi", tmp_path / "b.mp4", Media(()))
        (at,) = [i for i, c in enumerate(programs.calls) if Path(c[0]).name == "ffmpeg"]
        assert programs.kwargs[at]["timeout"] == seconds

    def test_the_message_says_the_limit_and_how_to_change_it(
        self, programs, config_factory, tmp_path
    ):
        import subprocess

        config_factory({"videos": {"timeout_min": 90}})
        from emupipeline.steps.step_optimize import VideoOptimizer

        def slow(cmd):
            raise subprocess.TimeoutExpired(cmd, 5400)

        programs.on("ffmpeg", slow)
        video = tmp_path / "a.avi"
        video.write_bytes(b"X" * 100)
        step = VideoOptimizer()
        with patch.object(step.logger, "error") as error:
            assert step.process_file(video) == "error"
        said = error.call_args.args[0]
        assert "90 min" in said and "videos.timeout_min" in said and "0 = no limit" in said
