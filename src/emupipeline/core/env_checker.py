"""
Verificação de dependências externas com fail-fast.

Problema resolvido: na v4 o pipeline podia rodar 40 minutos
e só então descobrir que igir não estava no PATH.

Agora: verificação completa antes de qualquer processamento,
com relatório legível e instrução de instalação por ferramenta.

A lista de ferramentas vem do manifesto (`emupipeline.tools.manifest`), e a
busca usa o mesmo localizador dos steps (`emupipeline.tools.locate`): config,
instalação gerenciada, instalações manuais em /opt e PATH.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from emupipeline.tools.locate import tool_status, version_ge
from emupipeline.tools.manifest import TOOLS

if TYPE_CHECKING:
    from emupipeline.tools.manifest import ToolSpec


@dataclass
class DepStatus:
    """Situação de uma ferramenta para o relatório."""

    name: str
    required: bool
    found: bool
    version: str | None = None
    min_version: str | None = None
    version_ok: bool = True
    hint: str = ""
    tool_id: str = ""
    path: str | None = None
    origin: str | None = None  # config | managed | legacy | path
    installable: bool = False
    used_by: tuple[str, ...] = ()
    # Steps que não rodam sem ela (ToolSpec.needed_by, a mesma fonte do painel).
    needed_by: tuple[str, ...] = ()
    needed_for: str = ""  # os mesmos, legíveis: "step 7", "steps 6, 13"


def _pipeline_step_ids() -> set[str]:
    try:
        from emupipeline.core.registry import get_pipeline_steps

        return {cls.meta.id for cls in get_pipeline_steps()}
    except Exception:  # noqa: BLE001 — sem registry, nada é obrigatório
        return set()


def _step_numbers(step_ids: tuple[str, ...]) -> str:
    """("convert_webp", "image_presets") → "steps 6, 13"; id sem step registrado fica o id."""
    try:
        from emupipeline.core.registry import get_all_steps

        steps = get_all_steps()
    except Exception:  # noqa: BLE001 — sem registry, mostra os ids
        steps = {}
    numbers = sorted(steps[i].meta.menu_number for i in step_ids if i in steps)
    names = [str(n) for n in numbers] + sorted(i for i in step_ids if i not in steps)
    if not names:
        return ""
    return ("step " if len(names) == 1 else "steps ") + ", ".join(names)


def _hint(tool: ToolSpec) -> str:
    lines = []
    if tool.installable:
        lines.append(f"emupipeline tools install {tool.id}")
    lines += list(tool.packages.values())
    return "\n".join(lines)


class EnvironmentChecker:
    """Verifica as ferramentas externas usadas pelos steps."""

    def __init__(self, cfg: object) -> None:
        self._cfg = cfg
        self._results: list[DepStatus] = []

    def _igir_enabled(self) -> bool:
        # Aceita o ConfigLoader (cfg.get) ou o schema (cfg.schema.roms).
        getter = getattr(self._cfg, "get", None)
        if callable(getter):
            return bool(getter("roms", "enable_igir", True))
        roms = getattr(self._cfg, "roms", None)
        return bool(getattr(roms, "enable_igir", True))

    def check_all(self, steps_to_run: list[str] | None = None) -> list[DepStatus]:
        """
        Verifica as ferramentas relevantes.

        steps_to_run=None → verifica todas; obrigatórias são as que algum step do
        pipeline automático não dispensa. Com uma lista de IDs de step, verifica
        só as ferramentas desses steps.
        """
        selected = set(steps_to_run) if steps_to_run is not None else None
        needed_steps = selected if selected is not None else _pipeline_step_ids()
        self._results = []
        for tool in TOOLS:
            if selected is not None and not selected.intersection(tool.used_by):
                continue
            needed_by = tool.needed_by
            if tool.id == "igir" and not self._igir_enabled():
                needed_by = ()  # roms.enable_igir = false: o step 2 roda sem ele
            required = bool(needed_steps.intersection(needed_by))
            status = tool_status(tool.id)
            self._results.append(
                DepStatus(
                    name=tool.id,
                    required=required,
                    found=status.found,
                    version=status.version,
                    min_version=tool.min_version,
                    version_ok=status.version_ok,
                    hint=_hint(tool),
                    tool_id=tool.id,
                    path=str(status.path) if status.path else None,
                    origin=status.origin,
                    installable=tool.installable,
                    used_by=tool.used_by,
                    needed_by=needed_by,
                    needed_for=_step_numbers(needed_by),
                )
            )
        return self._results

    @staticmethod
    def _version_ge(v: str, minimum: str) -> bool:
        return version_ge(v, minimum)

    def report(self) -> str:
        """Relatório em texto para o terminal."""
        lines = ["\n🔍 VERIFICAÇÃO DE AMBIENTE\n"]
        for s in self._results:
            if not s.found:
                icon = "❌" if s.required else "⚠️ "
                if s.needed_for:
                    plural = s.needed_for.startswith("steps")
                    why = f"os {s.needed_for} não rodam" if plural else f"o {s.needed_for} não roda"
                    why += " sem ele"
                    if not s.required:
                        why += "; fora do pipeline automático"
                else:
                    why = "opcional"
                lines.append(f"  {icon} {s.name:<18} NÃO ENCONTRADO ({why})")
                if s.hint:
                    for line in s.hint.splitlines():
                        lines.append(f"       {line}")
            elif not s.version_ok:
                lines.append(f"  ⚠️  {s.name:<18} v{s.version} < mínimo v{s.min_version}")
                if s.hint:
                    lines.append(f"       Atualize: {s.hint.splitlines()[0]}")
            else:
                ver = f"v{s.version}" if s.version else "(ok)"
                lines.append(f"  ✅ {s.name:<18} {ver}")
        return "\n".join(lines)

    def has_critical_failures(self) -> bool:
        """True se falta (ou está velha) alguma ferramenta obrigatória."""
        return any(s.required and (not s.found or not s.version_ok) for s in self._results)

    def fail_fast(self, steps_to_run: list[str] | None = None) -> str:
        """
        Verifica; com falhas críticas, aborta com o relatório na mensagem.

        Devolve o relatório quando está tudo certo (quem imprime é o cli.py).
        """
        self.check_all(steps_to_run)
        report = self.report()
        if self.has_critical_failures():
            raise SystemExit(f"{report}\n\n❌ Corrija as dependências acima antes de continuar.\n")
        return report
