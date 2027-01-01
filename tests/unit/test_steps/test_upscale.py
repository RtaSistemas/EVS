"""
Step upscale_images (EVS-WO-003 T6): um upscaler só (upscayl-bin), imagem por imagem.

O upscayl-bin é simulado pelo fixture `programs` e reproduz o que o programa real
faz (conferido com o binário 20240601-103425):
- modelo inexistente: código 0, "Upscayled Successfully!" e um arquivo gravado;
- entrada ilegível: código 0, nada gravado;
- sem GPU: código 255.
Por isso o step confere o modelo antes de chamar e decodifica a saída antes de
aceitá-la. O teste real (Vulkan por software, lavapipe) está em integration.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from tests.conftest import measured

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
PNG = (FIXTURES / "valid.png").read_bytes()


@pytest.fixture
def env(tmp_project: Path, config_factory: Any, programs: Any, fake_magick: Any) -> Any:
    """upscayl-bin falso + modelos falsos + imagens de entrada."""
    exe = tmp_project / "bin" / "upscayl-bin"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    models = tmp_project / "models"
    models.mkdir()
    for name in ("realesrgan-x4plus", "realesrgan-x4plus-anime"):
        (models / f"{name}.param").write_text("7767517\n3 3\n", encoding="utf-8")
        (models / f"{name}.bin").write_bytes(b"\0" * 8)
    src = tmp_project / "output" / "images"  # paths.images (uma pasta por mídia, WO-005)
    (src / "arcade").mkdir(parents=True, exist_ok=True)
    # Conteúdos diferentes: o registro do que já foi feito é por conteúdo (WO-005 T2).
    (src / "sf2.png").write_bytes(PNG + b"sf2")
    (src / "arcade" / "kof97.png").write_bytes(PNG + b"kof97")
    (src / ".emupipeline-original").mkdir()
    (src / ".emupipeline-original" / "junk.png").write_bytes(PNG)

    def make(**upscale: Any) -> Any:
        # route=False: estes testes conferem o comando do upscayl; a rota (padrão
        # ligado, WO-004 T3) tem a classe dela, que pede route=True.
        settings = {"models_dir": str(models), "route": False, **upscale}
        config_factory(
            {
                "tools": {"upscayl": {"path": str(exe)}},
                "upscale": settings,
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        return Upscaler

    def writes_png(cmd: list[str]) -> tuple[int, str, str]:
        # Saída diferente da entrada (como a real): PNG + o nome da entrada.
        Path(cmd[cmd.index("-o") + 1]).write_bytes(
            PNG + Path(cmd[cmd.index("-i") + 1]).stem.encode() + b"x2"
        )
        return (0, "🙌 Upscayled Successfully!", "")

    programs.on("upscayl-bin", writes_png)

    class Env:
        pass

    e = Env()
    e.make, e.src, e.models, e.exe, e.programs, e.magick = (  # type: ignore[attr-defined]  # — atributos do objeto de teste
        make,
        src,
        models,
        exe,
        programs,
        fake_magick,
    )
    return e


def _calls(env: Any) -> list[list[str]]:
    return env.programs.called("upscayl-bin")


def _given(cmd: list[str]) -> str:
    """A imagem de uma chamada do upscayl-bin (`.sf2.src.png`: a cópia sem marca de rotação)."""
    return Path(cmd[cmd.index("-i") + 1]).name.removeprefix(".").removesuffix(".src.png")


def _visible(env: Any) -> list[str]:
    """Arquivos da biblioteca, fora da pasta de originais."""
    return sorted(
        p.relative_to(env.src).as_posix()
        for p in env.src.rglob("*")
        if p.is_file() and ".emupipeline-original" not in p.parts
    )


def _kept(env: Any) -> list[str]:
    return sorted(p.name for p in env.src.rglob(".emupipeline-original/*/files/*"))


class TestCommand:
    def test_one_call_per_image_with_every_option(self, env: Any) -> None:
        up = env.make(model="realesrgan-x4plus", scale=2, tile=256, gpu_id="0", threads="1:2:2")
        up().run()
        calls = _calls(env)
        assert sorted(map(_given, calls)) == ["kof97", "sf2"]
        cmd = calls[0]
        opts = {cmd[i]: cmd[i + 1] for i in range(1, len(cmd) - 1) if cmd[i].startswith("-")}
        assert opts["-n"] == "realesrgan-x4plus"
        assert opts["-m"] == str(env.models)
        assert (opts["-z"], opts["-s"]) == ("4", "2")  # escala do modelo e da saída
        assert (opts["-t"], opts["-g"], opts["-j"], opts["-f"]) == ("256", "0", "1:2:2", "png")

    def test_auto_gpu_is_not_passed(self, env: Any) -> None:
        env.make()().run()
        assert "-g" not in _calls(env)[0]

    def test_result_replaces_the_image_in_place(self, env: Any) -> None:
        """EVS-WO-005: mesma pasta; o PNG anterior vai para .emupipeline-original."""
        up = env.make(post_preset=None)()
        up.run()
        assert _visible(env) == ["arcade/kof97.webp", "sf2.webp"]
        assert _kept(env) == ["kof97.png", "sf2.png"]
        assert up.get_stats()["upscaled"] == 2
        assert not any(".emupipeline-original" in c[c.index("-i") + 1] for c in _calls(env))


class TestTrustNothingFromTheTool:
    def test_exit_zero_without_output_is_an_error(self, env: Any) -> None:
        env.programs.on("upscayl-bin", lambda cmd: (0, "🚨 Error: Couldn't read the image", ""))
        up = env.make()()
        with patch.object(up.logger, "error") as error:
            up.run()
        assert up.get_stats().get("error") == 2
        assert _visible(env) == ["arcade/kof97.png", "sf2.png"]  # nada mudou
        assert all("did not write the output" in c.args[0] for c in error.call_args_list)

    def test_output_that_does_not_decode_is_not_kept(self, env: Any) -> None:
        truncated = (FIXTURES / "truncated.webp").read_bytes()

        def garbage(cmd: list[str]) -> tuple[int, str, str]:
            Path(cmd[cmd.index("-o") + 1]).write_bytes(truncated)
            return (0, "🙌 Upscayled Successfully!", "")

        env.programs.on("upscayl-bin", garbage)
        up = env.make(post_preset=None)()
        up.run()
        assert up.get_stats().get("error") == 2
        assert _visible(env) == ["arcade/kof97.png", "sf2.png"]
        assert _kept(env) == []

    def test_over_the_time_limit_keeps_the_picture_and_says_the_setting(self, env: Any) -> None:
        import subprocess

        def slow(cmd: list[str]) -> None:
            raise subprocess.TimeoutExpired(cmd, 600)

        env.programs.on("upscayl-bin", slow)
        up = env.make(timeout_min=10)()
        with patch.object(up.logger, "error") as error:
            up.run()
        assert up.get_stats().get("error") == 2
        assert _visible(env) == ["arcade/kof97.png", "sf2.png"]
        said = [c.args[0] for c in error.call_args_list]
        assert all("10 min" in m and "upscale.timeout_min" in m for m in said)

    def test_another_picture_is_not_kept(self, env: Any) -> None:
        """D33: GPU com defeito grava preto ou lixo, que decodifica sem erro."""
        env.magick.difference = 0.4
        up = env.make()()
        with patch.object(up.logger, "error") as error:
            up.run()
        assert up.get_stats().get("error") == 2
        assert _visible(env) == ["arcade/kof97.png", "sf2.png"]
        assert all("does not look like the same picture" in c.args[0] for c in error.call_args_list)
        assert not [p.name for p in env.src.rglob(".*.png") if p.is_file()]  # nada sobrou

    @pytest.mark.parametrize("code", [-2, -15])
    def test_stopped_by_the_user_is_not_an_error(self, env: Any, code: int) -> None:
        """O Ctrl+C chega também ao upscayl-bin: a imagem não tem defeito."""
        env.programs.on("upscayl-bin", lambda cmd: (code, "", ""))
        up = env.make()()
        up.run()
        assert up.get_stats() == {"interrupted": 2} and _visible(env) == [
            "arcade/kof97.png",
            "sf2.png",
        ]

    def test_no_gpu_is_an_error(self, env: Any) -> None:
        env.programs.on("upscayl-bin", lambda cmd: (255, "🚨 Error: Invalid GPU Device", ""))
        up = env.make()()
        with patch.object(up.logger, "error") as error:
            up.run()
        assert up.get_stats().get("error") == 2
        assert all("upscayl-bin stopped with 255" in c.args[0] for c in error.call_args_list)
        assert any("Invalid GPU Device" in c.args[0] for c in error.call_args_list)


class TestModels:
    def test_unknown_model_stops_before_any_call(self, env: Any) -> None:
        """O upscayl-bin real aceita modelo inexistente e 'tem sucesso'."""
        up = env.make(model="does-not-exist")()
        with patch.object(up.logger, "error") as error:
            up.run()
        assert _calls(env) == []
        msg = " ".join(c.args[0] for c in error.call_args_list)
        assert "does-not-exist" in msg and "realesrgan-x4plus-anime" in msg

    def test_param_that_is_not_ncnn_is_refused(self, env: Any) -> None:
        (env.models / "realesrgan-x4plus.param").write_text("<html>404</html>", encoding="utf-8")
        up = env.make()()
        up.run()
        assert _calls(env) == []

    def test_installed_model_pack_is_used_without_models_dir(
        self, env: Any, monkeypatch: Any
    ) -> None:
        monkeypatch.setattr(
            "emupipeline.steps.step_upscale.installed_data_dir",
            lambda tool, name: env.models if (tool, name) == ("upscayl", "models") else None,
        )
        up = env.make(models_dir=None)()
        up.run()
        cmd = _calls(env)[0]
        assert cmd[cmd.index("-m") + 1] == str(env.models)

    def test_no_models_anywhere(self, env: Any, monkeypatch: Any) -> None:
        monkeypatch.setattr("emupipeline.steps.step_upscale.installed_data_dir", lambda *a: None)
        up = env.make(models_dir=None)()
        with patch.object(up.logger, "error") as error:
            up.run()
        assert _calls(env) == []
        assert "emupipeline tools install upscayl" in error.call_args.args[0]

    def test_a_folder_with_another_name_works(self, env: Any) -> None:
        """O upscayl-bin real recusa a pasta sem "models" no caminho (todas falhavam)."""
        mine = env.models.rename(env.models.with_name("my-upscalers"))
        seen: list[bool] = []
        env.make(models_dir=str(mine))()  # a configuração aponta para a pasta nova

        def real(cmd: list[str]) -> tuple[int, str, str]:
            folder = Path(cmd[cmd.index("-m") + 1])
            seen.append((folder / "realesrgan-x4plus.bin").is_file())
            if "models" not in str(folder).replace(str(env.src.parents[1]), ""):
                return (255, "", "Unknown model dir type")
            Path(cmd[cmd.index("-o") + 1]).write_bytes(PNG + cmd[2].encode() + b"x2")
            return (0, "", "")

        env.programs.on("upscayl-bin", real)
        up = env.make(models_dir=str(mine))()
        up.run()
        assert up.get_stats()["upscaled"] == 2 and seen == [True, True]
        used = Path(_calls(env)[0][_calls(env)[0].index("-m") + 1])
        assert not used.exists() and len(list(mine.iterdir())) == 4  # o atalho saiu; os modelos não


class TestMissingTool:
    def test_missing_upscayl_names_the_install_command(self, env: Any) -> None:
        env.exe.unlink()
        up = env.make()()
        with patch.object(up.logger, "error") as error:
            up.run()
        assert _calls(env) == []
        assert any("emupipeline tools install upscayl" in c.args[0] for c in error.call_args_list)


class TestNotTwice:
    """EVS-WO-005 T2: no lugar, a próxima execução não amplia de novo (2× não vira 4×)."""

    def test_second_run_does_nothing(self, env: Any) -> None:
        env.make(post_preset=None)().run()
        calls = len(_calls(env))
        up = env.make(post_preset=None)()
        up.run()
        assert len(_calls(env)) == calls
        assert up.get_stats()["already_done"] == 2

    def test_edited_file_runs_again(self, env: Any) -> None:
        env.make(post_preset=None)().run()
        (env.src / "sf2.webp").write_bytes(PNG + b"editada")  # o usuário trocou a imagem
        up = env.make(post_preset=None)()
        up.run()
        assert [_given(c) for c in _calls(env)[2:]] == ["sf2"]

    def test_other_settings_do_not_enlarge_its_own_output(self, env: Any) -> None:
        """Escala nova não amplia de novo o que o upscale já ampliou (2× viraria 6×)."""
        env.make(post_preset=None)().run()
        up = env.make(post_preset=None, scale=3, model="realesrgan-x4plus-anime")()
        up.run()
        assert len(_calls(env)) == 2
        assert up.get_stats() == {"already_done": 2}

    def test_a_later_preset_does_not_make_it_new(self, env: Any) -> None:
        """upscale → preset → upscale: o preset muda o conteúdo, mas a imagem já foi ampliada."""
        from emupipeline.steps.step_presets import ImagePresets

        env.make(post_preset=None)().run()
        presets = ImagePresets(mode=ExecutionMode.NORMAL)
        presets.run()
        # O simulador grava o mesmo WebP para as duas, e o registro é por conteúdo: se uma
        # termina antes de a outra começar, a outra conta como feita.
        stats = presets.get_stats()
        assert stats["applied"] + stats.get("already_done", 0) == 2
        up = env.make(post_preset=None)()
        up.run()
        assert len(_calls(env)) == 2
        assert up.get_stats()["already_done"] == 2


class TestDoneBeforeReplace:
    """O registro do que foi feito vale antes de a saída substituir o anterior."""

    def test_registry_failure_leaves_the_original(self, env: Any) -> None:
        """Gravar e só depois registrar: um erro (ou kill) no meio ampliava de novo (4×)."""
        up = env.make(post_preset=None)()
        with patch("emupipeline.core.done.mark_done", side_effect=RuntimeError("database locked")):
            up.run()
        assert up.get_stats()["error"] == 2
        assert _visible(env) == ["arcade/kof97.png", "sf2.png"]
        assert (env.src / "sf2.png").read_bytes() == PNG + b"sf2"

    @pytest.mark.parametrize("route", ["neural", "nearest"])
    def test_output_is_done_when_it_appears(self, env: Any, route: str) -> None:
        up = env.make(post_preset=None)()
        seen: list[bool] = []
        real = up.replace_in_place

        def spy(src: Path, dest: Path, write: Any, **kw: Any) -> None:
            real(src, dest, write, **kw)
            seen.append(up.already_done(dest, "k"))

        up.replace_in_place = spy  # type: ignore[method-assign]  # — espia do teste
        with patch.object(up, "mark_done", side_effect=AssertionError("too late")):
            up._check_tool() and up._check_model()
            up._key = "k"
            getattr(up, f"_{route}")(env.src / "sf2.png", env.src / "sf2.webp")
        assert seen == [True]


class TestSharpen:
    def test_post_preset_runs_before_the_output_exists(self, env: Any) -> None:
        up = env.make(post_preset="sharpen_strong")()
        up.run()
        sharpen = [c for c in env.programs.called("magick") if "-unsharp" in c]
        assert len(sharpen) == 2
        assert sharpen[0][sharpen[0].index("-unsharp") + 1] == "0x1.2+1.5+0.01"
        assert all(c[-1].startswith("webp:") for c in sharpen)
        assert _visible(env) == ["arcade/kof97.webp", "sf2.webp"]

    def test_no_post_preset_no_sharpen(self, env: Any) -> None:
        env.make(post_preset=None)().run()
        assert not [c for c in env.programs.called("magick") if "-unsharp" in c]

    def test_no_sharpening_by_default(self, config_factory: Any) -> None:
        """Medido com arte real: depois da rede, a nitidez só afasta da verdadeira."""
        from emupipeline.core.config_schema import UpscaleConfig

        assert UpscaleConfig().post_preset is None

    def test_unknown_post_preset_is_refused_at_config_load(self, config_factory: Any) -> None:
        with pytest.raises(SystemExit, match="post_preset"):
            config_factory({"upscale": {"post_preset": "does_not_exist"}})


class TestRoute:
    """upscale.route: a triagem decide o que cada imagem precisa (WO-003 T10)."""

    def _measures(self, env: Any, sizes: dict[str, tuple[int, int, int, float, bool]]) -> None:
        """nome → (largura, altura, cores, desvio, contorno duro) que o magick simulado responde."""

        # Conteúdos diferentes: o cache da triagem é por conteúdo (iguais = mesma medida).
        def answer(cmd: list[str]) -> Any:  # noqa: PLR0911 — uma resposta por tipo de comando
            if cmd[1] == "-version":
                return (0, "Version: ImageMagick 7.1.2-35", "")
            name = Path(next(a for a in cmd[1:] if a.startswith("/")).split("[")[0]).name
            own = name.startswith(".")  # .sf2.src.png e .sf2.raw.png: o step mede as dele
            w, h, colors, sd, hard = sizes.get(name, (320, 240, 5000, 0.2, False))
            if own:
                return env.magick(cmd)
            if cmd[1] == "identify":
                return (0, f"PNG {w} {h}\n", "")
            known = measured(cmd, size=(w, h), colors=colors, spread=sd, contrast=sd, hard=hard)
            if known:
                return known
            return env.magick(cmd)

        env.programs.on("magick", answer)

    def test_each_source_image_is_read_once_for_its_hash(
        self, env: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Já feito? → triagem → pasta de originais: antes 3 leituras do mesmo PNG, agora 1."""
        from emupipeline.core import hashing

        self._measures(env, {})
        reads: list[str] = []
        real = hashing.file_digest

        def counting(path: Path, algo: str = "sha256") -> str:
            reads.append(path.name)
            return real(path, algo)

        monkeypatch.setattr(hashing, "file_digest", counting)
        env.make(post_preset=None, route=True)().run()
        sources = [name for name in reads if name in ("sf2.png", "kof97.png")]
        assert sorted(sources) == ["kof97.png", "sf2.png"], reads

    def test_route_is_on_by_default(self, config_factory: Any) -> None:
        """Decisão do dono (EVS-WO-004 T3)."""
        assert config_factory().schema.upscale.route is True

    def test_route_off_upscales_everything(self, env: Any) -> None:
        self._measures(env, {"sf2.png": (1920, 1080, 5000, 0.2, False)})
        env.make(post_preset=None, route=False)().run()
        assert len(_calls(env)) == 2

    @pytest.mark.parametrize("route", [True, False])
    @pytest.mark.parametrize(
        ("size", "limit", "enlarged"),
        [
            ((1920, 1080), {}, True),  # antes: pulada em silêncio a partir de 640 px
            ((3840, 2160), {}, True),  # 4K ainda amplia (decisão do dono, 2026-12-30)
            ((3841, 2160), {}, False),
            ((2160, 3841), {}, False),
            ((900, 900), {"max_long_side": 800}, False),
            ((8000, 8000), {"max_long_side": 0}, True),  # 0 = sem limite
        ],
    )
    def test_only_larger_than_the_limit_is_skipped(
        self, env: Any, route: bool, size: tuple[int, int], limit: dict[str, int], enlarged: bool
    ) -> None:
        self._measures(env, {"sf2.png": (*size, 5000, 0.2, False)})
        up = env.make(post_preset=None, route=route, **limit)()
        up.run()
        assert up.get_stats().get("skipped_large_enough", 0) == (0 if enlarged else 1)
        assert up.get_stats()["upscaled"] == (2 if enlarged else 1)

    def test_too_large_is_skipped_by_the_header_alone(self, env: Any) -> None:
        """Medir uma imagem de 12 MP levava 40 s, para depois pulá-la pelo tamanho."""
        self._measures(env, dict.fromkeys(("sf2.png", "kof97.png"), (5000, 9, 9, 0.0, False)))
        env.make(post_preset=None, route=True)().run()
        images = [c for c in env.programs.called("magick") if c[1] != "-version"]
        assert len(images) == 2 and all("-ping" in c for c in images)

    @pytest.mark.parametrize("mode", [ExecutionMode.NORMAL, ExecutionMode.DRY_RUN])
    def test_an_almost_plain_picture_is_enlarged_too(self, env: Any, mode: ExecutionMode) -> None:
        """Decisão do dono (2026-12-31): imagem quase de uma cor só não é pulada."""
        self._measures(env, {"kof97.png": (320, 240, 1, 0.0, False)})
        up = env.make(post_preset=None, route=True)(mode=mode)
        up.run()
        done = "upscaled" if mode == ExecutionMode.NORMAL else "dry_run"
        assert up.get_stats()[done] == 2
        assert not [k for k in up.get_stats() if k.startswith("skipped")]

    def test_pixel_art_is_scaled_by_nearest_neighbour(self, env: Any) -> None:
        self._measures(env, {"sf2.png": (320, 224, 40, 0.3, True)})
        up = env.make(post_preset=None, route=True, scale=3)()
        up.run()
        called = [_given(c) for c in _calls(env)]
        assert called == ["kof97"]  # só a imagem comum vai para a rede neural
        scale = [c for c in env.programs.called("magick") if "-scale" in c]
        assert len(scale) == 1 and scale[0][scale[0].index("-scale") + 1] == "300%"
        assert "point" in scale[0]
        assert up.get_stats()["nearest_scaled"] == 1
        assert (env.src / "sf2.webp").is_file()


