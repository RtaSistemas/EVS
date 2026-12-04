"""Step image_presets (EVS-WO-003 T9): saída separada por padrão; substituir vai pela lixeira."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.fixture
def preset_env(tmp_project: Path, config_factory: Any, fake_magick: Any, programs: Any) -> Any:
    src = tmp_project / "output" / "images"
    (src / "arcade").mkdir(parents=True, exist_ok=True)
    png = (FIXTURES / "valid.png").read_bytes()
    (src / "sf2.png").write_bytes(png)
    (src / "arcade" / "kof97.png").write_bytes(png)
    out = tmp_project / "output" / "images_presets"

    def make(**apply: Any) -> Any:
        config_factory(
            {
                "imaging": {
                    "apply": {
                        "preset": "nitidez_suave",
                        "folder": str(src),
                        "output_dir": str(out),
                        **apply,
                    }
                }
            }
        )
        from emupipeline.steps.step_presets import ImagePresets

        return ImagePresets

    class Env:
        pass

    e = Env()
    e.make, e.src, e.out, e.programs, e.magick = make, src, out, programs, fake_magick  # type: ignore[attr-defined]  # — atributos do objeto de teste
    return e


class TestStep:
    def test_output_goes_to_a_separate_folder_by_default(self, preset_env: Any) -> None:
        before = {p.name: p.read_bytes() for p in preset_env.src.rglob("*.png")}
        preset_env.make()().run()
        assert sorted(
            p.relative_to(preset_env.out).as_posix()
            for p in preset_env.out.rglob("*")
            if p.is_file()
        ) == ["arcade/kof97.png", "sf2.png"]
        assert {p.name: p.read_bytes() for p in preset_env.src.rglob("*.png")} == before
        cmd = next(c for c in preset_env.programs.called("magick") if "-unsharp" in c)
        assert cmd[-1].startswith("png:")

    def test_replace_source_sends_the_original_to_the_trash(self, preset_env: Any) -> None:
        step = preset_env.make(replace_source=True)()
        step.run()
        assert step.get_stats()["applied"] == 2
        assert step.trashed_bytes > 0
        assert not preset_env.out.exists()

    def test_output_that_does_not_decode_keeps_everything(self, preset_env: Any) -> None:
        truncated = (FIXTURES / "truncated.webp").read_bytes()

        def broken(cmd: list[str]) -> Any:
            if cmd[-1].startswith("png:/"):
                Path(cmd[-1].split(":", 1)[1]).write_bytes(truncated)
                return None
            return preset_env.magick(cmd)

        preset_env.programs.on("magick", broken)
        before = {p.name: p.read_bytes() for p in preset_env.src.rglob("*.png")}
        step = preset_env.make(replace_source=True)()
        step.run()
        assert step.get_stats().get("error") == 2
        assert {p.name: p.read_bytes() for p in preset_env.src.rglob("*.png")} == before
        assert step.trashed_bytes == 0

    @pytest.mark.parametrize("mode", [ExecutionMode.DRY_RUN, ExecutionMode.AUDIT])
    def test_safe_modes(self, preset_env: Any, mode: ExecutionMode) -> None:
        report = AuditReport()
        preset_env.make(replace_source=True)(mode=mode, audit=report).run()
        assert preset_env.programs.called("magick") == []
        assert not preset_env.out.exists()
        if mode == ExecutionMode.AUDIT:
            assert len(report.entries()) == 2


@pytest.mark.parametrize("where", ["same", "parent"])
def test_output_containing_the_input_is_an_error(preset_env: Any, where: str) -> None:
    """A saída não pode ser a entrada nem ficar acima dela: tudo seria ignorado."""
    src = preset_env.src
    step = preset_env.make(output_dir=str(src if where == "same" else src.parent))()
    step.run()
    assert step.get_stats().get("error") == 1
    assert preset_env.programs.called("magick") == []
