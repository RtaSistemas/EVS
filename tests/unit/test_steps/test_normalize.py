"""Step image_normalize (EVS-WO-003 T12): perfil por pasta de mídia, variante por aparelho."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.fixture
def norm_env(tmp_project: Path, config_factory: Any, fake_magick: Any, programs: Any) -> Any:
    src = tmp_project / "output" / "images"
    png = (FIXTURES / "valid.png").read_bytes()
    for rel in ("snes/covers/mario.png", "snes/marquees/mario.jpg", "snes/screenshots/a.png",
                "snes/fanart/x.png"):  # fmt: skip
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_bytes(png)
    out = tmp_project / "output" / "normalizadas"

    def make(**normalize: Any) -> Any:
        config_factory(
            {"imaging": {"normalize": {"folder": str(src), "output_dir": str(out), **normalize}}}
        )
        from emupipeline.steps.step_normalize import ImageNormalize

        return ImageNormalize

    class Env:
        pass

    e = Env()
    e.make, e.src, e.out, e.programs, e.magick = make, src, out, programs, fake_magick  # type: ignore[attr-defined]  # — atributos do objeto de teste
    return e


def _cmd_for(env: Any, name: str) -> list[str]:
    return next(c for c in env.programs.called("magick") if any(name in a for a in c[1:2]))


class TestProfiles:
    def test_each_media_folder_gets_its_profile_and_others_are_skipped(self, norm_env: Any) -> None:
        before = {p: p.read_bytes() for p in norm_env.src.rglob("*") if p.is_file()}
        step = norm_env.make()()
        step.run()
        made = sorted(
            p.relative_to(norm_env.out).as_posix() for p in norm_env.out.rglob("*") if p.is_file()
        )
        # Logo sai em PNG (transparência), mesmo vindo de JPEG; fanart não tem perfil.
        assert made == ["snes/covers/mario.png", "snes/marquees/mario.png",
                        "snes/screenshots/a.png"]  # fmt: skip
        assert step.get_stats()["normalized"] == 3
        assert step.get_stats()["no_profile"] == 1
        assert {p: p.read_bytes() for p in norm_env.src.rglob("*") if p.is_file()} == before

    def test_logo_is_trimmed_and_gets_transparency(self, norm_env: Any) -> None:
        norm_env.make()().run()
        cmd = _cmd_for(norm_env, "marquees")
        assert "-trim" in cmd and "-transparent" in cmd
        assert cmd[-1].startswith("png:")

    @pytest.mark.parametrize(("device", "box"), [("deck", "512x512>"), ("tv", "1024x1024>")])
    def test_device_variant_sets_the_size(self, norm_env: Any, device: str, box: str) -> None:
        norm_env.make(device=device)().run()
        cmd = _cmd_for(norm_env, "covers")
        assert cmd[cmd.index("-resize") + 1] == box

    def test_every_es_de_image_folder_has_a_default_profile(self, config_factory: Any) -> None:
        """Pastas de imagem do ES-DE (D16), menos miximages (o ES-DE gera) e fanart/custom."""
        cfg = config_factory()
        profiles = cfg.get("imaging").normalize.profiles
        assert set(profiles) == {"3dboxes", "backcovers", "covers", "marquees", "physicalmedia",
                                 "screenshots", "titlescreens"}  # fmt: skip

    def test_user_profile_overrides_the_folder_map(self, norm_env: Any) -> None:
        norm_env.make(profiles={"fanart": "nitidez_suave"})().run()
        made = {p.name for p in norm_env.out.rglob("*") if p.is_file()}
        assert made == {"x.png"}  # o mapa do usuário substitui o padrão inteiro

    def test_unknown_preset_in_profiles_is_refused_at_load(self, norm_env: Any) -> None:
        with pytest.raises(SystemExit, match="fantasma"):
            norm_env.make(profiles={"covers": "fantasma"})

    def test_output_inside_source_is_not_read_back(self, norm_env: Any) -> None:
        inside = norm_env.src / "_normalizadas"
        norm_env.make(output_dir=str(inside))().run()
        norm_env.make(output_dir=str(inside))().run()
        made = sorted(p.relative_to(inside).as_posix() for p in inside.rglob("*") if p.is_file())
        assert len(made) == 3 and not any(m.startswith("_normalizadas") for m in made)


class TestRerun:
    def test_up_to_date_output_is_skipped(self, norm_env: Any) -> None:
        norm_env.make()().run()
        calls = len(norm_env.programs.called("magick"))
        step = norm_env.make()()
        step.run()
        assert step.get_stats()["up_to_date"] == 3
        assert len(norm_env.programs.called("magick")) == calls

    def test_changed_source_replaces_the_output_through_the_trash(self, norm_env: Any) -> None:
        import os

        norm_env.make()().run()
        cover = norm_env.src / "snes" / "covers" / "mario.png"
        out = norm_env.out / "snes" / "covers" / "mario.png"
        os.utime(out, (1, 1))  # saída mais velha que a fonte
        step = norm_env.make()()
        step.run()
        assert step.get_stats()["normalized"] == 1
        assert step.trashed_bytes > 0
        assert out.stat().st_mtime > cover.stat().st_mtime - 1


class TestFailure:
    def test_output_that_does_not_decode_is_not_kept(self, norm_env: Any) -> None:
        truncated = (FIXTURES / "truncated.webp").read_bytes()

        def broken(cmd: list[str]) -> Any:
            if cmd[-1].startswith("png:/"):
                Path(cmd[-1].split(":", 1)[1]).write_bytes(truncated)
                return None
            return norm_env.magick(cmd)

        norm_env.programs.on("magick", broken)
        step = norm_env.make()()
        step.run()
        assert step.get_stats().get("error") == 3
        assert not [p for p in norm_env.out.rglob("*") if p.is_file()]


class TestModes:
    @pytest.mark.parametrize("mode", [ExecutionMode.DRY_RUN, ExecutionMode.AUDIT])
    def test_safe_modes_write_nothing(self, norm_env: Any, mode: ExecutionMode) -> None:
        report = AuditReport()
        norm_env.make()(mode=mode, audit=report).run()
        assert norm_env.programs.called("magick") == []
        assert not norm_env.out.exists()
        if mode == ExecutionMode.AUDIT:
            assert len(report.entries()) == 3

    def test_normal_mode_writes(self, norm_env: Any) -> None:
        norm_env.make()(mode=ExecutionMode.NORMAL).run()
        assert norm_env.out.exists()


@pytest.mark.parametrize("where", ["same", "parent"])
def test_output_containing_the_input_is_an_error(norm_env: Any, where: str) -> None:
    """A saída não pode ser a entrada nem ficar acima dela: tudo seria ignorado."""
    src = norm_env.src
    step = norm_env.make(output_dir=str(src if where == "same" else src.parent))()
    step.run()
    assert step.get_stats().get("error") == 1
    assert norm_env.programs.called("magick") == []