class TestSimulationMatchesTheRealRun:
    """A simulação dizia que tudo seria ampliado; a execução real pulava ou mudava a rota."""

    _measures = TestRoute._measures
    SIZES = {
        "sf2.png": (5000, 1080, 5000, 0.2, False),
        "kof97.png": (320, 224, 40, 0.3, True),
    }

    def test_dry_run_tells_skips_and_pixel_art(self, env: Any) -> None:
        self._measures(env, self.SIZES)
        up = env.make(post_preset=None, route=True)(mode=ExecutionMode.DRY_RUN)
        up.run()
        stats = up.get_stats()
        assert (stats["skipped_large_enough"], stats["dry_run"]) == (1, 1)
        assert stats["dry_run_pixel_art"] == 1
        assert _calls(env) == []

    def test_audit_records_only_what_would_change(self, env: Any) -> None:
        self._measures(env, self.SIZES)
        report = AuditReport()
        env.make(post_preset=None, route=True)(mode=ExecutionMode.AUDIT, audit=report).run()
        (entry,) = report.entries()
        assert Path(entry.source).name == "kof97.png" and "nearest neighbor" in entry.reason

    @pytest.mark.parametrize("mode", [ExecutionMode.NORMAL, ExecutionMode.DRY_RUN])
    def test_a_broken_file_is_skipped_with_the_reason(self, env: Any, mode: ExecutionMode) -> None:
        """Vazio, cortado, página salva como .png: não é defeito do step (nem para o lote)."""
        for n, body in enumerate((b"", PNG[:-20], b"<html>", b"<html>2", b"<html>3")):
            (env.src / f"bad{n}.png").write_bytes(body)
        up = env.make(route=True)(mode=mode)
        up.run()
        stats = up.get_stats()
        assert stats["skipped_bad_picture"] == 5 and "error" not in stats
        assert sorted(map(_given, _calls(env))) == (
            ["kof97", "sf2"] if mode == ExecutionMode.NORMAL else []
        )

    @pytest.mark.parametrize(("height", "calls"), [(1, 0), (2, 2)])
    def test_one_pixel_high_does_not_go_to_the_network(
        self, env: Any, height: int, calls: int
    ) -> None:
        """A rede inventa a cor de uma imagem de 1 pixel: dava erro sem haver defeito."""
        fake = env.programs.handlers["magick"]
        env.programs.on(
            "magick",
            lambda cmd: (
                (0, f"PNG 10 {height}\n", "")
                if "%m %w %h\n" in cmd and ".raw." not in cmd[-1]
                else fake(cmd)
            ),
        )
        env.magick.scale = height * 2 / 10
        env.make()().run()
        assert len(_calls(env)) == calls

    @pytest.mark.parametrize(
        ("side", "fmt", "skipped"),
        [(8191, "webp", 0), (8192, "webp", 2), (8192, "png", 0), (16001, "png", 2)],
    )
    def test_a_result_the_format_cannot_hold_is_skipped_before_the_work(
        self, env: Any, side: int, fmt: str, skipped: int
    ) -> None:
        size = lambda cmd: (0, f"PNG {side} 10\n", "") if cmd[1] == "identify" else None  # noqa: E731 — resposta curta
        fake = env.programs.handlers["magick"]
        ask = lambda cmd: "%[colorspace]\n" not in cmd and "%n\n" not in cmd  # noqa: E731 — idem
        env.programs.on("magick", lambda cmd: (size(cmd) if ask(cmd) else None) or fake(cmd))
        up = env.make(max_long_side=0, output_format=fmt)(mode=ExecutionMode.DRY_RUN)
        up.run()
        assert up.get_stats().get("skipped_too_large", 0) == skipped

    def test_an_unreadable_picture_is_an_error_in_every_mode(self, env: Any) -> None:
        env.programs.on("magick", lambda cmd: (1, "", "corrupt"))
        with patch("emupipeline.core.imaging.version", return_value="7"):
            up = env.make(post_preset=None, route=True)(mode=ExecutionMode.DRY_RUN)
            up.run()
        assert up.get_stats()["error"] == 2

    def test_measuring_writes_nothing(self, env: Any, tmp_project: Path) -> None:
        self._measures(env, self.SIZES)
        env.make(post_preset=None, route=True)(mode=ExecutionMode.DRY_RUN).run()
        assert not (tmp_project / ".emupipeline" / "state.db").exists()


