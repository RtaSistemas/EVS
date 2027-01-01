"""Testes de core/verify.py (WO-001 T3). Ferramentas externas sempre mockadas."""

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
    """verify.image é o decode do ImageMagick (core.imaging); aqui, simulado."""

    @pytest.mark.parametrize("name", ["valid.png", "valid.webp"])
    def test_valid(self, fake_magick, name: str) -> None:
        assert verify.image(FIXTURES / name)

    def test_truncated_webp_fails_although_size_passes(self, fake_magick) -> None:
        bad = FIXTURES / "truncated.webp"
        assert bad.stat().st_size >= 50  # a checagem antiga (só tamanho) aprovava
        result = verify.image(bad)
        assert isinstance(result, verify.Failed)
        assert "corrupt image" in str(result)

    def test_without_magick_nothing_is_approved(self, config_factory) -> None:
        config_factory({"tools": {"imagemagick": {"path": "/nao/existe/magick"}}})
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
    """Antes: só o 1º stream de vídeo era conferido; faixa de áudio ou legenda perdida passava."""

    def _video(self, tmp_path: Path, new: str, old: str) -> verify.Result:
        rec = _Recorder(_proc(out=new), _proc(out=old), _proc(out="60\n"), _proc(out="60\n"))
        with _with(rec):
            return verify.video(tmp_path / "n.mp4", tmp_path / "o.mkv")

    @pytest.mark.parametrize(
        ("new", "old", "reason"),
        [
            ("video\naudio\n", "video\naudio\naudio\n", "1 stream(s) de audio; a origem tem 2"),
            ("video\naudio\n", "video\naudio\nsubtitle\n",
             "0 stream(s) de subtitle; a origem tem 1"),
            ("video\n", "video\nvideo\n", "1 stream(s) de video; a origem tem 2"),
            ("video\naudio\naudio\n", "video\naudio\n", "2 stream(s) de audio; a origem tem 1"),
        ],
    )  # fmt: skip
    def test_a_lost_or_extra_stream_fails(self, tmp_path: Path, new, old, reason) -> None:
        assert self._video(tmp_path, new, old) == verify.Failed(reason)

    def test_same_streams_in_another_order_pass(self, tmp_path: Path) -> None:
        new, old = "video\naudio\nsubtitle\naudio\n", "audio\nsubtitle\nvideo\naudio\n"
        assert self._video(tmp_path, new, old) == verify.Verified("duração 60.0 s")

    def test_attachments_and_data_are_not_compared(self, tmp_path: Path) -> None:
        result = self._video(tmp_path, "video\naudio\n", "video\naudio\nattachment\ndata\n")
        assert result == verify.Verified("duração 60.0 s")

    def test_output_that_ffprobe_cannot_read(self, tmp_path: Path) -> None:
        with _with(_Recorder(_proc(1, err="Invalid data found"))):
            assert verify.video(tmp_path / "n.mp4") == verify.Failed(
                "ffprobe falhou: Invalid data found"
            )
        with _with(_Recorder(_proc(2))):
            assert verify.video(tmp_path / "n.mp4") == verify.Failed(
                "ffprobe falhou: ffprobe saiu com 2"
            )

    def test_source_that_ffprobe_cannot_read(self, tmp_path: Path) -> None:
        with _with(_Recorder(V, _proc(1, err="sumiu"))):
            assert verify.video(tmp_path / "n.mp4", tmp_path / "o.mkv") == verify.Failed(
                "ffprobe falhou: sumiu"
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
        run = [V, V, _proc(out="N/A\n"), _proc(out="60.0\n")]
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


class _Recorder:
    """subprocess.run simulado que guarda comando e tempo-limite de cada chamada."""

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
    """O comando exato e o tempo-limite de cada ferramenta (mutantes de T15 sobreviviam)."""

    def test_video_commands_and_timeouts(self, tmp_path: Path) -> None:
        new, old = tmp_path / "new.mp4", tmp_path / "old.mkv"
        rec = _Recorder(V, V, _proc(out="60.0\n"), _proc(out="60.0\n"))
        with _with(rec):
            assert verify.video(new, old) == verify.Verified("duração 60.0 s")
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
            f"{tool}: passou do limite de 60 min e foi parado. "
            "Para mudar: compress.timeout_min (0 = sem limite)"
        )

    def test_maxcso_command_and_temp_folder(self, tmp_path: Path) -> None:
        src, out = tmp_path / "g.iso", tmp_path / "g.cso"
        src.write_bytes(b"ISO" * 1000)
        out.write_bytes(b"CISO" + b"\0" * 100)
        rec = _Recorder(on_call=lambda cmd: shutil.copy(src, cmd[-1]))
        with _with(rec):
            assert verify.disc_image("cso", out, src, level="full") == verify.Verified(
                "descomprimido = origem (SHA-256)"
            )
        ((cmd, timeout),) = rec.calls
        raw = Path(cmd[-1])
        assert cmd == ["maxcso", "--decompress", str(out), "-o", str(raw)]
        assert timeout == 3600
        assert raw.name == "raw.iso"
        assert raw.parent.parent == tmp_path  # no mesmo disco do arquivo
        assert raw.parent.name.startswith(".verify_")


