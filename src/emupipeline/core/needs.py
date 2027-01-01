"""
What is missing for a step to run (StepMeta.needs): the input folder or file.

The panel (the tag "missing: …") and the pipeline of the terminal use it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core.config_labels import LABELS
from emupipeline.core.config_schema import PathsConfig

if TYPE_CHECKING:
    from emupipeline.core.config import AppConfig


@dataclass(frozen=True)
class Missing:
    """An input that does not exist."""

    key: str  # "paths.videos"
    label: str  # "Videos"
    unused: bool  # the person never configured it (empty, or the default): this part is not used


def missing_inputs(needs: tuple[str, ...], cfg: AppConfig) -> list[Missing]:
    """Inputs without a value or that do not exist on the disk."""
    missing = []
    for key in needs:
        section, _, field = key.partition(".")
        raw = cfg.get(section, field)
        if raw and Path(str(raw)).expanduser().exists():
            continue
        unused = not raw or (section == "paths" and _is_default(field, Path(str(raw)), cfg))
        missing.append(Missing(key, LABELS.get(key, key), unused))
    return missing


def _is_default(field: str, value: Path, cfg: AppConfig) -> bool:
    default = PathsConfig.model_fields[field].default
    return default is not None and value == Path(cfg.base_dir).resolve() / default
