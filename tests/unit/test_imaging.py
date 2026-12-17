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
        # A transparência fica (logos): nada de fundo branco pintado por baixo.
        assert "-alpha" not in cmd and "-background" not in cmd
        assert cmd[-1] == f"webp:{out}"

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
                lambda p: ["identify", "-format", "%m %w %h\n", f"{p}[0]"],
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
                lambda p: [f"{p}[0]", "-quality", "85", "-define", "webp:method=4",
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
                lambda p: [f"{p}[0]", "-strip", f"png:{p.with_suffix('.o')}"],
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
        assert kw["timeout"] == imaging.TIMEOUT_S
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
