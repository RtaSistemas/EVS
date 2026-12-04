"""Testes de core/verify.py (WO-001 T3). Ferramentas externas sempre mockadas."""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from emupipeline.core import verify

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _proc(rc: int = 0, out: str = "", err: str = "") -> MagicMock:
    return MagicMock(returncode=rc, stdout=out, stderr=err)


class TestImage:
    """verify.image é o decode do ImageMagick (core.imaging); aqui, simulado."""

    @pytest.mark.parametrize("name", ["valid.png", "valid.webp"])
    def test_valid(self, fake_magick, name: str) -> None:
        assert verify.image(FIXTURES / name)

    def test_truncated_webp_fails_although_size_passes(self, fake_magick) -> None:
        from emupipeline.core.utils import MIN_WEBP_BYTES, is_valid_webp

        bad = FIXTURES / "truncated.webp"
        assert bad.stat().st_size >= MIN_WEBP_BYTES
        assert is_valid_webp(bad)  # o teste antigo (só tamanho) aprovava
        result = verify.image(bad)
        assert isinstance(result, verify.Failed)
        assert "corrupt image" in str(result)

    def test_without_magick_nothing_is_approved(self, config_factory) -> None:
        config_factory({"tools": {"imagemagick": {"path": "/nao/existe/magick"}}})
        result = verify.image(FIXTURES / "valid.png")
        assert isinstance(result, verify.Failed)
        assert "tools install imagemagick" in str(result)


class TestVideo:
    def _run(self, *results: MagicMock):
        return patch("emupipeline.core.exec.subprocess.run", side_effect=list(results))

    def test_same_duration(self, tmp_path: Path) -> None:
        with self._run(_proc(out="video\n"), _proc(out="60.4\n"), _proc(out="60.0\n")):
            assert verify.video(tmp_path / "new.mp4", tmp_path / "old.mkv")

    def test_shorter_output_fails(self, tmp_path: Path) -> None:
        with self._run(_proc(out="video\n"), _proc(out="12.0\n"), _proc(out="60.0\n")):
            result = verify.video(tmp_path / "new.mp4", tmp_path / "old.mkv")
        assert not result
        assert "12.0" in str(result)

    def test_no_video_stream(self, tmp_path: Path) -> None:
        with self._run(_proc(out="")):
            assert not verify.video(tmp_path / "new.mp4", tmp_path / "old.mkv")

    def test_source_without_duration_needs_only_stream(self, tmp_path: Path) -> None:
        with self._run(_proc(out="video\n"), _proc(out="12.0\n"), _proc(out="N/A\n")):
            assert verify.video(tmp_path / "new.mp4", tmp_path / "old.webm")

    def test_ffprobe_error(self, tmp_path: Path) -> None:
        with self._run(_proc(out="video\n"), _proc(rc=1, err="moov atom not found")):
            result = verify.video(tmp_path / "new.mp4", tmp_path / "old.mkv")
        assert not result
        assert "moov atom" in str(result)


class TestDiscImages:
    @pytest.mark.parametrize(("fmt", "tool"), [("chd", "chdman"), ("rvz", "dolphin-tool")])
    def test_tool_verify(self, tmp_path: Path, fmt: str, tool: str) -> None:
        with patch("emupipeline.core.exec.subprocess.run", return_value=_proc()) as run:
            assert verify.disc_image(fmt, tmp_path / f"g.{fmt}")
        cmd = run.call_args[0][0]
        assert cmd[0].endswith(tool) and cmd[1:3] == ["verify", "-i"]
        with patch("emupipeline.core.exec.subprocess.run", return_value=_proc(1, err="bad")):
            assert not verify.disc_image(fmt, tmp_path / f"g.{fmt}")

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
            Path(cmd[-1]).write_bytes(b"outra coisa")
            return _proc()

        with patch("emupipeline.core.exec.subprocess.run", side_effect=wrong):
            assert not verify.cso(out, src, level="full")
        assert not list(tmp_path.glob(".verify_*"))  # temporário removido

    def test_unknown_format(self, tmp_path: Path) -> None:
        assert not verify.disc_image("7z", tmp_path / "x.7z")


class TestRemainingBranches:
    """Ramos de erro: a meta de verify.py é 100% (WO-001 T14)."""

    def test_output_without_duration_fails(self, tmp_path: Path) -> None:
        run = [_proc(out="video\n"), _proc(out="N/A\n"), _proc(out="60.0\n")]
        with patch("emupipeline.core.exec.subprocess.run", side_effect=run):
            result = verify.video(tmp_path / "new.mp4", tmp_path / "old.mkv")
        assert result == verify.Failed("a saída não informa a duração")

    def test_tool_that_does_not_run(self, tmp_path: Path) -> None:
        with patch("emupipeline.core.exec.subprocess.run", side_effect=OSError("sem chdman")):
            result = verify.chd(tmp_path / "g.chd")
        assert not result and "não rodou" in str(result)

    def test_cso_unreadable(self, tmp_path: Path) -> None:
        result = verify.cso(tmp_path / "nao-existe.cso")
        assert not result and "não consegui ler" in str(result)

    def test_cso_header_only(self, tmp_path: Path) -> None:
        tiny = tmp_path / "t.cso"
        tiny.write_bytes(b"ZISO" + b"\0" * 10)
        assert verify.cso(tiny) == verify.Failed("arquivo sem dados")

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
            assert "não rodou" in str(verify.cso(out, src, level="full"))
        with patch("emupipeline.core.exec.subprocess.run", return_value=_proc(2, err="ruim")):
            assert "ruim" in str(verify.cso(out, src, level="full"))
