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

    def test_a_save_during_a_run_does_not_change_its_limits(
        self, tmp_path: Path, config_factory: Any, programs: Any
    ) -> None:
        """Salvar as Configurações no meio de uma execução mudava os limites dela."""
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
        assert programs.envs[-1]["MAGICK_MEMORY_LIMIT"] == "1GiB"  # próximas execuções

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
        assert cmd[1:4] == ["identify", "-ping", "-format"]  # só o cabeçalho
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
        # A transparência fica (logos): nada de fundo branco pintado por baixo.
        assert "-alpha" not in cmd and "-background" not in cmd
        assert cmd[-1] == f"webp:{out}"

    @pytest.mark.parametrize(
        ("head", "size", "lossy", "lossless", "kept"),
        [
            (b"\x89PNG", 1000, 351, 350, 350),  # cor chapada: sem perda é menor e perfeito
            (b"\x89PNG", 1000, 351, 351, 351),  # empate: o primeiro fica
            (b"\x89PNG", 1000, 350, None, 350),  # já ficou bem menor: nem tenta
            (b"\xff\xd8", 1000, 900, None, 900),  # foto em JPEG: sem perda é sempre maior
        ],
    )
    def test_the_smaller_of_lossy_and_lossless(  # noqa: PLR0913 — os tamanhos do caso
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


def _file(tmp_path: Path) -> Path:
    return tmp_path / "a.png"


class TestCommandContract:
    """Comando exato, parallel, text e tempo-limite (mutantes de T15 sobreviviam)."""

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
                lambda p, par: imaging.dhash(p, parallel=par),
                lambda p: [f"{p}[0]", "-colorspace", "gray", "-resize", "9x8!", "-depth", "8",
                           "gray:-"],  # fmt: skip
                (0, bytes(72), b""),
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
        assert kw["text"] is (args(p)[-1] != "gray:-")  # só os pixels crus vêm em bytes

    def test_default_is_not_parallel(self, magick: Path, programs: Any, tmp_path: Path) -> None:
        from emupipeline.core import presets

        p = _file(tmp_path)
        programs.on("magick", lambda cmd: (0, bytes(72), b"") if cmd[-1] == "gray:-"
                    else (0, "PNG 1 1 1 0.5 0.1\n", ""))  # fmt: skip
        imaging.identify(p)
        imaging.decode_check(p)
        imaging.to_webp(p, p, quality=1)
        imaging.dhash(p)
        imaging.apply(p, p, presets.parse(["strip"]), fmt="png")
        assert all("MAGICK_THREAD_LIMIT" not in env for env in programs.envs)

    @pytest.mark.parametrize("parallel", [False, True])
    def test_measure_two_calls(
        self, magick: Path, programs: Any, tmp_path: Path, parallel: bool
    ) -> None:
        p = _file(tmp_path)
        programs.on("magick", lambda cmd: (0, "PNG 8 6 40 0.5 0.2\n", "") if cmd[1] == "identify"
                    else (0, "0.03", ""))  # fmt: skip
        stats = imaging.measure(p, parallel=parallel)
        assert stats == imaging.ImageStats("PNG", 8, 6, 40, 0.5, 0.2, 0.03)
        first, second = (c[1:] for c in programs.calls[-2:])
        assert first == ["identify", "-format",
                         "%m %w %h %k %[fx:mean] %[fx:standard_deviation]\n", f"{p}[0]"]  # fmt: skip
        assert second == [f"{p}[0]", "-resize", "512x512>", "-colorspace", "gray", "(", "+clone",
                          "-blur", "0x2", ")", "-metric", "RMSE", "-compare", "-format",
                          "%[distortion]", "info:"]  # fmt: skip
        assert [("MAGICK_THREAD_LIMIT" in e) for e in programs.envs[-2:]] == [parallel] * 2
        if not parallel:
            imaging.measure(p)
            assert "MAGICK_THREAD_LIMIT" not in programs.envs[-1]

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
    """Mensagens, limites e casos de borda das respostas do magick."""

    def test_missing_binary_message_has_the_reason(self, config_factory: Any) -> None:
        config_factory({"tools": {"imagemagick": {"path": "/nao/existe/magick"}}})
        with pytest.raises(imaging.ImagingError) as info:
            imaging.run_magick(["-version"])
        from emupipeline.tools.locate import tool_status

        note = tool_status("imagemagick", with_version=False).binaries["magick"].note
        assert note
        assert str(info.value) == (
            f"ImageMagick 7 (magick) não encontrado. {note}. {imaging.INSTALL_HINT}"
        )

    def test_missing_binary_without_a_reason_has_no_double_space(
        self, config_factory: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config_factory()
        monkeypatch.setattr("emupipeline.tools.locate.shutil.which", lambda name: None)
        with pytest.raises(imaging.ImagingError) as info:
            imaging.run_magick(["-version"])
        assert str(info.value) == f"ImageMagick 7 (magick) não encontrado. {imaging.INSTALL_HINT}"

    @pytest.mark.parametrize(
        ("answer", "expected"),
        [
            ((1, "saida  em\nstdout", ""), "saida em stdout"),
            ((3, "", ""), "magick saiu com código 3"),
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
        programs.on("magick", lambda cmd: (2, "", "falhou (0.5)"))
        with pytest.raises(imaging.ImagingError, match=r"falhou \(0.5\)"):
            imaging.rmse(_file(tmp_path), _file(tmp_path))

    def test_dhash_equal_neighbours_are_zero_bits(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        programs.on("magick", lambda cmd: (0, bytes([7]) * 72, b""))
        assert imaging.dhash(_file(tmp_path)) == 0

    @pytest.mark.parametrize(
        ("err", "expected"),
        [
            (b"\xffruim", "dHash: �ruim"),
            (b"e" * 300, "dHash: " + "e" * 200),
            (b"", "dHash: o magick devolveu 10 bytes; esperava 72 (9x8 em cinza)"),
        ],
    )
    def test_dhash_error_message(
        self, magick: Path, programs: Any, tmp_path: Path, err: bytes, expected: str
    ) -> None:
        programs.on("magick", lambda cmd: (1, bytes(10), err))
        with pytest.raises(imaging.ImagingError) as info:
            imaging.dhash(_file(tmp_path))
        assert str(info.value) == expected


@pytest.mark.parametrize(
    ("call", "out"),
    [
        (imaging.identify, "PNG 10 20\nPNG 10 20\n"),  # quadro a mais
        (imaging.measure, "PNG 8 6 40 0.5 0.2\nPNG 8 6 40 0.5 0.2\n"),
    ],
)
def test_extra_output_is_ignored(
    magick: Path, programs: Any, tmp_path: Path, call: Any, out: str
) -> None:
    """Só a primeira linha conta: um quadro a mais não derruba a leitura."""
    programs.on("magick", lambda cmd: (0, out, "") if cmd[1] == "identify" else (0, "0.1", ""))
    assert call(_file(tmp_path)).width in (10, 8)


class TestProgramFailures:
    """Timeout ou programa que não abre vira ImagingError (o chamador trata um erro só)."""

    @pytest.mark.parametrize(
        "boom",
        [__import__("subprocess").TimeoutExpired(["magick"], 300), OSError("sem magick")],
    )
    def test_apply_and_to_webp(
        self, magick: Path, programs: Any, tmp_path: Path, boom: Exception
    ) -> None:
        from emupipeline.core import presets

        def fail(cmd: list[str]) -> Any:
            raise boom

        programs.on("magick", fail)
        with pytest.raises(imaging.ImagingError, match="magick não rodou"):
            imaging.to_webp(tmp_path / "a.png", tmp_path / "o", quality=80)
        with pytest.raises(imaging.ImagingError, match="magick não rodou"):
            imaging.apply(tmp_path / "a.png", tmp_path / "o", presets.parse(["strip"]), fmt="png")


def _expand_like_magick(arg: str) -> str:
    """O que o ImageMagick faz com um nome: `%d`/`%o`/`%x` viram número da cena."""
    import re as _re

    return _re.sub(r"%(\d*)[dox]", lambda m: "0".zfill(int(m.group(1) or 1)), arg)


class TestPercentInNames:
    """`50%d off.png`: o magick lia `500 off.png` e gravava num nome errado."""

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
            lambda p, o: imaging.dhash(p),
            lambda p, o: imaging.measure(p),
            lambda p, o: imaging.rmse(p, p),
            lambda p, o: imaging.to_webp(p, o, quality=80),
            lambda p, o: imaging.apply(
                p, o, __import__("emupipeline.core.presets").core.presets.parse(["strip"]),
                fmt="png"),
        ],
    )  # fmt: skip
    @pytest.mark.parametrize("where", ["50%d off", "pasta 100%x/50%o off"])
    def test_no_path_argument_has_a_percent(
        self, magick: Path, programs: Any, tmp_path: Path, call: Any, where: str
    ) -> None:
        src = tmp_path / "imgs" / f"{where}.png"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b"conteudo do usuario")
        seen: list[bytes] = []

        def answer(cmd: list[str]) -> Any:
            for a in cmd[1:]:
                if "/" in a and ":" not in a.split("/")[0]:
                    seen.append(Path(a.split("[")[0]).read_bytes())
            if cmd[-1] == "gray:-":
                return (0, bytes(72), b"")
            if cmd[1] == "compare":
                return (0, "", "0 (0)")
            if cmd[-1].startswith(("webp:", "png:")):
                Path(cmd[-1].split(":", 1)[1]).write_bytes(b"saida")
            return (0, "PNG 8 6 40 0.5 0.2\n" if cmd[1] == "identify" else "0.1", "")

        programs.on("magick", answer)
        out = src.with_suffix(".out")
        call(src, out)
        paths = self._paths_in(programs.called("magick"))
        assert paths and all("%" not in a for a in paths), paths
        assert seen and set(seen) == {b"conteudo do usuario"}  # leu o arquivo certo
        assert src.read_bytes() == b"conteudo do usuario"
        if out.exists():
            assert out.read_bytes() == b"saida"
            assert sorted(p.name for p in out.parent.iterdir()) == sorted([src.name, out.name])

    def test_end_to_end_with_fake_magick(
        self, fake_magick: Any, programs: Any, tmp_path: Path, config_factory: Any
    ) -> None:
        """O magick falso expande `%d` como o real: a imagem certa vai para o destino."""
        from emupipeline.core.transaction import atomic_write

        config_factory()

        def expanding(cmd: list[str]) -> Any:
            return fake_magick([cmd[0], *(_expand_like_magick(a) for a in cmd[1:])])

        programs.on("magick", expanding)
        tmp_path = tmp_path / "imgs"
        tmp_path.mkdir()
        src = tmp_path / "50%d off.png"
        src.write_bytes(b"PNG certo")
        (tmp_path / "500 off.png").write_bytes(b"PNG errado")
        dest = tmp_path / "50%d off.out.png"
        from emupipeline.core import presets

        with atomic_write(dest) as tmp:
            imaging.apply(src, tmp, presets.parse(["strip"]), fmt="png")
        assert dest.read_bytes() == b"PNG certo"
        assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
            ["50%d off.png", "500 off.png", "50%d off.out.png"]
        )
        assert imaging.decode_check(src) == Verified("WEBP 10x10")

    def test_failure_leaves_no_output_and_cleans_the_private_folder(
        self, magick: Path, programs: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import tempfile

        private = tmp_path / "privado"
        private.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(private))
        tmp_path = tmp_path / "imgs"
        tmp_path.mkdir()
        src = tmp_path / "50%d.png"
        src.write_bytes(b"x")

        def fail(cmd: list[str]) -> Any:
            Path(cmd[-1].split(":", 1)[1]).write_bytes(b"meio")
            return (1, "", "quebrou")

        programs.on("magick", fail)
        with pytest.raises(imaging.ImagingError, match="quebrou"):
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
            raise AssertionError("copiou em vez de criar o link")

        monkeypatch.setattr(shutil, "copyfile", no_copy)
        monkeypatch.setattr(shutil, "copy2", no_copy)
        monkeypatch.setattr(shutil, "copy", no_copy)
        import tempfile

        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # mesmo disco: link possível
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
        """O step 5 cria links simbólicos relativos: o link físico tem de ser do alvo."""
        import tempfile

        private = tmp_path / "privado"
        private.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(private))  # mesmo disco: link físico
        (tmp_path / "a").mkdir()
        real = tmp_path / "a" / "real.png"
        real.write_bytes(b"imagem do alvo")
        (private / "a").mkdir()  # o ../a/real.png visto da pasta temporária: outro arquivo
        (private / "a" / "real.png").write_bytes(b"outro arquivo")
        (tmp_path / "b 50%d").mkdir()
        src = tmp_path / "b 50%d" / "x%d.png"
        src.symlink_to(Path("..") / "a" / "real.png")
        staged: list[Path] = []

        def copy_input(cmd: list[str]) -> Any:
            # Lê a entrada como o magick: um link quebrado ou errado aparece aqui.
            given = Path(cmd[1].removesuffix("[0]"))
            staged.append(given)
            Path(cmd[-1].split(":", 1)[1]).write_bytes(given.read_bytes())
            return (0, "", "")

        programs.on("magick", copy_input)
        dest = tmp_path / "out" / "x%d.webp"
        dest.parent.mkdir()
        imaging.to_webp(src, dest, quality=80)
        assert dest.read_bytes() == b"imagem do alvo"
        assert staged[0].parent.parent == private and "%" not in str(staged[0])
        assert src.is_symlink() and src.readlink() == Path("..") / "a" / "real.png"
        assert real.read_bytes() == b"imagem do alvo"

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
            f"o magick não lê nome com % e não consegui ligar nem copiar {src}:"
            " [Errno 13] Permission denied"
        )
        assert programs.called("magick") == []
        result = imaging.decode_check(src)
        assert isinstance(result, Failed) and "nome com %" in result.reason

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
            f"a pasta temporária {private} tem %: o magick não lê nomes com %"
            " (50%d.png); escolha outra em TMPDIR"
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
        assert [n for n, _ in seen[-2:]] == ["1.png", "2.png"]  # sem o % da extensão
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
        assert str(info.value) == (
            f"não consegui gravar {dest}: [Errno 28] No space left on device"
        )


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
        programs.on("magick", lambda cmd: (1, "", "ruim"))
        with pytest.raises(imaging.ImagingError, match="ruim"):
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