class TestModes:
    def test_dry_run_creates_nothing(self, env: Any) -> None:
        env.make()(mode=ExecutionMode.DRY_RUN).run()
        assert _calls(env) == []
        assert _visible(env) == ["arcade/kof97.png", "sf2.png"] and _kept(env) == []

    def test_audit_records_and_creates_nothing(self, env: Any) -> None:
        report = AuditReport()
        env.make()(mode=ExecutionMode.AUDIT, audit=report).run()
        assert _calls(env) == []
        assert _visible(env) == ["arcade/kof97.png", "sf2.png"] and _kept(env) == []
        assert sorted(Path(e.source).name for e in report.entries()) == ["kof97.png", "sf2.png"]

    def test_simulation_uses_the_cpu_threads(self, env: Any) -> None:
        """Só a GPU pede uma imagem por vez; simular mede com a CPU."""
        up = env.make(parallel=1)
        normal = up.__mro__[1].threads.fget  # BaseProcessor.threads
        for mode in (ExecutionMode.DRY_RUN, ExecutionMode.AUDIT):
            step = up(mode=mode, audit=AuditReport())
            assert step.threads == normal(step) > 1

    @pytest.mark.parametrize(("parallel", "limit"), [(1, None), (2, "1")])
    def test_one_picture_at_a_time_uses_every_core(
        self, env: Any, parallel: int, limit: str | None
    ) -> None:
        env.make(parallel=parallel, route=True, post_preset="sharpen_strong")().run()
        envs = [e for e in env.programs.envs if "MAGICK_MEMORY_LIMIT" in e]
        assert envs and {e.get("MAGICK_THREAD_LIMIT") for e in envs} == {limit}

    def test_images_at_once_follow_upscale_parallel(self, env: Any) -> None:
        assert env.make(parallel=1)().threads == 1
        assert env.make(parallel=2)().threads == 2


@pytest.mark.parametrize(("minutes", "seconds"), [(None, 1800), (0, None), (10, 600)])
def test_time_limit_comes_from_the_config(config_factory, minutes, seconds):
    config_factory({} if minutes is None else {"upscale": {"timeout_min": minutes}})
    from emupipeline.core import limits
    from emupipeline.core.config import get_config

    assert limits.seconds(get_config().schema.upscale.timeout_min) == seconds
