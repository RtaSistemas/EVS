"""Hidden remains of a stopped process: each step that writes in place removes them."""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING, Any

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.transaction import PARTIAL_PREFIX

if TYPE_CHECKING:
    from pathlib import Path


def _step(name: str) -> Any:
    from emupipeline.steps.step_convert import WebPConverter
    from emupipeline.steps.step_normalize import ImageNormalize
    from emupipeline.steps.step_presets import ImagePresets
    from emupipeline.steps.step_upscale import Upscaler

    return {
        "convert": WebPConverter, "upscale": Upscaler,
        "presets": ImagePresets, "normalize": ImageNormalize,
    }[name]  # fmt: skip


@pytest.mark.parametrize("name", ["convert", "upscale", "presets", "normalize"])
@pytest.mark.parametrize("mode", list(ExecutionMode))
def test_old_partials_leave_in_a_real_run(  # noqa: PLR0913 — fixtures and parameters
    name: str, mode: ExecutionMode, tmp_project: Path, config_factory: Any, fake_magick: Any,
    programs: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    from emupipeline.core.processor import BaseProcessor
    from emupipeline.steps.step_upscale import Upscaler

    monkeypatch.setattr(BaseProcessor, "require_tools", lambda self: True)
    monkeypatch.setattr(Upscaler, "_check_tool", lambda self: True)
    monkeypatch.setattr(Upscaler, "_check_model", lambda self: True)
    monkeypatch.setattr(BaseProcessor, "run_parallel", lambda self, *a, **k: None)
    config_factory({"imaging": {"apply": {"preset": "sharpen_light"}}})
    folder = tmp_project / "output" / "images" / "snes" / "covers"
    folder.mkdir(parents=True)
    (folder / "a.png").write_bytes(b"x")
    old, new = folder / f"{PARTIAL_PREFIX}a-1.png", folder / f"{PARTIAL_PREFIX}a-2.png"
    for path in (old, new):
        path.write_bytes(b"x")
    os.utime(old, (time.time() - 7200,) * 2)
    _step(name)(mode=mode, audit=AuditReport()).run()
    assert old.exists() is (mode != ExecutionMode.NORMAL)
    assert new.exists()  # recent: it can be of a different run in progress
