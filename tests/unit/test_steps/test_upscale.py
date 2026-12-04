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
    src = tmp_project / "source" / "images"
    (src / "arcade").mkdir(parents=True, exist_ok=True)
    (src / "sf2.png").write_bytes(PNG)
    (src / "arcade" / "kof97.png").write_bytes(PNG)
    (src / ".emupipeline-original").mkdir()
    (src / ".emupipeline-original" / "lixo.png").write_bytes(PNG)
    out = tmp_project / "output" / "images_upscaled"

    def make(output: Path | None = None, **upscale: Any) -> Any:
        # route=False: estes testes conferem o comando do upscayl; a rota (padrão
        # ligado, WO-004 T3) tem a classe dela, que pede route=True.
        settings = {"models_dir": str(models), "route": False, **upscale}
        config_factory(
            {
                "tools": {"upscayl": {"path": str(exe)}},
                "paths": {"upscale_input": str(src), "upscale_output": str(output or out)},
                "upscale": settings,
            }
        )
        from emupipeline.steps.step_upscale import Upscaler

        return Upscaler

    def writes_png(cmd: list[str]) -> tuple[int, str, str]:
        Path(cmd[cmd.index("-o") + 1]).write_bytes(PNG)
        return (0, "🙌 Upscayled Successfully!", "")

    programs.on("upscayl-bin", writes_png)

    class Env:
        pass

    e = Env()
    e.make, e.src, e.out, e.models, e.exe, e.programs, e.magick = (  # type: ignore[attr-defined]  # — atributos do objeto de teste
        make,
        src,
        out,
        models,
        exe,
        programs,
        fake_magick,
    )
    return e


def _calls(env: Any) -> list[list[str]]:
    return env.programs.called("upscayl-bin")


class TestCommand:
    def test_one_call_per_image_with_every_option(self, env: Any) -> None:
        up = env.make(model="realesrgan-x4plus", scale=2, tile=256, gpu_id="0", threads="1:2:2")
        up().run()
        calls = _calls(env)
        assert sorted(Path(c[c.index("-i") + 1]).name for c in calls) == ["kof97.png", "sf2.png"]
        cmd = calls[0]
        opts = {cmd[i]: cmd[i + 1] for i in range(1, len(cmd) - 1) if cmd[i].startswith("-")}
        assert opts["-n"] == "realesrgan-x4plus"
        assert opts["-m"] == str(env.models)
        assert (opts["-z"], opts["-s"]) == ("4", "2")  # escala do modelo e da saída
        assert (opts["-t"], opts["-g"], opts["-j"], opts["-f"]) == ("256", "0", "1:2:2", "webp")

    def test_auto_gpu_is_not_passed(self, env: Any) -> None:
        env.make()().run()
        assert "-g" not in _calls(env)[0]

    def test_output_tree_mirrors_input_and_skips_dot_folders(self, env: Any) -> None:
        up = env.make(post_preset=None)()
        up.run()
        assert sorted(p.relative_to(env.out).as_posix() for p in env.out.rglob("*.webp")) == [
            "arcade/kof97.webp",
            "sf2.webp",
        ]
        assert up.get_stats()["upscaled"] == 2
        assert not any(".emupipeline-original" in c[c.index("-i") + 1] for c in _calls(env))


