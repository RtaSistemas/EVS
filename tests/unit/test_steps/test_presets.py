"""Step image_presets (EVS-WO-003 T9; no lugar pela EVS-WO-005): o anterior vai para os originais."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.fixture
def preset_env(tmp_project: Path, config_factory: Any, fake_magick: Any, programs: Any) -> Any:
    src = tmp_project / "output" / "images"  # paths.images
    (src / "arcade").mkdir(parents=True, exist_ok=True)
    png = (FIXTURES / "valid.png").read_bytes()
    (src / "sf2.png").write_bytes(png + b"sf2")  # conteúdos diferentes (core.done)
    (src / "arcade" / "kof97.png").write_bytes(png + b"kof97")

    def make(**apply: Any) -> Any:
        config_factory({"imaging": {"apply": {"preset": "nitidez_suave", **apply}}})
        from emupipeline.steps.step_presets import ImagePresets

        return ImagePresets

    class Env:
        pass

    e = Env()
    e.make, e.src, e.programs, e.magick = make, src, programs, fake_magick  # type: ignore[attr-defined]  # — atributos do objeto de teste
    return e


def _visible(env: Any) -> dict[str, bytes]:
    return {
        p.relative_to(env.src).as_posix(): p.read_bytes()
        for p in env.src.rglob("*")
        if p.is_file() and ".emupipeline-original" not in p.parts
    }


def _kept(env: Any) -> list[str]:
    return sorted(p.name for p in env.src.rglob(".emupipeline-original/*/files/*"))


class TestStep:
    def test_preset_is_applied_in_place(self, preset_env: Any) -> None:
        step = preset_env.make()()
        step.run()
        assert sorted(_visible(preset_env)) == ["arcade/kof97.png", "sf2.png"]
        assert _kept(preset_env) == ["kof97.png", "sf2.png"]
        assert step.get_stats()["applied"] == 2
        cmd = next(c for c in preset_env.programs.called("magick") if "-unsharp" in c)
        assert cmd[-1].startswith("png:")

    def test_output_that_does_not_decode_changes_nothing(self, preset_env: Any) -> None:
        truncated = (FIXTURES / "truncated.webp").read_bytes()

        def broken(cmd: list[str]) -> Any:
            if cmd[-1].startswith("png:/"):
                Path(cmd[-1].split(":", 1)[1]).write_bytes(truncated)
                return None
            return preset_env.magick(cmd)

        before = _visible(preset_env)
        preset_env.programs.on("magick", broken)
        step = preset_env.make()()
        step.run()
        assert step.get_stats().get("error") == 2
        assert _visible(preset_env) == before and _kept(preset_env) == []
        assert step.trashed_bytes == 0


class TestNotTwice:
    """EVS-WO-005 T2: o mesmo preset não é aplicado duas vezes na mesma imagem."""

    def test_second_run_does_nothing(self, preset_env: Any) -> None:
        preset_env.make()().run()
        calls = len(preset_env.programs.called("magick"))
        step = preset_env.make()()
        step.run()
        assert step.get_stats()["already_done"] == 2
        assert len(preset_env.programs.called("magick")) == calls

    def test_other_preset_runs(self, preset_env: Any) -> None:
        preset_env.make()().run()
        step = preset_env.make(preset="nitidez_forte")()
        step.run()
        assert step.get_stats()["applied"] == 2


class TestModes:
    @pytest.mark.parametrize("mode", [ExecutionMode.DRY_RUN, ExecutionMode.AUDIT])
    def test_safe_modes(self, preset_env: Any, mode: ExecutionMode) -> None:
        before = _visible(preset_env)
        report = AuditReport()
        preset_env.make()(mode=mode, audit=report).run()
        assert preset_env.programs.called("magick") == []
        assert _visible(preset_env) == before and _kept(preset_env) == []
        if mode == ExecutionMode.AUDIT:
            assert len(report.entries()) == 2

    def test_normal_mode_writes(self, preset_env: Any) -> None:
        preset_env.make()(mode=ExecutionMode.NORMAL).run()
        assert _kept(preset_env)


class TestCrashBetweenWritingAndRecording:
    def test_the_preset_is_not_applied_twice(self, preset_env: Any) -> None:
        """D33: o registro vem antes da troca; uma queda logo depois não repete a nitidez."""
        cls = preset_env.make()
        with (
            patch.object(cls, "mark_done", side_effect=KeyboardInterrupt),
            suppress(KeyboardInterrupt),
        ):
            cls().process_file(preset_env.src / "sf2.png")
        assert cls().process_file(preset_env.src / "sf2.png") == "already_done"
