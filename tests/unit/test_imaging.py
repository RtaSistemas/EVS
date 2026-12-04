"""core/imaging.py: o único lugar que chama o ImageMagick (EVS-WO-003 T4/T5).

Unidade: o `magick` é simulado pelo fixture `programs`. O comportamento real
(política, limites, decodificação) está em tests/integration/test_imaging_real.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from emupipeline.core import imaging
from emupipeline.core.verify import Failed, Verified


@pytest.fixture
def magick(tmp_path: Path, config_factory: Any) -> Path:
    """Um `magick` falso apontado pelo config (tools.imagemagick.path)."""
    exe = tmp_path / "bin" / "magick"
    exe.parent.mkdir()
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    config_factory({"tools": {"imagemagick": {"path": str(exe)}}})
    return exe


class TestBinary:
    def test_missing_magick_names_the_install_command(self, config_factory: Any) -> None:
        config_factory({"tools": {"imagemagick": {"path": "/nao/existe/magick"}}})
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
        assert 'rights="none" pattern="@*"' in text  # nada de @arquivo-com-argumentos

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

    @pytest.mark.parametrize("bad", ["relativo.png", "-write.png"])
    def test_file_arguments_must_be_absolute(self, bad: str) -> None:
        with pytest.raises(ValueError, match="absoluto"):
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
        assert cmd[1:3] == ["identify", "-format"]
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
        """JPEG truncado: o ImageMagick só avisa e sai com 0, mesmo com -regard-warnings."""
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
        assert "não rodou" in str(result)

    def test_missing_magick_is_a_failure_not_a_pass(
        self, config_factory: Any, tmp_path: Path
    ) -> None:
        config_factory({"tools": {"imagemagick": {"path": "/nao/existe/magick"}}})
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
        # Mesmo resultado de antes: transparência achatada sobre branco.
        assert cmd[2:8] == ["-background", "white", "-alpha", "remove", "-alpha", "off"]
        assert cmd[-1] == f"webp:{out}"

    def test_failure_raises_with_stderr(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        programs.on("magick", lambda cmd: (1, "", "improper image header"))
        with pytest.raises(imaging.ImagingError, match="improper image header"):
            imaging.to_webp(tmp_path / "a.png", tmp_path / "o", quality=80)


class TestUnsharp:
    def test_spec_is_validated_before_magick(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        with pytest.raises(ValueError, match="unsharp"):
            imaging.unsharp(tmp_path / "a.png", tmp_path / "b", "0x1;rm -rf /")
        assert programs.calls == []

    def test_writes_dest_in_the_source_format(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        src, dest = tmp_path / "a.png", tmp_path / "a.tmp"
        imaging.unsharp(src, dest, "0x1.0+1.0+0.02")
        cmd = programs.called("magick")[-1]
        assert cmd[1:] == [str(src), "-unsharp", "0x1.0+1.0+0.02", f"png:{dest}"]

    def test_failure_raises(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        programs.on("magick", lambda cmd: (1, "", "boom"))
        with pytest.raises(imaging.ImagingError, match="boom"):
            imaging.unsharp(tmp_path / "a.png", tmp_path / "b", "0x1")


def test_no_pillow_import_during_image_checks(magick: Path, programs: Any, tmp_path: Path) -> None:
    """A verificação de imagem não depende do Pillow (WO-003 T5)."""
    from emupipeline.core import verify

    programs.on("magick", out="PNG 1 1\n")
    with patch.dict("sys.modules", {"PIL": None, "PIL.Image": None}):
        assert verify.image(tmp_path / "a.png")


class TestRmse:
    def test_parses_normalized_rmse(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        # `compare` sai com 1 quando as imagens diferem: não é erro.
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