class TestTrustNothingFromTheTool:
    def test_exit_zero_without_output_is_an_error(self, env: Any) -> None:
        env.programs.on("upscayl-bin", lambda cmd: (0, "🚨 Error: Couldn't read the image", ""))
        up = env.make()()
        with patch.object(up.logger, "error") as error:
            up.run()
        assert up.get_stats().get("error") == 2
        assert not list(env.out.rglob("*.webp"))
        assert all("não gravou a saída" in c.args[0] for c in error.call_args_list)

    def test_output_that_does_not_decode_is_not_kept(self, env: Any) -> None:
        truncated = (FIXTURES / "truncated.webp").read_bytes()

        def garbage(cmd: list[str]) -> tuple[int, str, str]:
            Path(cmd[cmd.index("-o") + 1]).write_bytes(truncated)
            return (0, "🙌 Upscayled Successfully!", "")

        env.programs.on("upscayl-bin", garbage)
        up = env.make(post_preset=None)()
        up.run()
        assert up.get_stats().get("error") == 2
        assert not [p for p in env.out.rglob("*") if p.is_file()]

    def test_no_gpu_is_an_error(self, env: Any) -> None:
        env.programs.on("upscayl-bin", lambda cmd: (255, "🚨 Error: Invalid GPU Device", ""))
        up = env.make()()
        with patch.object(up.logger, "error") as error:
            up.run()
        assert up.get_stats().get("error") == 2
        assert all("upscayl-bin saiu com 255" in c.args[0] for c in error.call_args_list)
        assert any("Invalid GPU Device" in c.args[0] for c in error.call_args_list)


class TestModels:
    def test_unknown_model_stops_before_any_call(self, env: Any) -> None:
        """O upscayl-bin real aceita modelo inexistente e 'tem sucesso'."""
        up = env.make(model="nao-existe")()
        with patch.object(up.logger, "error") as error:
            up.run()
        assert _calls(env) == []
        msg = " ".join(c.args[0] for c in error.call_args_list)
        assert "nao-existe" in msg and "realesrgan-x4plus-anime" in msg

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


class TestMissingTool:
    def test_missing_upscayl_names_the_install_command(self, env: Any) -> None:
        env.exe.unlink()
        up = env.make()()
        with patch.object(up.logger, "error") as error:
            up.run()
        assert _calls(env) == []
        assert any("emupipeline tools install upscayl" in c.args[0] for c in error.call_args_list)


class TestExistingOutputs:
    def test_good_output_is_skipped(self, env: Any) -> None:
        (env.out / "arcade").mkdir(parents=True)
        (env.out / "sf2.webp").write_bytes((FIXTURES / "valid.webp").read_bytes())
        up = env.make()()
        up.run()
        assert [Path(c[c.index("-i") + 1]).name for c in _calls(env)] == ["kof97.png"]
        assert up.get_stats()["skipped_exists"] == 1

    def test_reverify_redoes_a_broken_output(self, env: Any) -> None:
        from emupipeline.core.context import run_overrides

        env.out.mkdir(parents=True)
        broken = env.out / "sf2.webp"
        broken.write_bytes((FIXTURES / "truncated.webp").read_bytes())
        up = env.make(post_preset=None)()
        with run_overrides(reverify=True):
            up.run()
        assert sorted(Path(c[c.index("-i") + 1]).name for c in _calls(env)) == [
            "kof97.png",
            "sf2.png",
        ]
        assert broken.read_bytes() == PNG  # refeito (o simulado grava o PNG)
        assert up.trashed_bytes > 0  # o quebrado foi para a lixeira


class TestSharpen:
    def test_post_preset_runs_before_the_output_exists(self, env: Any) -> None:
        up = env.make(post_preset="nitidez_forte")()
        up.run()
        sharpen = [c for c in env.programs.called("magick") if "-unsharp" in c]
        assert len(sharpen) == 2
        assert sharpen[0][sharpen[0].index("-unsharp") + 1] == "0x1.2+1.5+0.01"
        assert all(c[-1].startswith("webp:") for c in sharpen)
        assert sorted(p.name for p in env.out.rglob("*") if p.is_file()) == [
            "kof97.webp",
            "sf2.webp",
        ]

    def test_no_post_preset_no_sharpen(self, env: Any) -> None:
        env.make(post_preset=None)().run()
        assert not [c for c in env.programs.called("magick") if "-unsharp" in c]

    def test_unknown_post_preset_is_refused_at_config_load(self, config_factory: Any) -> None:
        with pytest.raises(SystemExit, match="post_preset"):
            config_factory({"upscale": {"post_preset": "nao_existe"}})


