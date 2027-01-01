"""Tests of core/verify.py (WO-001 T3). External tools are always simulated."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from emupipeline.core import verify

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _proc(rc: int = 0, out: str = "", err: str = "") -> MagicMock:
    return MagicMock(returncode=rc, stdout=out, stderr=err)


class TestImage:
    """verify.image is the decode of ImageMagick (core.imaging); here, simulated."""

    @pytest.mark.parametrize("name", ["valid.png", "valid.webp"])
    def test_valid(self, fake_magick, name: str) -> None:
        assert verify.image(FIXTURES / name)

    def test_truncated_webp_fails_although_size_passes(self, fake_magick) -> None:
        bad = FIXTURES / "truncated.webp"
        assert bad.stat().st_size >= 50  # the old check (only the size) accepted it
        result = verify.image(bad)
        assert isinstance(result, verify.Failed)
        assert "corrupt image" in str(result)

    def test_without_magick_nothing_is_approved(self, config_factory) -> None:
        config_factory({"tools": {"imagemagick": {"path": "/does/not/exist/magick"}}})
        result = verify.image(FIXTURES / "valid.png")
        assert isinstance(result, verify.Failed)
        assert "tools install imagemagick" in str(result)


V, VA = _proc(out="video\n"), _proc(out="video\naudio\n")


class TestVideo:
    def _run(self, *results: MagicMock):
        return patch("emupipeline.core.exec.subprocess.run", side_effect=list(results))

    def test_same_duration(self, tmp_path: Path) -> None:
        with self._run(VA, VA, _proc(out="60.4\n"), _proc(out="60.0\n")):
            assert verify.video(tmp_path / "new.mp4", tmp_path / "old.mkv")

    def test_shorter_output_fails(self, tmp_path: Path) -> None:
        with self._run(V, V, _proc(out="12.0\n"), _proc(out="60.0\n")):
            result = verify.video(tmp_path / "new.mp4", tmp_path / "old.mkv")
        assert not result
        assert "12.0" in str(result)

    def test_no_video_stream(self, tmp_path: Path) -> None:
        with self._run(_proc(out="audio\n")):
            assert not verify.video(tmp_path / "new.mp4", tmp_path / "old.mkv")

    def test_source_without_duration_needs_only_stream(self, tmp_path: Path) -> None:
        with self._run(V, V, _proc(out="12.0\n"), _proc(out="N/A\n")):
            assert verify.video(tmp_path / "new.mp4", tmp_path / "old.webm")

    def test_ffprobe_error(self, tmp_path: Path) -> None:
        with self._run(V, V, _proc(rc=1, err="moov atom not found")):
            result = verify.video(tmp_path / "new.mp4", tmp_path / "old.mkv")
        assert not result
        assert "moov atom" in str(result)


class TestVideoStreams:
    """Before: only the 1st video stream was checked; a lost audio track or subtitle passed."""

    def _video(self, tmp_path: Path, new: str, old: str) -> verify.Result:
        rec = _Recorder(_proc(out=new), _proc(out=old), _proc(out="60\n"), _proc(out="60\n"))
        with _with(rec):
            return verify.video(tmp_path / "n.mp4", tmp_path / "o.mkv")

    @pytest.mark.parametrize(
        ("new", "old", "reason"),
        [
            ("video\naudio\n", "video\naudio\naudio\n", "1 audio stream(s); the source has 2"),
            ("video\naudio\n", "video\naudio\nsubtitle\n",
             "0 subtitle stream(s); the source has 1"),
            ("video\n", "video\nvideo\n", "1 video stream(s); the source has 2"),
            ("video\naudio\naudio\n", "video\naudio\n", "2 audio stream(s); the source has 1"),
        ],
    )  # fmt: skip
    def test_a_lost_or_extra_stream_fails(self, tmp_path: Path, new, old, reason) -> None:
        assert self._video(tmp_path, new, old) == verify.Failed(reason)

    def test_same_streams_in_another_order_pass(self, tmp_path: Path) -> None:
        new, old = "video\naudio\nsubtitle\naudio\n", "audio\nsubtitle\nvideo\naudio\n"
        assert self._video(tmp_path, new, old) == verify.Verified("duration 60.0 s")

    def test_attachments_and_data_are_not_compared(self, tmp_path: Path) -> None:
        result = self._video(tmp_path, "video\naudio\n", "video\naudio\nattachment\ndata\n")
        assert result == verify.Verified("duration 60.0 s")

    def test_output_that_ffprobe_cannot_read(self, tmp_path: Path) -> None:
        with _with(_Recorder(_proc(1, err="Invalid data found"))):
            assert verify.video(tmp_path / "n.mp4") == verify.Failed(
                "ffprobe failed: Invalid data found"
            )
        with _with(_Recorder(_proc(2))):
            assert verify.video(tmp_path / "n.mp4") == verify.Failed(
                "ffprobe failed: ffprobe stopped with 2"
            )

    def test_source_that_ffprobe_cannot_read(self, tmp_path: Path) -> None:
        with _with(_Recorder(V, _proc(1, err="lost"))):
            assert verify.video(tmp_path / "n.mp4", tmp_path / "o.mkv") == verify.Failed(
                "ffprobe failed: lost"
            )


class TestDiscImages:
    def test_chdman_verify(self, tmp_path: Path) -> None:
        with patch("emupipeline.core.exec.subprocess.run", return_value=_proc()) as run:
            assert verify.disc_image("chd", tmp_path / "g.chd")
        cmd = run.call_args[0][0]
        assert cmd[0].endswith("chdman") and cmd[1:3] == ["verify", "-i"]
        with patch("emupipeline.core.exec.subprocess.run", return_value=_proc(1, err="bad")):
            assert not verify.disc_image("chd", tmp_path / "g.chd")

    def test_cso_basic_header(self, tmp_path: Path) -> None:
        good = tmp_path / "g.cso"
        good.write_bytes(b"CISO" + b"\0" * 100)
        assert verify.cso(good)
        bad = tmp_path / "b.cso"
        bad.write_bytes(b"XXXX" + b"\0" * 100)
        assert not verify.cso(bad)

    def test_cso_full_compares_content(self, tmp_path: Path) -> None:
        src = tmp_path / "g.iso"
        src.write_bytes(b"ISO" * 1000)
        out = tmp_path / "g.cso"
        out.write_bytes(b"CISO" + b"\0" * 100)

        def decompress(cmd, **kw):
            shutil.copy(src, cmd[-1])
            return _proc()

        with patch("emupipeline.core.exec.subprocess.run", side_effect=decompress):
            assert verify.cso(out, src, level="full")

        def wrong(cmd, **kw):
            Path(cmd[-1]).write_bytes(b"something else")
            return _proc()

        with patch("emupipeline.core.exec.subprocess.run", side_effect=wrong):
            assert not verify.cso(out, src, level="full")
        assert not list(tmp_path.glob(".verify_*"))  # temporary file removed

    def test_unknown_format(self, tmp_path: Path) -> None:
        assert not verify.disc_image("7z", tmp_path / "x.7z")


class TestRemainingBranches:
    """Branches of errors: the target of verify.py is 100% (WO-001 T14)."""

    def test_output_without_duration_fails(self, tmp_path: Path) -> None:
        run = [V, V, _proc(out="N/A\n"), _proc(out="60.0\n")]
        with patch("emupipeline.core.exec.subprocess.run", side_effect=run):
            result = verify.video(tmp_path / "new.mp4", tmp_path / "old.mkv")
        assert result == verify.Failed("the output does not give its duration")

    def test_tool_that_does_not_run(self, tmp_path: Path) -> None:
        with patch("emupipeline.core.exec.subprocess.run", side_effect=OSError("no chdman")):
            result = verify.chd(tmp_path / "g.chd")
        assert not result and "did not run" in str(result)

    def test_cso_unreadable(self, tmp_path: Path) -> None:
        result = verify.cso(tmp_path / "does-not-exist.cso")
        assert not result and "cannot read it" in str(result)

    def test_cso_header_only(self, tmp_path: Path) -> None:
        tiny = tmp_path / "t.cso"
        tiny.write_bytes(b"ZISO" + b"\0" * 10)
        assert verify.cso(tiny) == verify.Failed("file with no data")

    def test_cso_full_needs_source(self, tmp_path: Path) -> None:
        out = tmp_path / "g.zso"
        out.write_bytes(b"ZISO" + b"\0" * 100)
        assert not verify.disc_image("zso", out, None, level="full")

    def test_cso_full_maxcso_missing_or_failing(self, tmp_path: Path) -> None:
        src = tmp_path / "g.iso"
        src.write_bytes(b"ISO")
        out = tmp_path / "g.cso"
        out.write_bytes(b"CISO" + b"\0" * 100)
        with patch("emupipeline.core.exec.subprocess.run", side_effect=OSError("x")):
            assert "did not run" in str(verify.cso(out, src, level="full"))
        with patch("emupipeline.core.exec.subprocess.run", return_value=_proc(2, err="bad")):
            assert "bad" in str(verify.cso(out, src, level="full"))


class _Recorder:
    """Simulated subprocess.run that keeps the command and the time limit of each call."""

    def __init__(self, *results: MagicMock, on_call: Any = None) -> None:
        self.results = list(results)
        self.on_call = on_call
        self.calls: list[tuple[list[str], Any]] = []

    def __call__(self, cmd: list[str], **kw: Any) -> MagicMock:
        self.calls.append(([Path(cmd[0]).name, *cmd[1:]], kw.get("timeout")))
        if self.on_call is not None:
            self.on_call(cmd)
        return self.results.pop(0) if self.results else _proc()


def _with(rec: _Recorder) -> Any:
    return patch("emupipeline.core.exec.subprocess.run", side_effect=rec)


FFPROBE_STREAM = ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of",
                  "default=noprint_wrappers=1:nokey=1"]  # fmt: skip
FFPROBE_DURATION = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                    "default=noprint_wrappers=1:nokey=1"]  # fmt: skip


class TestToolContract:
    """The exact command and the time limit of each tool (mutants of T15 survived)."""

    def test_video_commands_and_timeouts(self, tmp_path: Path) -> None:
        new, old = tmp_path / "new.mp4", tmp_path / "old.mkv"
        rec = _Recorder(V, V, _proc(out="60.0\n"), _proc(out="60.0\n"))
        with _with(rec):
            assert verify.video(new, old) == verify.Verified("duration 60.0 s")
        assert rec.calls == [
            ([*FFPROBE_STREAM, str(new)], 120),
            ([*FFPROBE_STREAM, str(old)], 120),
            ([*FFPROBE_DURATION, str(new)], 120),
            ([*FFPROBE_DURATION, str(old)], 120),
        ]

    def test_chdman_command(self, tmp_path: Path) -> None:
        path = tmp_path / "g.chd"
        rec = _Recorder(_proc())
        with _with(rec):
            assert verify.disc_image("chd", path) == verify.Verified("chdman verify ok")
        assert rec.calls == [(["chdman", "verify", "-i", str(path)], 3600)]

    @pytest.mark.parametrize(("minutes", "seconds"), [(90, 5400), (0, None)])
    def test_the_time_limit_comes_from_the_config(
        self, tmp_path: Path, config_factory: Any, minutes: int, seconds: int | None
    ) -> None:
        config_factory({"compress": {"timeout_min": minutes}})
        rec = _Recorder(_proc())
        with _with(rec):
            assert verify.chd(tmp_path / "g.chd")
        assert [t for _, t in rec.calls] == [seconds]

    @pytest.mark.parametrize("fmt", ["chd", "cso"])
    def test_over_the_limit_says_how_to_change_it(self, tmp_path: Path, fmt: str) -> None:
        import subprocess

        src, out = tmp_path / "g.iso", tmp_path / f"g.{fmt}"
        src.write_bytes(b"ISO")
        out.write_bytes(b"CISO" + b"\0" * 100)

        def slow(cmd: list[str]) -> None:
            raise subprocess.TimeoutExpired(cmd, 3600)

        with _with(_Recorder(on_call=slow)):
            checked = verify.disc_image(fmt, out, src, level="full")
        tool = {"chd": "chdman verify", "cso": "maxcso"}[fmt]
        assert checked == verify.Failed(
            f"{tool}: it took more than the limit of 60 min and was stopped. To change the "
            "limit: compress.timeout_min (0 = no limit)"
        )

    def test_maxcso_command_and_temp_folder(self, tmp_path: Path) -> None:
        src, out = tmp_path / "g.iso", tmp_path / "g.cso"
        src.write_bytes(b"ISO" * 1000)
        out.write_bytes(b"CISO" + b"\0" * 100)
        rec = _Recorder(on_call=lambda cmd: shutil.copy(src, cmd[-1]))
        with _with(rec):
            assert verify.disc_image("cso", out, src, level="full") == verify.Verified(
                "decompressed = source (SHA-256)"
            )
        ((cmd, timeout),) = rec.calls
        raw = Path(cmd[-1])
        assert cmd == ["maxcso", "--decompress", str(out), "-o", str(raw)]
        assert timeout == 3600
        assert raw.name == "raw.iso"
        assert raw.parent.parent == tmp_path  # on the same disk as the file
        assert raw.parent.name.startswith(".verify_")


class TestExactOutcomes:
    """Limits and messages: the reason is what the log of the step shows."""

    def test_duration_difference_of_exactly_the_tolerance_passes(self, tmp_path: Path) -> None:
        rec = _Recorder(V, V, _proc(out="61.0\n"), _proc(out="60.0\n"))
        with _with(rec):
            assert verify.video(tmp_path / "n.mp4", tmp_path / "o.mkv")

    def test_video_messages(self, tmp_path: Path) -> None:
        with _with(_Recorder(_proc(out=""))):
            assert verify.video(tmp_path / "n.mp4") == verify.Failed(
                "ffprobe did not find a video stream"
            )
        rec = _Recorder(_proc(out="video\n"), _proc(out="12.0\n"))
        with _with(rec):
            assert verify.video(tmp_path / "n.mp4") == verify.Verified(
                "no duration in the source; there is a video stream"
            )
        assert len(rec.calls) == 2  # without a source: it does not ask for its duration

    def test_tool_failure_shows_the_output_or_the_code(self, tmp_path: Path) -> None:
        with _with(_Recorder(_proc(3, out="bad  hash", err="error:"))):
            assert verify.chd(tmp_path / "g.chd") == verify.Failed("chdman verify: error: bad hash")
        with _with(_Recorder(_proc(3))):
            assert verify.chd(tmp_path / "g.chd") == verify.Failed("chdman verify: 3")

    @pytest.mark.parametrize(("extra", "ok"), [(20, False), (21, True)])
    def test_cso_size_limit(self, tmp_path: Path, extra: int, ok: bool) -> None:
        p = tmp_path / "g.cso"
        p.write_bytes(b"CISO" + b"\0" * extra)  # 24 bytes: only the header; 25: there is data
        expected = verify.Verified("header CISO") if ok else verify.Failed("file with no data")
        assert verify.cso(p) == expected
        assert verify.disc_image("cso", p) == expected  # default level: basic

    def test_cso_messages(self, tmp_path: Path) -> None:
        bad = tmp_path / "b.cso"
        bad.write_bytes(b"XXXX" + b"\0" * 100)
        assert verify.cso(bad) == verify.Failed("the header is not valid: b'XXXX'")
        good = tmp_path / "g.zso"
        good.write_bytes(b"ZISO" + b"\0" * 100)
        assert verify.disc_image("zso", good) == verify.Verified("header ZISO")
        assert verify.cso(good, level="full") == verify.Failed(
            "the full check needs the source file"
        )

    def test_cso_full_rc_zero_without_output_fails(self, tmp_path: Path) -> None:
        src, out = tmp_path / "g.iso", tmp_path / "g.cso"
        src.write_bytes(b"ISO")
        out.write_bytes(b"CISO" + b"\0" * 100)
        with _with(_Recorder(_proc(0, err=""))):
            assert verify.cso(out, src, level="full") == verify.Failed("maxcso --decompress: 0")

    def test_cso_full_different_content(self, tmp_path: Path) -> None:
        src, out = tmp_path / "g.iso", tmp_path / "g.cso"
        src.write_bytes(b"ISO")
        out.write_bytes(b"CISO" + b"\0" * 100)
        with _with(_Recorder(on_call=lambda cmd: Path(cmd[-1]).write_bytes(b"other"))):
            assert verify.cso(out, src, level="full") == verify.Failed(
                "the decompressed contents are different from the source"
            )

    def test_unknown_format_message(self, tmp_path: Path) -> None:
        assert verify.disc_image("7z", tmp_path / "x.7z") == verify.Failed(
            "there is no check for this format: 7z"
        )


class TestDefaults:
    def test_long_tool_output_keeps_the_last_200_chars(self, tmp_path: Path) -> None:
        out = " ".join(f"w{i}" for i in range(200))
        with _with(_Recorder(_proc(1, out=out))):
            result = verify.chd(tmp_path / "g.chd")
        assert isinstance(result, verify.Failed)
        assert result.reason == f"chdman verify: {out[-200:]}"

    def test_unknown_level_is_refused(self, tmp_path: Path) -> None:
        p = tmp_path / "g.cso"
        p.write_bytes(b"CISO" + b"\0" * 100)
        assert verify.cso(p, level="complete") == verify.Failed(
            "unknown check level: 'complete' (use basic or full)"
        )
        assert verify.disc_image("cso", p, level="x") == verify.Failed(
            "unknown check level: 'x' (use basic or full)"
        )


class TestRvz:
    """`dolphin-tool verify` ends with 0 also for a damaged RVZ: the SHA-1 of the disc decides."""

    A, B = "a" * 40, "0123456789abcdef" + "b" * 24

    def test_same_disc(self, tmp_path: Path) -> None:
        new, old = tmp_path / "g.rvz", tmp_path / "g.iso"
        rec = _Recorder(_proc(out=f"{self.B}\n"), _proc(out=f"{self.B}\n"))
        with _with(rec):
            checked = verify.disc_image("rvz", new, old)
        assert checked == verify.Verified("same disc as the source (SHA-1)")
        # -u: without it, it uses the folder of the Dolphin emulator of the user.
        folders = [Path(cmd.pop()) for cmd, _ in rec.calls]
        assert rec.calls == [
            (["dolphin-tool", "verify", "-i", str(path), "-a", "sha1", "-u"], 3600)
            for path in (new, old)
        ]
        assert all(f.name.startswith("emupipeline-dolphin-") for f in folders)
        assert not any(f.exists() for f in folders)

    def test_a_crash_after_the_answer_does_not_matter(self, tmp_path: Path) -> None:
        """Versions 0.2603 to 0.2606 crash at the end, with the SHA-1 already written: the
        comparison decides."""
        with _with(_Recorder(_proc(-11, out=self.B), _proc(out=self.B))):
            assert verify.disc_image("rvz", tmp_path / "g.rvz", tmp_path / "g.iso")

    def test_other_content(self, tmp_path: Path) -> None:
        with _with(_Recorder(_proc(out=self.A), _proc(out=self.B))):
            checked = verify.disc_image("rvz", tmp_path / "g.rvz", tmp_path / "g.iso")
        assert checked == verify.Failed("the disc in the RVZ is different from the source")

    @pytest.mark.parametrize(
        ("bad", "why"),
        [
            (_proc(1, err="Unable to open"), "dolphin-tool verify of {}: Unable to open"),
            (_proc(1), "dolphin-tool verify of {}: 1"),
            (_proc(), "dolphin-tool verify of {}: did not give the SHA-1"),
            (_proc(out="x" * 40), "dolphin-tool verify of {}: did not give the SHA-1"),
            (_proc(out="a" * 41), "dolphin-tool verify of {}: did not give the SHA-1"),
        ],
    )
    @pytest.mark.parametrize("which", ["g.rvz", "g.iso"])
    def test_no_digest(self, tmp_path: Path, bad: Any, why: str, which: str) -> None:
        good = _proc(out=self.A)
        runs = [bad] if which == "g.rvz" else [good, bad]
        with _with(_Recorder(*runs)):
            checked = verify.disc_image("rvz", tmp_path / "g.rvz", tmp_path / "g.iso")
        assert checked == verify.Failed(why.format(which))

    def test_without_the_source(self, tmp_path: Path) -> None:
        assert verify.disc_image("rvz", tmp_path / "g.rvz") == verify.Failed(
            "the check of an RVZ needs the source file"
        )

    def test_it_does_not_run(self, tmp_path: Path, config_factory: Any) -> None:
        import subprocess

        config_factory({"compress": {"timeout_min": 5}})
        for error, said in (
            (OSError("lost"), "dolphin-tool verify did not run: lost"),
            (subprocess.TimeoutExpired("x", 1), "compress.timeout_min"),
        ):
            with patch("emupipeline.core.exec.subprocess.run", side_effect=error):
                checked = verify.disc_image("rvz", tmp_path / "g.rvz", tmp_path / "g.iso")
            assert not checked and said in str(checked)
            assert str(checked).startswith("dolphin-tool verify")


class TestQuickProblem:
    """Without a decode: empty, an internet page, and a cut file (a bad download)."""

    PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40 + b"IEND\xaeB`\x82"
    JPG = b"\xff\xd8\xff\xe0" + b"x" * 40 + b"\xff\xd9"
    WEBP = b"RIFF" + (44).to_bytes(4, "little") + b"WEBP" + b"x" * 40

    @pytest.mark.parametrize(
        ("data", "problem"),
        [
            (b"", "empty"),
            (b"<html>404</html>", "not a picture"),
            (b"RIFF\x04\0\0\0WAVE", "not a picture"),
            (PNG, None),
            (PNG + b"extra" * 9000, None),
            (PNG[:-8], "cut"),
            (JPG, None),
            (JPG[:-1], "cut"),
            (WEBP, None),
            (WEBP + b"extra", None),
            (WEBP[:-1], "cut"),
            (b"GIF89a", None),
            (b"GIF87a", None),
            (b"BM1234", None),
            (b"\0\0\0\x1cftypavif", None),
        ],
    )
    def test_kinds(self, tmp_path: Path, data: bytes, problem: str | None) -> None:
        (tmp_path / "x").write_bytes(data)
        assert verify.quick_problem(tmp_path / "x") == problem

    def test_unreadable(self, tmp_path: Path) -> None:
        problem = verify.quick_problem(tmp_path / "nothing")
        assert problem and problem.startswith("cannot read it: ")


class TestChdOfADvd:
    """The SHA-1 of the data of a DVD CHD is the one of the ISO: it proves that it is the same disc."""

    def _check(self, tmp_path: Path, *results: Any, source: str = "g.iso") -> Any:
        iso = tmp_path / source
        iso.write_bytes(b"disc")
        rec = _Recorder(_proc(), *results)
        with _with(rec):
            got = verify.disc_image("chd", tmp_path / "g.chd", iso)
        return got, rec.calls

    @staticmethod
    def _info(sha1: str, tag: str = "DVD ") -> Any:
        return _proc(
            out=f"SHA1:         {'0' * 40}\nData SHA1:    {sha1}\nMetadata:     Tag='{tag}'"
        )

    def test_same_disc(self, tmp_path: Path) -> None:
        sha1 = hashlib.sha1(b"disc", usedforsecurity=False).hexdigest()
        got, calls = self._check(tmp_path, self._info(sha1))
        assert got == verify.Verified("same disc as the source (SHA-1)")
        assert calls[1] == (["chdman", "info", "-i", str(tmp_path / "g.chd")], 3600)

    def test_another_disc(self, tmp_path: Path) -> None:
        got, _ = self._check(tmp_path, self._info("1" * 40))
        assert got == verify.Failed("the disc in the CHD is different from the source")

    def test_a_cd_has_no_sha1_to_compare(self, tmp_path: Path) -> None:
        """In a CD CHD the data has a different format (2448 bytes for each sector)."""
        got, _ = self._check(tmp_path, self._info("1" * 40, tag="CHT2"))
        assert got == verify.Verified("chdman verify ok")

    def test_other_sources_are_not_read(self, tmp_path: Path) -> None:
        got, calls = self._check(tmp_path, source="g.cue")
        assert got == verify.Verified("chdman verify ok") and len(calls) == 1

    @pytest.mark.parametrize("code", [0, 1])
    def test_no_answer(self, tmp_path: Path, code: int) -> None:
        got, _ = self._check(tmp_path, _proc(code, err="bad"))
        assert got == verify.Failed("chdman info did not give the SHA-1 of the disc")

    def test_the_time_limit_is_named(self, tmp_path: Path) -> None:
        iso = tmp_path / "g.iso"
        iso.write_bytes(b"disc")

        def slow(cmd: list[str], **kw: Any) -> Any:
            if cmd[1] == "info":
                raise subprocess.TimeoutExpired(cmd, 1)
            return _proc()

        with patch("emupipeline.core.exec.subprocess.run", side_effect=slow):
            got = verify.chd(tmp_path / "g.chd", iso)
        assert isinstance(got, verify.Failed)
        assert str(got).startswith("chdman info: ") and "compress.timeout_min" in str(got)

    def test_a_source_that_went_away(self, tmp_path: Path) -> None:
        with _with(_Recorder(_proc(), self._info("1" * 40))):
            got = verify.chd(tmp_path / "g.chd", tmp_path / "gone.iso")
        assert isinstance(got, verify.Failed)
        assert str(got).startswith("cannot compare with the source: ")
