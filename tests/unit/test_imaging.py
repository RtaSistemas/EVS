"""core/imaging.py: the only place that calls ImageMagick (EVS-WO-003 T4/T5).

Unit: the fixture `programs` simulates `magick`. The real behavior (policy, limits, decode) is in
tests/integration/test_imaging_real.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from emupipeline.core import imaging
from emupipeline.core.verify import Failed, Verified
from tests.conftest import LOOK, measured


@pytest.fixture
def magick(tmp_path: Path, config_factory: Any) -> Path:
    """A false `magick` that the config points to (tools.imagemagick.path)."""
    exe = tmp_path / "bin" / "magick"
    exe.parent.mkdir()
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    config_factory({"tools": {"imagemagick": {"path": str(exe)}}})
    return exe


class TestBinary:
    def test_missing_magick_names_the_install_command(self, config_factory: Any) -> None:
        config_factory({"tools": {"imagemagick": {"path": "/does/not/exist/magick"}}})
        with pytest.raises(imaging.ImagingError, match="emupipeline tools install imagemagick"):
            imaging.run_magick(["-version"])


class TestSafety:
    def test_policy_and_limits_go_in_the_environment(self, magick: Path, programs: Any) -> None:
        imaging.run_magick(["-version"])
        env = programs.envs[-1]
        policy_dir = Path(env["MAGICK_CONFIGURE_PATH"])
        assert (policy_dir / "policy.xml").is_file()
        for key in ("MEMORY", "MAP", "DISK", "TIME", "WIDTH", "HEIGHT", "AREA"):
            assert env[f"MAGICK_{key}_LIMIT"], key

    def test_policy_denies_dangerous_coders(self) -> None:
        text = (imaging.POLICY_DIR / "policy.xml").read_text(encoding="utf-8")
        for coder in ("URL", "HTTPS", "MSL", "MVG", "TEXT", "PS", "PDF", "EPS", "SVG"):
            assert coder in text, coder
        assert 'rights="none" pattern="@*"' in text  # no @file-with-arguments

    def test_parallel_callers_limit_magick_to_one_thread(self, magick: Path, programs: Any) -> None:
        imaging.run_magick(["-version"], parallel=True)
        assert programs.envs[-1]["MAGICK_THREAD_LIMIT"] == "1"
        imaging.run_magick(["-version"])
        assert "MAGICK_THREAD_LIMIT" not in programs.envs[-1]

    def test_limits_come_from_config(
        self, tmp_path: Path, config_factory: Any, programs: Any
    ) -> None:
        exe = tmp_path / "magick"
        exe.write_text("#!/bin/sh\n", encoding="utf-8")
        exe.chmod(0o755)
        config_factory(
            {
                "tools": {"imagemagick": {"path": str(exe)}},
                "imaging": {"limits": {"memory": "512MiB", "time": 30}},
            }
        )
        imaging.run_magick(["-version"])
        env = programs.envs[-1]
        assert (env["MAGICK_MEMORY_LIMIT"], env["MAGICK_TIME_LIMIT"]) == ("512MiB", "30")

    def test_a_save_during_a_run_does_not_change_its_limits(
        self, tmp_path: Path, config_factory: Any, programs: Any
    ) -> None:
        """A save of the Settings in the middle of a run changed its limits."""
        from emupipeline.core.run_context import RunContext, activate

        exe = tmp_path / "magick"
        exe.write_text("#!/bin/sh\n", encoding="utf-8")
        exe.chmod(0o755)
        tools = {"imagemagick": {"path": str(exe)}}
        config_factory({"tools": tools, "imaging": {"limits": {"memory": "512MiB"}}})
        with activate(RunContext.from_current_config()):
            config_factory({"tools": tools, "imaging": {"limits": {"memory": "1GiB"}}})
            imaging.run_magick(["-version"])
            assert programs.envs[-1]["MAGICK_MEMORY_LIMIT"] == "512MiB"
        imaging.run_magick(["-version"])
        assert programs.envs[-1]["MAGICK_MEMORY_LIMIT"] == "1GiB"  # next runs

    @pytest.mark.parametrize("bad", ["relative.png", "-write.png"])
    def test_file_arguments_must_be_absolute(self, bad: str) -> None:
        with pytest.raises(ValueError, match="absolute"):
            imaging.file_arg(Path(bad))

    def test_output_format_is_explicit(self, tmp_path: Path) -> None:
        assert imaging.file_arg(tmp_path / "x.tmp", fmt="webp") == f"webp:{tmp_path / 'x.tmp'}"


class TestIdentify:
    def test_reads_format_and_size(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        img = tmp_path / "a.png"
        img.write_bytes(b"x")
        programs.on("magick", out="PNG 640 480\n")
        assert imaging.identify(img) == imaging.ImageInfo("PNG", 640, 480)
        cmd = programs.called("magick")[-1]
        assert cmd[1:4] == ["identify", "-ping", "-format"]  # only the header
        assert cmd[-1] == f"{img}[0]"

    def test_unreadable_image(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        programs.on("magick", lambda cmd: (1, "", "identify: no decode delegate"))
        with pytest.raises(imaging.ImagingError, match="no decode delegate"):
            imaging.identify(tmp_path / "a.png")


class TestDecodeCheck:
    def test_full_decode_with_warnings_as_errors(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        img = tmp_path / "a.webp"
        img.write_bytes(b"x")
        programs.on("magick", out="WEBP 10 20\n")
        assert imaging.decode_check(img) == Verified("WEBP 10x20")
        cmd = programs.called("magick")[-1]
        assert "-regard-warnings" in cmd
        assert cmd[-1] == "null:"

    def test_truncated_image_fails(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        programs.on("magick", lambda cmd: (1, "", "magick: corrupt image `a.webp'"))
        result = imaging.decode_check(tmp_path / "a.webp")
        assert isinstance(result, Failed)
        assert "corrupt image" in str(result)

    def test_warning_with_exit_zero_fails(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        """Cut JPEG: ImageMagick only gives a warning and ends with 0, also with -regard-warnings."""
        programs.on(
            "magick",
            lambda cmd: (0, "JPEG 64 64\n", "magick: Corrupt JPEG data: premature end of data"),
        )
        result = imaging.decode_check(tmp_path / "a.jpg")
        assert isinstance(result, Failed)
        assert "premature end" in str(result)

    def test_timeout_is_a_failure(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        import subprocess

        def hang(cmd: list[str]) -> None:
            raise subprocess.TimeoutExpired(cmd, 300)

        programs.on("magick", hang)
        result = imaging.decode_check(tmp_path / "a.webp")
        assert isinstance(result, Failed)
        assert "did not run" in str(result)

    def test_missing_magick_is_a_failure_not_a_pass(
        self, config_factory: Any, tmp_path: Path
    ) -> None:
        config_factory({"tools": {"imagemagick": {"path": "/does/not/exist/magick"}}})
        result = imaging.decode_check(tmp_path / "a.webp")
        assert isinstance(result, Failed)
        assert "tools install imagemagick" in str(result)

    def test_verify_image_is_the_same_check(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        from emupipeline.core import verify

        programs.on("magick", out="PNG 1 1\n")
        assert verify.image(tmp_path / "a.png") == Verified("PNG 1x1")


class TestToWebp:
    def test_command(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        src, out = tmp_path / "a.png", tmp_path / "a.webp.tmp"
        imaging.to_webp(src, out, quality=85)
        cmd = programs.called("magick")[-1]
        assert cmd[1] == str(src) + "[0]"
        assert cmd[cmd.index("-quality") : cmd.index("-quality") + 2] == ["-quality", "85"]
        # The transparency stays (logos): no white background painted below it.
        assert "-alpha" not in cmd and "-background" not in cmd
        assert cmd[-1] == f"webp:{out}"

    @pytest.mark.parametrize(
        ("head", "size", "lossy", "lossless", "kept"),
        [
            (b"\x89PNG", 1000, 351, 350, 350),  # flat color: lossless is smaller and perfect
            (b"\x89PNG", 1000, 351, 351, 351),  # equal: the first one stays
            (b"\x89PNG", 1000, 350, None, 350),  # already much smaller: it does not try
            (b"\xff\xd8", 1000, 900, None, 900),  # photo in JPEG: lossless is always larger
        ],
    )
    def test_the_smaller_of_lossy_and_lossless(  # noqa: PLR0913 — the sizes of the case
        self, magick: Path, programs: Any, tmp_path: Path, head: bytes, size: int,
        lossy: int, lossless: int | None, kept: int,
    ) -> None:  # fmt: skip
        src, out = tmp_path / "a.png", tmp_path / "o"
        src.write_bytes(head.ljust(size, b"x"))

        def encode(cmd: list[str]) -> Any:
            if cmd[-1].startswith("webp:"):
                whole = cmd[1:-1] == [f"{src}[0]", "-auto-orient", "-define", "webp:lossless=true"]
                assert whole or "-quality" in cmd
                assert not (whole and lossless is None)
                data = b"L" * (lossless or 0) if whole else b"q" * lossy
                Path(cmd[-1][5:]).write_bytes(data)
            return (0, "sRGB\n", "")

        programs.on("magick", encode)
        imaging.to_webp(src, out, quality=85, parallel=True)
        assert out.stat().st_size == kept
        assert out.read_bytes()[:1] == (b"L" if kept == lossless != lossy else b"q")
        assert sorted(p.name for p in tmp_path.iterdir() if p.is_file()) == ["a.png", "o"]
        assert all(env["MAGICK_THREAD_LIMIT"] == "1" for env in programs.envs)

    def test_failure_raises_with_stderr(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        programs.on("magick", lambda cmd: (1, "", "improper image header"))
        with pytest.raises(imaging.ImagingError, match="improper image header"):
            imaging.to_webp(tmp_path / "a.png", tmp_path / "o", quality=80)


def test_no_pillow_import_during_image_checks(magick: Path, programs: Any, tmp_path: Path) -> None:
    """The check of a picture does not depend on Pillow (WO-003 T5)."""
    from emupipeline.core import verify

    programs.on("magick", out="PNG 1 1\n")
    with patch.dict("sys.modules", {"PIL": None, "PIL.Image": None}):
        assert verify.image(tmp_path / "a.png")


class TestRmse:
    def test_parses_normalized_rmse(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        # `compare` ends with 1 when the pictures are different: it is not an error.
        programs.on("magick", lambda cmd: (1, "", "1234.5 (0.0188)"))
        assert imaging.rmse(tmp_path / "a.png", tmp_path / "b.png") == pytest.approx(0.0188)
        cmd = programs.called("magick")[-1]
        assert cmd[1:4] == ["compare", "-metric", "RMSE"]
        assert cmd[-1] == "null:"

    def test_identical_images(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        programs.on("magick", lambda cmd: (0, "", "0 (0)"))
        assert imaging.rmse(tmp_path / "a.png", tmp_path / "a.png") == 0.0

    def test_real_error(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        programs.on("magick", lambda cmd: (2, "", "compare: image widths or heights differ"))
        with pytest.raises(imaging.ImagingError, match="differ"):
            imaging.rmse(tmp_path / "a.png", tmp_path / "b.png")


def _file(tmp_path: Path) -> Path:
    return tmp_path / "a.png"


class TestCommandContract:
    """Exact command, parallel, text, and time limit (mutants of T15 survived)."""

    @pytest.mark.parametrize(
        "case",
        [
            (
                lambda p, par: imaging.identify(p, parallel=par),
                lambda p: ["identify", "-ping", "-format", "%m %w %h\n", f"{p}[0]"],
                (0, "PNG 10 20\n", ""),
            ),
            (
                lambda p, par: imaging.decode_check(p, parallel=par),
                lambda p: ["-regard-warnings", str(p), "-format", "%m %w %h\n", "-write",
                           "info:-", "null:"],  # fmt: skip
                (0, "PNG 10 20\n", ""),
            ),
            (
                lambda p, par: imaging.to_webp(p, p.with_suffix(".o"), quality=85, parallel=par),
                lambda p: [f"{p}[0]", "-auto-orient", "-quality", "85", "-define", "webp:use-sharp-yuv=true",
                           "-define", "webp:method=4",
                           f"webp:{p.with_suffix('.o')}"],  # fmt: skip
                (0, "", ""),
            ),
            (
                lambda p, par: imaging.apply(
                    p, p.with_suffix(".o"), __import__("emupipeline.core.presets").core.presets
                    .parse(["strip"]), fmt="png", parallel=par),
                lambda p: [f"{p}[0]", "-auto-orient", "+profile", "!icc,*", "+set", "comment",
                           f"png:{p.with_suffix('.o')}"],
                (0, "", ""),
            ),
        ],
    )  # fmt: skip
    @pytest.mark.parametrize("parallel", [False, True])
    def test_one_call(
        self, magick: Path, programs: Any, tmp_path: Path, case: Any, parallel: bool
    ) -> None:
        call, args, answer = case
        programs.on("magick", lambda cmd: answer)
        p = _file(tmp_path)
        call(p, parallel)
        assert programs.calls[-1][1:] == args(p)
        assert ("MAGICK_THREAD_LIMIT" in programs.envs[-1]) is parallel
        kw = programs.kwargs[-1]
        assert kw["timeout"] == 300 + imaging.GRACE_S
        assert kw["text"] is True  # only the raw pixels of the triage come as bytes

    def test_default_is_not_parallel(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        from emupipeline.core import presets

        p = _file(tmp_path)
        programs.on("magick", lambda cmd: measured(cmd) or (0, "PNG 1 1\n", ""))
        imaging.identify(p)
        imaging.decode_check(p)
        imaging.to_webp(p, p, quality=1)
        imaging.measure(p)
        imaging.apply(p, p, presets.parse(["strip"]), fmt="png")
        assert all("MAGICK_THREAD_LIMIT" not in env for env in programs.envs)

    @pytest.mark.parametrize("parallel", [False, True])
    def test_measure_two_calls(
        self, magick: Path, programs: Any, tmp_path: Path, parallel: bool
    ) -> None:
        p = _file(tmp_path)
        programs.on("magick", lambda cmd: measured(cmd, size=(40, 200), colors=40, spread=0.25,
                    contrast=0.75, sharpness=0.5, hard=True))  # fmt: skip
        stats = imaging.measure(p, parallel=parallel)
        assert stats == imaging.ImageStats(
            "PNG", 40, 200, 40, 0.25, 0.75, 0.5, hard_edges=True, look=LOOK
        )
        flat = ["-background", "#808080", "-alpha", "remove", "-alpha", "off",
                "-colorspace", "sRGB"]  # fmt: skip

        def blurred(sigma: str) -> list[str]:
            return ["(", "+clone", "(", "+clone", "-blur", sigma, ")", "-metric", "RMSE",
                    "-compare", "-format", "%[distortion] ", "-write", "info:-", "+delete",
                    ")"]  # fmt: skip

        first, second = (c[1:] for c in programs.calls)
        assert first == [
            f"{p}[0]", "-auto-orient", "-format", "%m %w %h ", "-write", "info:-",
            "(", "+clone", "-sample", "512x512>", *flat, "-format", "%k ", "-write", "info:-",
            "+delete", ")", "-resize", "512x512>", *flat,
            "(", "+clone", "-colorspace", "gray", "-format",
            "%[fx:standard_deviation] %[fx:maxima-minima] ", "-write", "info:-",
            *blurred("0x1"), *blurred("0x2"), "+delete", ")",
            "-resize", "16x16!", "-channel", "RGB", "-separate", "-append", "-depth", "8",
            "gray:-",
        ]  # fmt: skip
        assert second == [f"{p}[0]", "-auto-orient", "-sample", "40x128!", *flat,
                          "-colorspace", "gray", "-depth", "8", "gray:-"]  # fmt: skip
        assert [("MAGICK_THREAD_LIMIT" in e) for e in programs.envs] == [parallel] * 2
        assert [k["text"] for k in programs.kwargs] == [False] * 2

    def test_size_limits_come_from_config(
        self, tmp_path: Path, config_factory: Any, programs: Any
    ) -> None:
        exe = tmp_path / "magick"
        exe.write_text("#!/bin/sh\n", encoding="utf-8")
        exe.chmod(0o755)
        config_factory({"tools": {"imagemagick": {"path": str(exe)}},
                        "imaging": {"limits": {"width": 1234, "height": 4321}}})  # fmt: skip
        imaging.run_magick(["-version"])
        env = programs.envs[-1]
        assert (env["MAGICK_WIDTH_LIMIT"], env["MAGICK_HEIGHT_LIMIT"]) == ("1234", "4321")


class TestExactResults:
    """Messages, limits, and edge cases of the answers of magick."""

    def test_missing_binary_message_has_the_reason(self, config_factory: Any) -> None:
        config_factory({"tools": {"imagemagick": {"path": "/does/not/exist/magick"}}})
        with pytest.raises(imaging.ImagingError) as info:
            imaging.run_magick(["-version"])
        from emupipeline.tools.locate import tool_status

        note = tool_status("imagemagick", with_version=False).binaries["magick"].note
        assert note
        assert str(info.value) == (
            f"Cannot find ImageMagick 7 (magick). {note}. {imaging.INSTALL_HINT}"
        )

    def test_missing_binary_without_a_reason_has_no_double_space(
        self, config_factory: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config_factory()
        monkeypatch.setattr("emupipeline.tools.locate.shutil.which", lambda name: None)
        with pytest.raises(imaging.ImagingError) as info:
            imaging.run_magick(["-version"])
        assert str(info.value) == f"Cannot find ImageMagick 7 (magick). {imaging.INSTALL_HINT}"

    @pytest.mark.parametrize(
        ("answer", "expected"),
        [
            ((1, "output  on\nstdout", ""), "output on stdout"),
            ((3, "", ""), "magick stopped with code 3"),
            ((1, "", "x" * 400), "x" * 300),
        ],
    )
    def test_error_text(
        self, magick: Path, programs: Any, tmp_path: Path, answer: Any, expected: str
    ) -> None:
        programs.on("magick", lambda cmd: answer)
        with pytest.raises(imaging.ImagingError) as info:
            imaging.identify(_file(tmp_path))
        assert str(info.value) == expected

    def test_decode_check_without_info_line(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        programs.on("magick", lambda cmd: (0, "", ""))
        assert imaging.decode_check(_file(tmp_path)) == Verified("? ?x?")

    @pytest.mark.parametrize(("err", "value"), [("9 (1.5e-05)", 1.5e-05), ("9 (2E-03)", 2e-03)])
    def test_rmse_exponent(
        self, magick: Path, programs: Any, tmp_path: Path, err: str, value: float
    ) -> None:
        programs.on("magick", lambda cmd: (1, "", err))
        assert imaging.rmse(_file(tmp_path), _file(tmp_path)) == pytest.approx(value)

    def test_rmse_exit_two_is_an_error_even_with_a_number(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        programs.on("magick", lambda cmd: (2, "", "failed (0.5)"))
        with pytest.raises(imaging.ImagingError, match=r"failed \(0.5\)"):
            imaging.rmse(_file(tmp_path), _file(tmp_path))


@pytest.mark.parametrize(
    ("call", "out"),
    [
        (imaging.identify, "PNG 10 20\nPNG 10 20\n"),  # one more frame
    ],
)
def test_extra_output_is_ignored(
    magick: Path, programs: Any, tmp_path: Path, call: Any, out: str
) -> None:
    """Only the first line counts: one more frame does not stop the read."""
    programs.on("magick", lambda cmd: (0, out, "") if cmd[1] == "identify" else (0, "0.1", ""))
    assert call(_file(tmp_path)).width in (10, 8)


class TestProgramFailures:
    """A timeout, or a program that does not start, becomes an ImagingError (one error for the
    caller)."""

    @pytest.mark.parametrize(
        "boom",
        [__import__("subprocess").TimeoutExpired(["magick"], 300), OSError("no magick")],
    )
    def test_apply_and_to_webp(
        self, magick: Path, programs: Any, tmp_path: Path, boom: Exception
    ) -> None:
        from emupipeline.core import presets

        def fail(cmd: list[str]) -> Any:
            raise boom

        programs.on("magick", fail)
        with pytest.raises(imaging.ImagingError, match="magick did not run"):
            imaging.to_webp(tmp_path / "a.png", tmp_path / "o", quality=80)
        with pytest.raises(imaging.ImagingError, match="magick did not run"):
            imaging.apply(tmp_path / "a.png", tmp_path / "o", presets.parse(["strip"]), fmt="png")


def _expand_like_magick(arg: str) -> str:
    """What ImageMagick does with a name: `%d`/`%o`/`%x` become the number of the scene."""
    import re as _re

    return _re.sub(r"%(\d*)[dox]", lambda m: "0".zfill(int(m.group(1) or 1)), arg)


class TestPercentInNames:
    """`50%d off.png`: magick read `500 off.png` and wrote to an incorrect name."""

    @staticmethod
    def _paths_in(calls: list[list[str]]) -> list[str]:
        return [a for c in calls for a in c[1:] if "/" in a]

    def test_file_arg_refuses_a_percent(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="%"):
            imaging.file_arg(tmp_path / "50%d off.png")
        with pytest.raises(ValueError, match="%"):
            imaging.file_arg(tmp_path / "50%d off.png", fmt="png")
        assert imaging.file_arg(tmp_path / "50d off.png") == str(tmp_path / "50d off.png")

    @pytest.mark.parametrize(
        "call",
        [
            lambda p, o: imaging.identify(p),
            lambda p, o: imaging.decode_check(p),
            lambda p, o: imaging.measure(p),
            lambda p, o: imaging.rmse(p, p),
            lambda p, o: imaging.to_webp(p, o, quality=80),
            lambda p, o: imaging.apply(
                p, o, __import__("emupipeline.core.presets").core.presets.parse(["strip"]),
                fmt="png"),
        ],
    )  # fmt: skip
    @pytest.mark.parametrize("where", ["50%d off", "folder 100%x/50%o off"])
    def test_no_path_argument_has_a_percent(
        self, magick: Path, programs: Any, tmp_path: Path, call: Any, where: str
    ) -> None:
        src = tmp_path / "imgs" / f"{where}.png"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b"contents of the user")
        seen: list[bytes] = []

        def answer(cmd: list[str]) -> Any:
            for a in cmd[1:]:
                if "/" in a and ":" not in a.split("/")[0]:
                    seen.append(Path(a.split("[")[0]).read_bytes())
            if known := measured(cmd, colors=9):
                return known
            if cmd[1] == "compare":
                return (0, "", "0 (0)")
            if cmd[-1].startswith(("webp:", "png:")):
                Path(cmd[-1].split(":", 1)[1]).write_bytes(b"output")
            return (0, "PNG 8 6 40 0.5 0.2\n" if cmd[1] == "identify" else "0.1", "")

        programs.on("magick", answer)
        out = src.with_suffix(".out")
        call(src, out)
        paths = self._paths_in(programs.called("magick"))
        assert paths and all("%" not in a for a in paths), paths
        assert seen and set(seen) == {b"contents of the user"}  # it read the correct file
        assert src.read_bytes() == b"contents of the user"
        if out.exists():
            assert out.read_bytes() == b"output"
            assert sorted(p.name for p in out.parent.iterdir()) == sorted([src.name, out.name])

    def test_end_to_end_with_fake_magick(
        self, fake_magick: Any, programs: Any, tmp_path: Path, config_factory: Any
    ) -> None:
        """The false magick expands `%d` as the real one: the correct picture goes to the
        destination."""
        from emupipeline.core.transaction import atomic_write

        config_factory()

        def expanding(cmd: list[str]) -> Any:
            return fake_magick([cmd[0], *(_expand_like_magick(a) for a in cmd[1:])])

        programs.on("magick", expanding)
        tmp_path = tmp_path / "imgs"
        tmp_path.mkdir()
        src = tmp_path / "50%d off.png"
        src.write_bytes(b"PNG right")
        (tmp_path / "500 off.png").write_bytes(b"PNG wrong")
        dest = tmp_path / "50%d off.out.png"
        from emupipeline.core import presets

        with atomic_write(dest) as tmp:
            imaging.apply(src, tmp, presets.parse(["strip"]), fmt="png")
        assert dest.read_bytes() == b"PNG right"
        assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
            ["50%d off.png", "500 off.png", "50%d off.out.png"]
        )
        assert imaging.decode_check(src) == Verified("WEBP 10x10")

    def test_failure_leaves_no_output_and_cleans_the_private_folder(
        self, magick: Path, programs: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import tempfile

        private = tmp_path / "private"
        private.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(private))
        tmp_path = tmp_path / "imgs"
        tmp_path.mkdir()
        src = tmp_path / "50%d.png"
        src.write_bytes(b"x")

        def fail(cmd: list[str]) -> Any:
            Path(cmd[-1].split(":", 1)[1]).write_bytes(b"half")
            return (1, "", "broke")

        programs.on("magick", fail)
        with pytest.raises(imaging.ImagingError, match="broke"):
            imaging.to_webp(src, tmp_path / "50%d.webp", quality=80)
        assert sorted(p.name for p in tmp_path.iterdir()) == ["50%d.png"]
        assert list(private.iterdir()) == []

    def test_link_impossible_falls_back_to_a_copy(
        self, magick: Path, programs: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import os

        def no_link(a: Any, b: Any) -> None:
            raise OSError(18, "Invalid cross-device link")

        monkeypatch.setattr(os, "link", no_link)
        src = tmp_path / "50%d.png"
        src.write_bytes(b"original")
        seen: list[bytes] = []
        programs.on(
            "magick",
            lambda cmd: (
                seen.append(Path(cmd[-1].removesuffix("[0]")).read_bytes()) or (0, "PNG 1 2\n", "")
            ),
        )
        assert imaging.identify(src) == imaging.ImageInfo("PNG", 1, 2)
        assert seen == [b"original"]

    def test_hard_link_is_preferred(
        self, magick: Path, programs: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import shutil

        def no_copy(*a: Any, **k: Any) -> None:
            raise AssertionError("it made a copy, not a link")

        monkeypatch.setattr(shutil, "copyfile", no_copy)
        monkeypatch.setattr(shutil, "copy2", no_copy)
        monkeypatch.setattr(shutil, "copy", no_copy)
        import tempfile

        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # same disk: a link is possible
        src = tmp_path / "50%d.png"
        src.write_bytes(b"original")
        inodes: list[int] = []
        programs.on(
            "magick",
            lambda cmd: (
                inodes.append(Path(cmd[-1].removesuffix("[0]")).stat().st_ino)
                or (0, "PNG 1 2\n", "")
            ),
        )
        imaging.identify(src)
        assert inodes == [src.stat().st_ino]

    def test_relative_symlink_is_linked_to_its_target(
        self, magick: Path, programs: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The step organize_images makes relative symbolic links: the hard link must be to the
        target."""
        import tempfile

        private = tmp_path / "private"
        private.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(private))  # same disk: hard link
        (tmp_path / "a").mkdir()
        real = tmp_path / "a" / "real.png"
        real.write_bytes(b"picture of the target")
        (
            private / "a"
        ).mkdir()  # the ../a/real.png seen from the temporary folder: a different file
        (private / "a" / "real.png").write_bytes(b"other file")
        (tmp_path / "b 50%d").mkdir()
        src = tmp_path / "b 50%d" / "x%d.png"
        src.symlink_to(Path("..") / "a" / "real.png")
        staged: list[Path] = []

        def copy_input(cmd: list[str]) -> Any:
            # Reads the input as magick does: a broken or incorrect link is found here.
            given = Path(cmd[1].removesuffix("[0]"))
            staged.append(given)
            Path(cmd[-1].split(":", 1)[1]).write_bytes(given.read_bytes())
            return (0, "", "")

        programs.on("magick", copy_input)
        dest = tmp_path / "out" / "x%d.webp"
        dest.parent.mkdir()
        imaging.to_webp(src, dest, quality=80)
        assert dest.read_bytes() == b"picture of the target"
        assert staged[0].parent.parent == private and "%" not in str(staged[0])
        assert src.is_symlink() and src.readlink() == Path("..") / "a" / "real.png"
        assert real.read_bytes() == b"picture of the target"

    def test_neither_link_nor_copy_is_a_clear_refusal(
        self, magick: Path, programs: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import os

        def boom(*a: Any, **k: Any) -> None:
            raise OSError(13, "Permission denied")

        monkeypatch.setattr(os, "link", boom)
        monkeypatch.setattr("shutil.copyfile", boom)
        src = tmp_path / "50%d.png"
        src.write_bytes(b"x")
        with pytest.raises(imaging.ImagingError) as info:
            imaging.identify(src)
        assert str(info.value) == (
            "magick does not read a name with %, and it was not possible to link or copy "
            f"{src}: [Errno 13] Permission denied"
        )
        assert programs.called("magick") == []
        result = imaging.decode_check(src)
        assert isinstance(result, Failed) and "name with %" in result.reason

    def test_private_folder_with_a_percent_is_refused(
        self, magick: Path, programs: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import tempfile

        bad = tmp_path / "tmp%d"
        bad.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(bad))
        src = tmp_path / "50%d.png"
        src.write_bytes(b"x")
        with pytest.raises(imaging.ImagingError) as info:
            imaging.identify(src)
        (private,) = info.value.args[0].split(" ")[3:4]
        assert private.startswith(f"{bad}/emupipeline-magick-")
        assert str(info.value) == (
            f"the temporary folder {private} has a %: magick does not read names with % "
            f"(50%d.png); select a different folder in TMPDIR"
        )
        assert programs.called("magick") == []
        assert list(bad.iterdir()) == []

    def test_names_without_percent_are_used_as_they_are(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        src = tmp_path / "a.png"
        imaging.to_webp(src, tmp_path / "a.webp", quality=80)
        assert programs.called("magick")[-1][1] == f"{src}[0]"
        assert programs.called("magick")[-1][-1] == f"webp:{tmp_path / 'a.webp'}"

    def test_each_file_gets_its_own_private_name(
        self, magick: Path, programs: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import tempfile

        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        a, b = tmp_path / "a%d.p%ng", tmp_path / "b%d.p%ng"
        a.write_bytes(b"A")
        b.write_bytes(b"B")
        seen: list[tuple[str, bytes]] = []

        def answer(cmd: list[str]) -> Any:
            for arg in cmd[2:-1]:
                if "/" in arg:
                    seen.append((Path(arg).name, Path(arg).read_bytes()))
            return (0, "", "0 (0)")

        programs.on("magick", answer)
        imaging.rmse(a, b)
        assert [c for _, c in seen[-2:]] == [b"A", b"B"]
        assert [n for n, _ in seen[-2:]] == ["1.png", "2.png"]  # without the % of the extension
        assert (a.read_bytes(), b.read_bytes()) == (b"A", b"B")
        parent = Path([x for x in programs.calls[-1] if "1.png" in x][0]).parent
        assert parent.parent == tmp_path and parent.name.startswith("emupipeline-magick-")
        assert not parent.exists()

    def test_output_that_cannot_be_moved_is_an_imaging_error(
        self, magick: Path, programs: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import shutil

        def no_move(a: Any, b: Any) -> None:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(shutil, "move", no_move)
        dest = tmp_path / "50%d.webp"
        with pytest.raises(imaging.ImagingError) as info:
            imaging.to_webp(tmp_path / "a.png", dest, quality=80)
        assert str(info.value) == (f"cannot write {dest}: [Errno 28] No space left on device")


class TestResize:
    @pytest.mark.parametrize("parallel", [False, True])
    def test_command(self, magick: Path, programs: Any, tmp_path: Path, parallel: bool) -> None:
        src, out = tmp_path / "a.png", tmp_path / "b.png"
        imaging.resize(src, out, "50%", parallel=parallel)
        assert programs.calls[-1][1:] == [f"{src}[0]", "-resize", "50%", f"png:{out}"]
        assert ("MAGICK_THREAD_LIMIT" in programs.envs[-1]) is parallel
        imaging.resize(src, out, "10x10!", fmt="webp")
        assert programs.calls[-1][1:] == [f"{src}[0]", "-resize", "10x10!", f"webp:{out}"]
        assert "MAGICK_THREAD_LIMIT" not in programs.envs[-1]

    def test_failure_raises(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        programs.on("magick", lambda cmd: (1, "", "bad"))
        with pytest.raises(imaging.ImagingError, match="bad"):
            imaging.resize(tmp_path / "a.png", tmp_path / "b.png", "50%")

    def test_percent_names(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        src, out = tmp_path / "x" / "50%d.png", tmp_path / "x" / "50%d.out"
        src.parent.mkdir()
        src.write_bytes(b"a")

        def answer(cmd: list[str]) -> None:
            Path(cmd[-1].split(":", 1)[1]).write_bytes(b"b")

        programs.on("magick", answer)
        imaging.resize(src, out, "50%")
        assert all("%" not in a for a in programs.calls[-1][1:] if "/" in a)
        assert out.read_bytes() == b"b"


class TestMeasure:
    def _measure(self, programs: Any, tmp_path: Path, **values: Any) -> imaging.ImageStats:
        programs.on("magick", lambda cmd: measured(cmd, **values))
        return imaging.measure(_file(tmp_path))

    @pytest.mark.parametrize(("colors", "calls"), [(4096, 2), (4097, 1)])
    def test_edges_are_read_only_with_few_colors(
        self, programs: Any, magick: Path, tmp_path: Path, colors: int, calls: int
    ) -> None:
        stats = self._measure(programs, tmp_path, colors=colors, hard=True, size=(30, 30))
        assert stats.colors == colors and stats.hard_edges is (calls == 2)
        assert len(programs.calls) == calls

    def test_sharpness_is_fine_over_coarse_detail(
        self, programs: Any, magick: Path, tmp_path: Path
    ) -> None:
        for coarse, expected in (
            (b"0.4", 0.5),
            (b"0.0", 0.0),
        ):  # smooth: 0, without a division by zero
            out = b"PNG 9 9 9999 0.1 0.2 0.2 " + coarse + b" " + LOOK
            programs.on("magick", lambda cmd, out=out: (0, out, b""))
            assert imaging.measure(_file(tmp_path)).sharpness == expected

    @pytest.mark.parametrize(
        ("answer", "said"),
        [
            ((1, b"", b" \xffbad\n"), "\ufffdbad"),
            ((1, b"PNG 9 9 9999 0 0 0 0 " + LOOK, b"e" * 300), "e" * 200),
            ((0, b"PNG 9 9 " + LOOK, b""), "magick did not give the size"),
        ],
    )
    def test_failures(
        self, programs: Any, magick: Path, tmp_path: Path, answer: Any, said: str
    ) -> None:
        programs.on("magick", lambda cmd: answer)
        with pytest.raises(imaging.ImagingError) as info:
            imaging.measure(_file(tmp_path))
        assert str(info.value) == said

    @pytest.mark.parametrize(
        ("answer", "said"),
        [((1, bytes(100), b"e" * 300), "e" * 200), ((1, b"", b" \xffx\n"), "\ufffdx"),
         ((0, b"", b""), "")],
    )  # fmt: skip
    def test_failure_reading_the_edges(
        self, programs: Any, magick: Path, tmp_path: Path, answer: Any, said: str
    ) -> None:
        programs.on("magick", lambda cmd: measured(cmd, colors=9) if "-separate" in cmd else answer)
        with pytest.raises(imaging.ImagingError) as info:
            imaging.measure(_file(tmp_path))
        assert str(info.value) == said


def test_edges_are_read_line_by_line(
    programs: Any, magick: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[bytes]] = []
    monkeypatch.setattr(imaging, "_hard_lines", lambda lines: bool(seen.append(lines)))
    programs.on("magick", lambda cmd: measured(cmd, size=(4, 2), colors=9)
                if "-separate" in cmd else (0, b"abcdefgh", b""))  # fmt: skip
    imaging.measure(_file(tmp_path))
    assert seen == [[b"abcd", b"efgh"]]


def _bars(*widths_and_tones: tuple[int, int]) -> bytes:
    return b"".join(bytes([tone]) * width for width, tone in widths_and_tones)


class TestHardLines:
    """Pixel art × gray photo, PNG of 256 colors, and logo with a soft edge (step image_triage,
    real)."""

    @pytest.mark.parametrize(
        ("line", "hard"),
        [
            (_bars((3, 0), (4, 200), (5, 90)) * 4, True),
            (
                _bars((3, 0), (1, 100), (4, 200), (1, 100)) * 4,
                False,
            ),  # an intermediate tone on each edge
            (_bars((1, 0), (1, 60), (1, 120), (1, 60)) * 9, False),  # photo: nothing is smooth
            (_bars((8, 0), (4, 200), (8, 90)) * 4, True),  # enlarged 4 times
            (_bars((60, 0), (61, 200), (60, 0)) * 5, False),  # only three areas: a rectangle
            (bytes(99), False),
        ],
    )
    def test_by_line(self, line: bytes, hard: bool) -> None:
        assert imaging._hard_lines([line] * 3) is hard

    def test_few_changes_count_the_enlarged_pixel(self) -> None:
        """Enlarged 10 times, it has a tenth of the changes for each pixel: it is still pixel art."""
        line = _bars((3, 0), (4, 200), (26, 90)) * 3
        big = b"".join(bytes([t]) * 10 for t in line)
        assert imaging._hard_lines([line]) and imaging._hard_lines([big])

    @pytest.mark.parametrize(("width", "hard"), [(1024, True), (1025, False)])
    def test_larger_than_any_console(self, width: int, hard: bool) -> None:
        line = (_bars((3, 0), (4, 200), (5, 90)) * 90)[:width]
        assert imaging._hard_lines([bytes(width), line]) is hard

    def test_a_large_picture_enlarged_by_a_whole_number(self) -> None:
        assert imaging._hard_lines([_bars((6, 0), (4, 200), (2, 90)) * 90])

    @pytest.mark.parametrize(("slight", "hard"), [(1, True), (2, False)])
    def test_a_gradient_is_not_pixel_art(self, slight: int, hard: bool) -> None:
        """20 changes: one of 3 levels (5%) passes; two do not."""
        tones = [0, 3] + ([6] if slight == 2 else [])
        while len(tones) < 21:
            tones.append(200 if tones[-1] < 150 else 100)
        line = _bars(*((2 + n % 2, t) for n, t in enumerate(tones)))
        assert imaging._hard_lines([line]) is hard

    def test_a_gradient_enlarged_twice_is_pixel_art(self) -> None:
        assert imaging._hard_lines([_bars(*((2, 3 * n) for n in range(21)))])

    @pytest.mark.parametrize(("changes", "hard"), [(15, True), (14, False)])
    def test_the_least_drawing(self, changes: int, hard: bool) -> None:
        """One thousand pixels: 15 changes of color are a drawing; 14 are not."""
        bars = [(7 + n % 2, 200 * (n % 2)) for n in range(changes)]
        used = sum(w for w, _ in bars)
        line = _bars(*bars, (1000 - used, 200 * (changes % 2)))
        assert imaging._hard_lines([line]) is hard

    def test_a_step_of_four_levels_is_not_slight(self) -> None:
        assert imaging._hard_lines([_bars(*((2 + n % 2, 4 * n) for n in range(21)))])


class TestHalfTones:
    @pytest.mark.parametrize(("soft", "few"), [(2, True), (3, False)])
    def test_share_among_all_edges(self, soft: int, few: bool) -> None:
        """Edges without a smooth area on the two sides: up to 40% with an intermediate tone."""
        lines = [bytes([9, 0, 50, 100, 109])] * soft + [bytes([9, 0, 0, 100, 109])] * (5 - soft)
        assert imaging._few_half_tones(lines) is few

    @pytest.mark.parametrize(("soft", "few"), [(1, True), (2, False)])
    def test_share_between_flat_areas(self, soft: int, few: bool) -> None:
        """Between two smooth areas (the soft edge of a logo): up to 25%."""
        lines = [bytes([0, 0, 50, 100, 100])] * soft + [bytes([0, 0, 0, 100, 100])] * (
            4 if soft == 1 else 5
        )
        assert imaging._few_half_tones(lines[: 4 if soft == 1 else 7]) is few

    def test_flat_areas_are_not_edges(self) -> None:
        soft = [bytes([9, 0, 50, 100, 109])] * 3 + [bytes([9, 0, 0, 100, 109])] * 2
        assert not imaging._few_half_tones([*soft, *[bytes([200] * 5)] * 9])

    def test_flat_on_one_side_only_is_not_between_flat_areas(self) -> None:
        lines = [bytes([9, 0, 50, 100, 100]), bytes([0, 0, 50, 100, 109])]
        assert imaging._few_half_tones([*lines, *[bytes([9, 0, 0, 100, 109])] * 3])

    @pytest.mark.parametrize(
        ("middle", "few"),
        [(4, False), (3, True), (96, False), (97, True), (0, True), (100, True)],
    )
    def test_what_a_half_tone_is(self, middle: int, few: bool) -> None:
        for a, c in ((0, 100), (100, 0)):
            assert imaging._few_half_tones([bytes([a, a, middle, c, c])]) is few

    @pytest.mark.parametrize(("tone", "few"), [(31, True), (32, False)])
    def test_what_an_edge_is(self, tone: int, few: bool) -> None:
        assert imaging._few_half_tones([bytes([0, 0, 15, tone, tone])]) is few


class TestTimeLimit:
    """imaging.limits.time is really used (before, a fixed 300 s killed magick first)."""

    @pytest.mark.parametrize(("time", "timeout", "env"), [(900, 930, "900"), (0, None, "0")])
    def test_comes_from_the_config(
        self,
        magick: Path,
        programs: Any,
        config_factory: Any,
        time: int,
        timeout: int | None,
        env: str,
    ) -> None:
        config_factory(
            {"imaging": {"limits": {"time": time}}, "tools": {"imagemagick": {"path": str(magick)}}}
        )
        imaging.run_magick(["-version"])
        assert programs.kwargs[-1]["timeout"] == timeout
        assert programs.envs[-1]["MAGICK_TIME_LIMIT"] == env


def _png(*chunks: bytes) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks)


def _webp(flags: int, kind: bytes = b"VP8X") -> bytes:
    return b"RIFF\0\0\0\0WEBP" + kind + b"\x0a\0\0\0" + bytes([flags]) + bytes(9)


class TestIsAnimated:
    """D33: an animation would become its first frame, without a warning."""

    @pytest.mark.parametrize(
        ("data", "animated"),
        [
            (_png(b"IHDR", b"acTL", b"IDAT"), True),
            (_png(b"IHDR", b"IDAT", b"acTL"), False),  # after the data it is not valid
            (_png(b"IHDR", b"IDAT", b"acTL", b"IDAT"), False),
            (_webp(0x01), False),
            (_webp(0x02), True),
            (_webp(0x12), True),
            (_webp(0x10), False),
            (_webp(0x02, b"VP8 "), False),
            (b"xIFF" + _webp(0x02)[4:], False),
            (b"\xff\xd8 acTL", False),
            (b"", False),
        ],
    )
    def test_by_the_header_without_the_program(
        self, magick: Path, programs: Any, tmp_path: Path, data: bytes, animated: bool
    ) -> None:
        path = tmp_path / "a.png"
        path.write_bytes(data)
        assert imaging.is_animated(path) is animated
        assert programs.calls == []

    @pytest.mark.parametrize(("frames", "animated"), [("1\n", False), ("2\n2\n", True)])
    def test_gif_counts_the_frames(
        self, magick: Path, programs: Any, tmp_path: Path, frames: str, animated: bool
    ) -> None:
        path = tmp_path / "a.gif"
        path.write_bytes(b"GIF89a")
        programs.on("magick", out=frames)
        assert imaging.is_animated(path) is animated
        assert programs.calls[-1][1:] == ["identify", "-ping", "-format", "%n\n", str(path)]
        assert "MAGICK_THREAD_LIMIT" in programs.envs[-1]

    def test_broken_gif_is_an_error(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        path = tmp_path / "a.gif"
        path.write_bytes(b"GIF89a")
        programs.on("magick", lambda cmd: (1, "", "broken"))
        with pytest.raises(imaging.ImagingError, match="broken"):
            imaging.is_animated(path)


class TestSourceAsItIsSeen:
    @pytest.mark.parametrize("parallel", [False, True])
    @pytest.mark.parametrize(("space", "cmyk"), [("CMYK\n", True), ("sRGB\n", False)])
    def test_only_a_cmyk_jpeg_is_converted(
        self, magick: Path, programs: Any, tmp_path: Path, space: str, cmyk: bool, parallel: bool
    ) -> None:
        path = tmp_path / "a.jpg"
        path.write_bytes(b"\xff\xd8\xff")
        programs.on("magick", lambda cmd: (0, space, "") if cmd[1] == "identify" else None)
        imaging.to_webp(path, tmp_path / "o.webp", quality=80, parallel=parallel)
        ask, convert = (c[1:] for c in programs.calls)
        assert ask == ["identify", "-ping", "-format", "%[colorspace]\n", f"{path}[0]"]
        extra = ["+profile", "icc", "-colorspace", "sRGB"] if cmyk else []
        assert convert[:-1] == [f"{path}[0]", "-auto-orient", *extra, "-quality", "80",
                                "-define", "webp:use-sharp-yuv=true", "-define", "webp:method=4"]  # fmt: skip
        assert ["MAGICK_THREAD_LIMIT" in env for env in programs.envs] == [parallel, parallel]

    def test_an_unreadable_file_is_left_for_the_program_to_explain(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        programs.on("magick", lambda cmd: (1, "", "does not open"))
        with pytest.raises(imaging.ImagingError, match="does not open"):
            imaging.to_webp(tmp_path / "gone.jpg", tmp_path / "o", quality=80)
        assert [c[1] for c in programs.calls] == [f"{tmp_path / 'gone.jpg'}[0]"]


def _webp(*blocks: bytes) -> bytes:
    body = b"WEBP" + b"".join(blocks)
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def _block(kind: bytes, size: int) -> bytes:
    return kind + size.to_bytes(4, "little") + bytes(size + size % 2)


class TestLosslessSource:
    @pytest.mark.parametrize(
        ("data", "lossless"),
        [
            (_webp(_block(b"VP8L", 6)), True),
            (_webp(_block(b"VP8 ", 6)), False),
            (_webp(_block(b"VP8X", 10), _block(b"ICCP", 301), _block(b"VP8L", 4)), True),
            (_webp(_block(b"VP8X", 10), _block(b"ALPH", 7), _block(b"VP8 ", 4)), False),
            (b"RIFF\x04\0\0\0WAVE" + _block(b"VP8L", 6), False),
            (b"XXXX\x04\0\0\0WEBP" + _block(b"VP8L", 6), False),
            (b"", False),
        ],
    )
    def test_the_kind_of_the_frame(self, tmp_path: Path, data: bytes, lossless: bool) -> None:
        path = tmp_path / "a.webp"
        path.write_bytes(data)
        assert imaging._is_lossless_webp(path) is lossless

    def test_a_missing_file_is_not(self, tmp_path: Path) -> None:
        assert imaging._is_lossless_webp(tmp_path / "x.webp") is False


class TestNothingLeft:
    """A cut of the margin or background of a picture of one color leaves nothing."""

    CHAINS = {
        "trim": [{"trim": {}}],
        "transparent": [{"transparent": {}}],
        "sharpen": [{"unsharp": {}}],
    }  # fmt: skip

    def _apply(self, programs: Any, tmp_path: Path, chain: str, left: str, seen: str) -> list[str]:
        from emupipeline.core import presets

        def answer(cmd: list[str]) -> tuple[int, str, str]:
            if "%[opaque]\n" in cmd:
                return (0, f"{seen}\n", "")
            return (0, f"{left}\n" if cmd[-1] == "info:" else "", "")

        programs.on("magick", answer)
        src = _file(tmp_path)
        imaging.apply(src, tmp_path / "o.png", presets.parse(self.CHAINS[chain]), fmt="png",
                      parallel=True)  # fmt: skip
        assert {e.get("MAGICK_THREAD_LIMIT") for e in programs.envs} == {"1"}
        return next(c for c in programs.calls if c[1] != "identify")

    @pytest.mark.parametrize("chain", ["trim", "transparent"])
    @pytest.mark.parametrize("left", ["1 1 0", "1 1 65535", "90 40 0"])
    def test_is_refused(
        self, programs: Any, magick: Path, tmp_path: Path, chain: str, left: str
    ) -> None:
        with pytest.raises(
            imaging.NothingLeftError,
            match=r"^the preset would erase the full picture \(it has one color only\)$",
        ):
            self._apply(programs, tmp_path, chain, left, "True")

    @pytest.mark.parametrize("left", ["1 10 65535", "11 1 300", "90 40 1"])
    def test_something_left_is_fine(
        self, programs: Any, magick: Path, tmp_path: Path, left: str
    ) -> None:
        assert "-floodfill" in self._apply(programs, tmp_path, "transparent", left, "True")

    def test_a_see_through_picture_keeps_its_colors(
        self, programs: Any, magick: Path, tmp_path: Path
    ) -> None:
        cmd = self._apply(programs, tmp_path, "transparent", "9 9 1", "False")
        assert "-floodfill" not in cmd

    def test_the_questions(self, programs: Any, magick: Path, tmp_path: Path) -> None:
        self._apply(programs, tmp_path, "transparent", "9 9 1", "True")
        ask = ["identify", "-format"]
        assert programs.calls[0][1:] == [*ask, "%[opaque]\n", f"{_file(tmp_path)}[0]"]
        assert programs.calls[1][-7:] == [
            "-write", f"png:{tmp_path / 'o.png'}", "-alpha", "extract",
            "-format", "%w %h %[max]\n", "info:",
        ]  # fmt: skip
        assert len(programs.calls) == 2

    def test_other_presets_do_not_ask(self, programs: Any, magick: Path, tmp_path: Path) -> None:
        self._apply(programs, tmp_path, "sharpen", "1 1 0", "False")
        assert len(programs.calls) == 1

    @pytest.mark.parametrize(("op", "lossless"), [("nearest_scale", True), ("unsharp", False)])
    def test_pixel_art_is_saved_without_loss(
        self, programs: Any, magick: Path, tmp_path: Path, op: str, lossless: bool
    ) -> None:
        from emupipeline.core import presets

        imaging.apply(_file(tmp_path), tmp_path / "o.webp", presets.parse([op]), fmt="webp")
        assert ("webp:lossless=true" in programs.calls[-1]) is lossless


class TestIsReady:
    SIZE = ["identify", "-ping", "-format", "%w %h %[orientation] %[colorspace]\n"]

    def _ready(  # noqa: PLR0913 — the three answers of the simulated magick
        self, programs: Any, tmp_path: Path, spec: list[Any], *,
        seen: str = "800 320 TopLeft sRGB", opaque: str = "False", box: str = "800x320+0+0",
    ) -> bool:  # fmt: skip
        from emupipeline.core import presets

        def answer(cmd: list[str]) -> tuple[int, str, str]:
            told = seen if "-ping" in cmd else box if cmd[-1] == "info:" else opaque
            return (0, f"{told}\n", "")

        programs.on("magick", answer)
        return imaging.is_ready(_file(tmp_path), presets.parse(spec), parallel=True)

    LOGO = [{"trim": {"fuzz": 7}}, "transparent", {"resize": {"width": 800, "height": 320}},
            "srgb", "strip"]  # fmt: skip

    def test_the_questions(self, programs: Any, magick: Path, tmp_path: Path) -> None:
        assert self._ready(programs, tmp_path, self.LOGO) is True
        arg = f"{_file(tmp_path)}[0]"
        assert [c[1:] for c in programs.calls] == [
            [*self.SIZE, arg],
            ["identify", "-format", "%[opaque]\n", arg],
            [arg, "-fuzz", "7%", "-format", "%@\n", "info:"],
        ]
        assert [e.get("MAGICK_THREAD_LIMIT") for e in programs.envs] == ["1", "1", "1"]

    @pytest.mark.parametrize(
        ("answers", "ready"),
        [
            ({"seen": "800 320 Undefined Gray"}, True),
            ({"seen": "801 320 TopLeft sRGB", "box": "801x320+0+0"}, False),
            ({"seen": "800 321 TopLeft sRGB", "box": "800x321+0+0"}, False),
            ({"seen": "800 320 RightTop sRGB"}, False),
            ({"seen": "800 320 TopLeft CMYK"}, False),
            ({"opaque": "True"}, False),
            ({"box": "790x320+0+0"}, False),
        ],
    )
    def test_answers(
        self, programs: Any, magick: Path, tmp_path: Path, answers: dict[str, str], ready: bool
    ) -> None:
        assert self._ready(programs, tmp_path, self.LOGO, **answers) is ready

    def test_a_cover_asks_only_the_header(
        self, programs: Any, magick: Path, tmp_path: Path
    ) -> None:
        assert self._ready(
            programs, tmp_path, [{"resize": {"width": 800}}], seen="9 9 TopLeft sRGB"
        )
        assert len(programs.calls) == 1

    @pytest.mark.parametrize(
        "spec", [["strip"], [{"resize": {"fit": "exact"}}], [{"resize": {}}, "unsharp"]]
    )
    def test_other_presets_always_apply(
        self, programs: Any, magick: Path, tmp_path: Path, spec: list[Any]
    ) -> None:
        assert self._ready(programs, tmp_path, spec, seen="9 9 TopLeft sRGB") is False


class TestOutputArguments:
    @pytest.mark.parametrize(
        ("fmt", "lossless", "args"),
        [
            ("webp", False, ["-quality", "77", "-define", "webp:use-sharp-yuv=true"]),
            ("webp", True, ["-define", "webp:lossless=true"]),
            ("jpg", False, ["-background", "white", "-alpha", "remove"]),
            ("jpeg", False, ["-background", "white", "-alpha", "remove"]),
            ("png", True, []),
        ],
    )
    def test_by_format(  # noqa: PLR0913 — fixtures and parameters
        self, magick: Path, programs: Any, tmp_path: Path, config_factory: Any,
        fmt: str, lossless: bool, args: list[str],
    ) -> None:  # fmt: skip
        from emupipeline.core import presets

        tools = {"imagemagick": {"path": str(magick)}}
        config_factory({"tools": tools, "webp": {"quality": 77}})
        path = _file(tmp_path)
        imaging.apply(path, tmp_path / "o", presets.Chain(), fmt=fmt, lossless=lossless)
        assert programs.calls[-1][1:] == [
            f"{path}[0]", "-auto-orient", *args, f"{fmt}:{tmp_path / 'o'}"
        ]  # fmt: skip

    def test_lossy_webp_is_the_default(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        from emupipeline.core import presets

        imaging.apply(_file(tmp_path), tmp_path / "o", presets.Chain(), fmt="webp")
        assert "-quality" in programs.calls[-1]

    def test_parallel_reaches_every_call(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        from emupipeline.core import presets

        path = tmp_path / "a.jpg"
        path.write_bytes(b"\xff\xd8\xff")
        imaging.apply(path, tmp_path / "o", presets.Chain(), fmt="png", parallel=True)
        assert ["MAGICK_THREAD_LIMIT" in env for env in programs.envs] == [True, True]


class TestSamePicture:
    """D33: the enlarged picture must be the original (the real one is in integration)."""

    def _check(  # noqa: PLR0913 — the three answers of the simulated magick
        self, programs: Any, tmp_path: Path, *,
        size: str = "30 60", spread: str = "0.5", diff: str = "0.1", scale: int | None = 3,
    ) -> Any:  # fmt: skip
        def answer(cmd: list[str]) -> Any:
            if cmd[1] == "identify":
                return (0, f"PNG {size if 'out' in cmd[-1] else '10 20'}\n", "")
            return (0, diff if "-compare" in cmd else spread, "")

        programs.on("magick", answer)
        return imaging.same_picture(tmp_path / "src.png", tmp_path / "out.png", scale=scale)

    def test_the_commands(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        checked = self._check(programs, tmp_path)
        assert checked and str(checked) == "same picture (difference 0.100)"
        view = ["-background", "#808080", "-alpha", "remove", "-alpha", "off",
                "-colorspace", "sRGB", "-resize", "128x128!"]  # fmt: skip
        a, b = f"{tmp_path / 'src.png'}[0]", f"{tmp_path / 'out.png'}[0]"
        assert [c[1:] for c in programs.calls[2:]] == [
            [a, *view, "-format", "%[fx:standard_deviation]", "info:"],
            ["(", a, *view, ")", "(", b, *view, ")", "-metric", "RMSE", "-compare",
             "-format", "%[distortion]", "info:"],
        ]  # fmt: skip
        assert all("MAGICK_THREAD_LIMIT" in env for env in programs.envs)

    @pytest.mark.parametrize("size", ["30 59", "29 60", "10 20"])
    def test_wrong_size(self, magick: Path, programs: Any, tmp_path: Path, size: str) -> None:
        checked = self._check(programs, tmp_path, size=size)
        assert not checked
        got = size.replace(" ", "x")
        assert str(checked) == f"the result is {got}; the correct size is 30x60"
        assert self._check(programs, tmp_path, size=size, scale=None)  # free size

    @pytest.mark.parametrize(
        ("spread", "diff", "same"),
        [
            ("0.5", "0.3", True),  # 60% of the variation of the original
            ("0.5", "0.31", False),
            ("0.01", "0.05", True),  # almost smooth: the minimum is used
            ("0.01", "0.051", False),
        ],
    )
    def test_the_limit(  # noqa: PLR0913 — fixtures and parameters
        self, magick: Path, programs: Any, tmp_path: Path, spread: str, diff: str, same: bool
    ) -> None:
        checked = self._check(programs, tmp_path, spread=spread, diff=diff)
        assert bool(checked) is same

    def test_the_refusal_says_the_numbers(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        checked = self._check(programs, tmp_path, diff="0.4")
        assert str(checked) == (
            "the output does not look like the same picture (difference 0.40; the limit is 0.30)"
        )