class TestRoute:
    """upscale.route: a triagem decide o que cada imagem precisa (WO-003 T10)."""

    def _measures(self, env: Any, sizes: dict[str, tuple[int, int, int, str, str]]) -> None:
        """nome → (largura, altura, cores, desvio, nitidez) que o magick simulado responde."""
        # Conteúdos diferentes: o cache da triagem é por conteúdo (iguais = mesma medida).
        (env.src / "arcade" / "kof97.png").write_bytes(PNG + b"kof97")

        def answer(cmd: list[str]) -> Any:
            if cmd[1] == "-version":
                return (0, "Version: ImageMagick 7.1.2-35", "")
            name = Path(next(a for a in cmd[1:] if a.startswith("/")).split("[")[0]).name
            w, h, colors, sd, sharp = sizes.get(name, (320, 240, 5000, "0.2", "0.03"))
            if cmd[1] == "identify":
                return (0, f"PNG {w} {h} {colors} 0.5 {sd}\n", "")
            if "-compare" in cmd:
                return (0, sharp, "")
            if cmd[-1] == "gray:-":
                return (0, bytes(range(9)) * 8, b"")
            return env.magick(cmd)

        env.programs.on("magick", answer)

    def test_route_is_on_by_default(self, config_factory: Any) -> None:
        """Decisão do dono (EVS-WO-004 T3)."""
        assert config_factory().schema.upscale.route is True

    def test_route_off_upscales_everything(self, env: Any) -> None:
        self._measures(env, {"sf2.png": (1920, 1080, 5000, "0.2", "0.03")})
        env.make(post_preset=None, route=False)().run()
        assert len(_calls(env)) == 2

    def test_large_and_blank_are_skipped(self, env: Any) -> None:
        self._measures(
            env,
            {
                "sf2.png": (1920, 1080, 5000, "0.2", "0.03"),
                "kof97.png": (320, 240, 1, "0.0", "0.0"),
            },
        )
        up = env.make(post_preset=None, route=True)()
        up.run()
        assert _calls(env) == []
        stats = up.get_stats()
        assert (stats["skipped_large_enough"], stats["skipped_blank"]) == (1, 1)

    def test_pixel_art_is_scaled_by_nearest_neighbour(self, env: Any) -> None:
        self._measures(env, {"sf2.png": (320, 224, 40, "0.3", "0.12")})
        up = env.make(post_preset=None, route=True, scale=3)()
        up.run()
        called = [Path(c[c.index("-i") + 1]).name for c in _calls(env)]
        assert called == ["kof97.png"]  # só a imagem comum vai para a rede neural
        scale = [c for c in env.programs.called("magick") if "-scale" in c]
        assert len(scale) == 1 and scale[0][scale[0].index("-scale") + 1] == "300%"
        assert "point" in scale[0]
        assert up.get_stats()["nearest_scaled"] == 1
        assert (env.out / "sf2.webp").is_file()


class TestModes:
    def test_dry_run_creates_nothing(self, env: Any) -> None:
        env.make()(mode=ExecutionMode.DRY_RUN).run()
        assert _calls(env) == []
        assert not env.out.exists()

    def test_audit_records_and_creates_nothing(self, env: Any) -> None:
        report = AuditReport()
        env.make()(mode=ExecutionMode.AUDIT, audit=report).run()
        assert _calls(env) == []
        assert not env.out.exists()
        assert sorted(Path(e.source).name for e in report.entries()) == ["kof97.png", "sf2.png"]

    def test_images_at_once_follow_upscale_parallel(self, env: Any) -> None:
        assert env.make(parallel=1)().threads == 1
        assert env.make(parallel=2)().threads == 2


class TestOutputFolder:
    """A saída não pode ser a entrada nem ficar acima dela (achado no Steam Deck do dono)."""

    @pytest.mark.parametrize("where", ["same", "parent"])
    def test_output_containing_the_input_is_an_error(self, env: Any, where: str) -> None:
        src = env.src
        up = env.make(output=src if where == "same" else src.parent)()
        up.run()
        assert up.get_stats().get("error") == 1
        assert _calls(env) == []