class TestColorsOfALargePicture:
    """Contar todas as cores de 12 MP levava 32 s; só importa se são poucas (pixel art)."""

    def _measure(
        self, programs: Any, fake_magick: Any, tmp_path: Path, size: tuple[int, int], sample: int
    ) -> tuple[Any, list[list[str]]]:
        def answer(cmd: list[str]) -> Any:
            if cmd[1] == "identify":
                if "%k" in cmd:
                    return (0, f"{sample}\n", "")
                asked = cmd[cmd.index("-format") + 1].split()
                colors = "" if "-ping" in cmd else asked[3].replace("%k", "77")
                return (0, f"PNG {size[0]} {size[1]} {colors} 0.5 0.2\n", "")
            return (0, "0.03", "")

        programs.on("magick", answer)
        image = tmp_path / "x.png"
        image.write_bytes(b"x")
        stats = imaging.measure(image)
        return stats, [c for c in programs.called("magick") if "%k" in c]

    def test_many_colors_in_the_sample_are_enough(
        self, programs: Any, fake_magick: Any, tmp_path: Path
    ) -> None:
        stats, (cmd,) = self._measure(programs, fake_magick, tmp_path, (4000, 3000), 4097)
        assert stats.colors == 4097
        assert cmd[-1].endswith("x.png[512x512+1744+1244]")  # o meio da imagem

    def test_few_colors_in_the_sample_count_everything(
        self, programs: Any, fake_magick: Any, tmp_path: Path
    ) -> None:
        stats, samples = self._measure(programs, fake_magick, tmp_path, (4000, 3000), 4096)
        assert stats.colors == 77 and len(samples) == 1

    @pytest.mark.parametrize(("size", "sampled"), [((512, 512), 0), ((513, 512), 1)])
    def test_small_pictures_are_counted_whole(
        self, programs: Any, fake_magick: Any, tmp_path: Path, size: Any, sampled: int
    ) -> None:
        stats, samples = self._measure(programs, fake_magick, tmp_path, size, 9999)
        assert len(samples) == sampled
        assert stats.colors == (9999 if sampled else 77)

    @pytest.mark.parametrize(
        ("size", "crop"),
        [((9000, 100), "[512x512+4244+0]"), ((100, 9000), "[512x512+0+4244]")],
    )
    def test_the_sample_of_a_narrow_picture_starts_at_the_edge(
        self, programs: Any, fake_magick: Any, tmp_path: Path, size: Any, crop: str
    ) -> None:
        _, (cmd,) = self._measure(programs, fake_magick, tmp_path, size, 9999)
        assert cmd[1:] == ["identify", "-format", "%k", f"{tmp_path / 'x.png'}{crop}"]

    @pytest.mark.parametrize("parallel", [False, True])
    def test_every_call_follows_parallel(
        self, programs: Any, fake_magick: Any, tmp_path: Path, parallel: bool
    ) -> None:
        self._measure(programs, fake_magick, tmp_path, (900, 900), 9999)
        programs.envs.clear()
        imaging.measure(tmp_path / "x.png", parallel=parallel)
        assert ["MAGICK_THREAD_LIMIT" in env for env in programs.envs] == [parallel] * 4

    @pytest.mark.parametrize("stage", ["-ping", "%k", "%m %w %h 9999"])
    def test_the_reason_of_each_failure(
        self, programs: Any, fake_magick: Any, tmp_path: Path, stage: str
    ) -> None:
        def answer(cmd: list[str]) -> Any:
            if any(a.startswith(stage) for a in cmd):
                return (1, "", f"falhou em {stage}")
            return (0, "9999" if "%k" in cmd else "PNG 900 900 9999 0.5 0.2", "")

        programs.on("magick", answer)
        with pytest.raises(imaging.ImagingError, match=f"falhou em {stage}"):
            imaging.measure(tmp_path / "x.png")


