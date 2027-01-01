"""
Registry de steps com descoberta automática.

Dois mecanismos:
  1. Automático: varre emupipeline.steps via pkgutil
  2. Plugins externos: entry_points "emupipeline.steps"
     (pip install emupipeline-myplugin, declarado no pyproject.toml do plugin)

O simples import de cada módulo dispara o decorator @register.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import logging
import pkgutil
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from emupipeline.core.step_interface import StepProtocol

_REGISTRY: dict[str, type[StepProtocol]] = {}
# True depois que autodiscover() importou todos os módulos. Não basta o registro
# ter itens: importar um step direto (ex.: em testes) registra só aquele step.
_discovered = False
_log = logging.getLogger("Registry")


def register(cls: type) -> type:
    """
    Decorator que registra uma classe de step.

    Uso:
        @register
        class DatSplitter(BaseProcessor):
            meta = StepMeta(id="dat_split", ...)
    """
    meta = getattr(cls, "meta", None)
    if meta is None:
        raise TypeError(f"{cls.__name__} has no `meta` attribute (StepMeta).")

    step_id: str = meta.id
    if step_id in _REGISTRY:
        existing = _REGISTRY[step_id]
        if existing is not cls:
            raise ValueError(
                f"Duplicate step ID: '{step_id}'.\n  Registered: "
                f"{existing.__module__}.{existing.__name__}\n  Conflict with: "
                f"{cls.__module__}.{cls.__name__}"
            )
    _REGISTRY[step_id] = cls
    return cls


def autodiscover() -> None:
    """
    Importa todos os módulos em emupipeline.steps e plugins externos.
    Idempotente — pode ser chamado múltiplas vezes com segurança.
    """
    global _discovered
    if _discovered and _REGISTRY:
        return  # já descoberto

    # 1. Steps internos
    import emupipeline.steps as steps_pkg

    for info in pkgutil.iter_modules(steps_pkg.__path__):
        try:
            importlib.import_module(f"emupipeline.steps.{info.name}")
        except Exception as exc:  # noqa: BLE001 — plugin quebrado nunca derruba o programa
            _log.warning(f"Cannot load the step '{info.name}': {exc}")

    _discovered = True

    # 2. Plugins externos via entry_points
    try:
        eps = importlib.metadata.entry_points(group="emupipeline.steps")
        for ep in eps:
            try:
                ep.load()
            except Exception as exc:  # noqa: BLE001 — plugin quebrado nunca derruba o programa
                _log.warning(f"Cannot load the plugin '{ep.name}': {exc}")
    except Exception as exc:  # noqa: BLE001 — falha de plugin nunca derruba o programa
        _log.debug(f"entry_points is not available: {exc}")


def get_step(step_id: str) -> type[StepProtocol]:
    if not _discovered or not _REGISTRY:
        autodiscover()
    if step_id not in _REGISTRY:
        raise KeyError(f"Cannot find the step '{step_id}'.\nAvailable: {sorted(_REGISTRY.keys())}")
    return _REGISTRY[step_id]


# Até a 5.0 um step se escolhia por número. Só serve para dizer o nome a quem digitar um (D39).
_OLD_NUMBERS = {
    "1": "dat_split",
    "2": "rom_manager",
    "3": "validate_roms",
    "4": "compare_folders",
    "5": "organize_images",
    "6": "convert_webp",
    "7": "upscale_images",
    "8": "optimize_videos",
    "9": "generate_metadata",
    "11": "ports_launchers",
    "12": "compress_roms",
    "13": "image_presets",
    "15": "image_triage",
    "16": "image_normalize",
}


def find_step(name: str) -> type[StepProtocol]:
    """O step com este nome, como a pessoa digitou; ValueError diz o que fazer."""
    steps = get_all_steps()
    name = name.strip()
    if name in steps:
        return steps[name]
    if name in _OLD_NUMBERS:
        raise ValueError(f"the name of step {name} is now {_OLD_NUMBERS[name]}: use the name")
    raise ValueError(f"the step '{name}' does not exist (see emupipeline --list-steps)")


def steps_by_group() -> dict[str, list[type[StepProtocol]]]:
    """Os steps de cada grupo, tudo na ordem recomendada (menu, --list-steps e painel)."""
    groups: dict[str, list[type[StepProtocol]]] = {}
    for cls in sorted(get_all_steps().values(), key=lambda c: (c.meta.place, c.meta.id)):
        groups.setdefault(cls.meta.group, []).append(cls)
    return groups


def get_all_steps() -> dict[str, type[StepProtocol]]:
    if not _discovered or not _REGISTRY:
        autodiscover()
    return dict(_REGISTRY)


def get_pipeline_steps() -> list[type[StepProtocol]]:
    """Retorna steps na ordem do pipeline automático (pipeline_order < 999)."""
    steps = [cls for cls in get_all_steps().values() if cls.meta.pipeline_order < 999]
    return sorted(steps, key=lambda c: c.meta.pipeline_order)
