"""
O que falta para um step rodar (StepMeta.needs): a pasta ou o arquivo de entrada.

Usado pelo painel (a etiqueta "falta: …") e pelo pipeline do terminal.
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
    """Uma entrada que não existe."""

    key: str  # "paths.videos"
    label: str  # "Vídeos"
    unused: bool  # a pessoa nunca a configurou (vazia, ou no padrão): não usa esta parte


def missing_inputs(needs: tuple[str, ...], cfg: AppConfig) -> list[Missing]:
    """Entradas sem valor ou que não existem no disco."""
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