class TestExactOutcomes:
    """Limites e mensagens: o motivo é o que aparece no log do step."""

    def test_duration_difference_of_exactly_the_tolerance_passes(self, tmp_path: Path) -> None:
        rec = _Recorder(V, V, _proc(out="61.0\n"), _proc(out="60.0\n"))
        with _with(rec):
            assert verify.video(tmp_path / "n.mp4", tmp_path / "o.mkv")

    def test_video_messages(self, tmp_path: Path) -> None:
        with _with(_Recorder(_proc(out=""))):
            assert verify.video(tmp_path / "n.mp4") == verify.Failed(
                "ffprobe não encontrou stream de vídeo"
            )
        rec = _Recorder(_proc(out="video\n"), _proc(out="12.0\n"))
        with _with(rec):
            assert verify.video(tmp_path / "n.mp4") == verify.Verified(
                "sem duração na origem; stream de vídeo presente"
            )
        assert len(rec.calls) == 2  # sem origem: não pergunta a duração dela

    def test_tool_failure_shows_the_output_or_the_code(self, tmp_path: Path) -> None:
        with _with(_Recorder(_proc(3, out="hash  errado", err="erro:"))):
            assert verify.chd(tmp_path / "g.chd") == verify.Failed(
                "chdman verify: erro: hash errado"
            )
        with _with(_Recorder(_proc(3))):
            assert verify.chd(tmp_path / "g.chd") == verify.Failed("chdman verify: 3")

    @pytest.mark.parametrize(("extra", "ok"), [(20, False), (21, True)])
    def test_cso_size_limit(self, tmp_path: Path, extra: int, ok: bool) -> None:
        p = tmp_path / "g.cso"
        p.write_bytes(b"CISO" + b"\0" * extra)  # 24 bytes: só o cabeçalho; 25: há dados
        expected = verify.Verified("cabeçalho CISO") if ok else verify.Failed("arquivo sem dados")
        assert verify.cso(p) == expected
        assert verify.disc_image("cso", p) == expected  # nível padrão: basic

    def test_cso_messages(self, tmp_path: Path) -> None:
        bad = tmp_path / "b.cso"
        bad.write_bytes(b"XXXX" + b"\0" * 100)
        assert verify.cso(bad) == verify.Failed("cabeçalho inválido: b'XXXX'")
        good = tmp_path / "g.zso"
        good.write_bytes(b"ZISO" + b"\0" * 100)
        assert verify.disc_image("zso", good) == verify.Verified("cabeçalho ZISO")
        assert verify.cso(good, level="full") == verify.Failed(
            "verificação completa precisa do arquivo de origem"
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
        with _with(_Recorder(on_call=lambda cmd: Path(cmd[-1]).write_bytes(b"outra"))):
            assert verify.cso(out, src, level="full") == verify.Failed(
                "conteúdo descomprimido diferente da origem"
            )

    def test_unknown_format_message(self, tmp_path: Path) -> None:
        assert verify.disc_image("7z", tmp_path / "x.7z") == verify.Failed(
            "formato sem verificação: 7z"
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
        assert verify.cso(p, level="completo") == verify.Failed(
            "nível de verificação desconhecido: 'completo' (use basic ou full)"
        )
        assert verify.disc_image("cso", p, level="x") == verify.Failed(
            "nível de verificação desconhecido: 'x' (use basic ou full)"
        )


class TestRvz:
    """`dolphin-tool verify` sai com 0 até para um RVZ corrompido: vale o SHA-1 do disco."""

    A, B = "a" * 40, "0123456789abcdef" + "b" * 24

    def test_same_disc(self, tmp_path: Path) -> None:
        new, old = tmp_path / "g.rvz", tmp_path / "g.iso"
        rec = _Recorder(_proc(out=f"{self.B}\n"), _proc(out=f"{self.B}\n"))
        with _with(rec):
            checked = verify.disc_image("rvz", new, old)
        assert checked == verify.Verified("mesmo disco que a origem (SHA-1)")
        # -u: sem ela, ele usa a pasta do emulador Dolphin do usuário.
        folders = [Path(cmd.pop()) for cmd, _ in rec.calls]
        assert rec.calls == [
            (["dolphin-tool", "verify", "-i", str(path), "-a", "sha1", "-u"], 3600)
            for path in (new, old)
        ]
        assert all(f.name.startswith("emupipeline-dolphin-") for f in folders)
        assert not any(f.exists() for f in folders)

    def test_a_crash_after_the_answer_does_not_matter(self, tmp_path: Path) -> None:
        """Versões 0.2603 a 0.2606 caem ao encerrar, com o SHA-1 já escrito: a comparação decide."""
        with _with(_Recorder(_proc(-11, out=self.B), _proc(out=self.B))):
            assert verify.disc_image("rvz", tmp_path / "g.rvz", tmp_path / "g.iso")

    def test_other_content(self, tmp_path: Path) -> None:
        with _with(_Recorder(_proc(out=self.A), _proc(out=self.B))):
            checked = verify.disc_image("rvz", tmp_path / "g.rvz", tmp_path / "g.iso")
        assert checked == verify.Failed("o disco no RVZ é diferente da origem")

    @pytest.mark.parametrize(
        ("bad", "why"),
        [
            (_proc(1, err="Unable to open"), "dolphin-tool verify de {}: Unable to open"),
            (_proc(1), "dolphin-tool verify de {}: 1"),
            (_proc(), "dolphin-tool verify de {}: não informou o SHA-1"),
            (_proc(out="x" * 40), "dolphin-tool verify de {}: não informou o SHA-1"),
            (_proc(out="a" * 41), "dolphin-tool verify de {}: não informou o SHA-1"),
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
            "conferir um RVZ precisa do arquivo de origem"
        )

    def test_it_does_not_run(self, tmp_path: Path, config_factory: Any) -> None:
        import subprocess

        config_factory({"compress": {"timeout_min": 5}})
        for error, said in (
            (OSError("sumiu"), "dolphin-tool verify não rodou: sumiu"),
            (subprocess.TimeoutExpired("x", 1), "compress.timeout_min"),
        ):
            with patch("emupipeline.core.exec.subprocess.run", side_effect=error):
                checked = verify.disc_image("rvz", tmp_path / "g.rvz", tmp_path / "g.iso")
            assert not checked and said in str(checked)
            assert str(checked).startswith("dolphin-tool verify")


class TestQuickProblem:
    """Sem abrir a imagem: vazio, página da internet e arquivo cortado (um download ruim)."""

    PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40 + b"IEND\xaeB`\x82"
    JPG = b"\xff\xd8\xff\xe0" + b"x" * 40 + b"\xff\xd9"
    WEBP = b"RIFF" + (44).to_bytes(4, "little") + b"WEBP" + b"x" * 40

    @pytest.mark.parametrize(
        ("data", "problem"),
        [
            (b"", "vazio"),
            (b"<html>404</html>", "não é uma imagem"),
            (b"RIFF\x04\0\0\0WAVE", "não é uma imagem"),
            (PNG, None),
            (PNG + b"sobra" * 9000, None),
            (PNG[:-8], "cortada"),
            (JPG, None),
            (JPG[:-1], "cortada"),
            (WEBP, None),
            (WEBP + b"sobra", None),
            (WEBP[:-1], "cortada"),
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
        problem = verify.quick_problem(tmp_path / "nada")
        assert problem and problem.startswith("não pôde ser lido: ")


class TestChdOfADvd:
    """O SHA-1 dos dados de um CHD de DVD é o da ISO: prova que é o mesmo disco."""

    def _check(self, tmp_path: Path, *results: Any, source: str = "g.iso") -> Any:
        iso = tmp_path / source
        iso.write_bytes(b"disco")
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
        sha1 = hashlib.sha1(b"disco", usedforsecurity=False).hexdigest()
        got, calls = self._check(tmp_path, self._info(sha1))
        assert got == verify.Verified("mesmo disco que a origem (SHA-1)")
        assert calls[1] == (["chdman", "info", "-i", str(tmp_path / "g.chd")], 3600)

    def test_another_disc(self, tmp_path: Path) -> None:
        got, _ = self._check(tmp_path, self._info("1" * 40))
        assert got == verify.Failed("o disco no CHD é diferente da origem")

    def test_a_cd_has_no_sha1_to_compare(self, tmp_path: Path) -> None:
        """No CHD de CD os dados têm outro formato (2448 bytes por setor)."""
        got, _ = self._check(tmp_path, self._info("1" * 40, tag="CHT2"))
        assert got == verify.Verified("chdman verify ok")

    def test_other_sources_are_not_read(self, tmp_path: Path) -> None:
        got, calls = self._check(tmp_path, source="g.cue")
        assert got == verify.Verified("chdman verify ok") and len(calls) == 1

    @pytest.mark.parametrize("code", [0, 1])
    def test_no_answer(self, tmp_path: Path, code: int) -> None:
        got, _ = self._check(tmp_path, _proc(code, err="ruim"))
        assert got == verify.Failed("chdman info não informou o SHA-1 do disco")

    def test_the_time_limit_is_named(self, tmp_path: Path) -> None:
        iso = tmp_path / "g.iso"
        iso.write_bytes(b"disco")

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
            got = verify.chd(tmp_path / "g.chd", tmp_path / "sumiu.iso")
        assert isinstance(got, verify.Failed)
        assert str(got).startswith("não consegui comparar com a origem: ")