class TestTimeLimit:
    """imaging.limits.time vale de verdade (antes, 300 s fixos matavam o magick antes)."""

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
    """D33: uma animação viraria o primeiro quadro, sem aviso."""

    @pytest.mark.parametrize(
        ("data", "animated"),
        [
            (_png(b"IHDR", b"acTL", b"IDAT"), True),
            (_png(b"IHDR", b"IDAT", b"acTL"), False),  # depois dos dados não vale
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
        programs.on("magick", lambda cmd: (1, "", "quebrado"))
        with pytest.raises(imaging.ImagingError, match="quebrado"):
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
        programs.on("magick", lambda cmd: (1, "", "não abre"))
        with pytest.raises(imaging.ImagingError, match="não abre"):
            imaging.to_webp(tmp_path / "sumiu.jpg", tmp_path / "o", quality=80)
        assert [c[1] for c in programs.calls] == [f"{tmp_path / 'sumiu.jpg'}[0]"]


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
    def test_by_format(  # noqa: PLR0913 — fixtures e parâmetros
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
    """D33: a imagem ampliada tem de ser a original (o real fica em integration)."""

    def _check(  # noqa: PLR0913 — as três respostas do magick simulado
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
        assert checked and str(checked) == "mesma imagem (diferença 0.100)"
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
        assert str(checked) == f"saiu com {got}; esperava 30x60"
        assert self._check(programs, tmp_path, size=size, scale=None)  # tamanho livre

    @pytest.mark.parametrize(
        ("spread", "diff", "same"),
        [
            ("0.5", "0.3", True),  # 60% da variação da original
            ("0.5", "0.31", False),
            ("0.01", "0.05", True),  # quase lisa: vale o piso
            ("0.01", "0.051", False),
        ],
    )
    def test_the_limit(  # noqa: PLR0913 — fixtures e parâmetros
        self, magick: Path, programs: Any, tmp_path: Path, spread: str, diff: str, same: bool
    ) -> None:
        checked = self._check(programs, tmp_path, spread=spread, diff=diff)
        assert bool(checked) is same

    def test_the_refusal_says_the_numbers(
        self, magick: Path, programs: Any, tmp_path: Path
    ) -> None:
        checked = self._check(programs, tmp_path, diff="0.4")
        assert str(checked) == (
            "a saída não parece a mesma imagem (diferença 0.40; aceito até 0.30)"
        )
