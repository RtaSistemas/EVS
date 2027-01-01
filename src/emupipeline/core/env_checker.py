"""
Check of the external dependencies before the work starts.

Problem that it solves: in v4 the pipeline could run for 40 minutes and only then find that igir was
not in the PATH. Now there is a full check before any work, with a readable report and the
installation instruction of each tool.

The list of tools comes from the manifest (`emupipeline.tools.manifest`). The search uses the same
locator as the steps (`emupipeline.tools.locate`): config, managed installation, manual
installations in /opt, and PATH.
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
    """Status of a tool for the report."""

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
    # Steps that do not run without it (ToolSpec.needed_by, the same source as the panel).
    needed_by: tuple[str, ...] = ()
    needed_for: str = ""  # the same, with the name on the screen


def _pipeline_step_ids() -> set[str]:
    try:
        from emupipeline.core.registry import get_pipeline_steps

        return {cls.meta.id for cls in get_pipeline_steps()}
    except Exception:  # noqa: BLE001 — without the register, nothing is mandatory
        return set()


def _step_labels(step_ids: tuple[str, ...]) -> str:
    """("upscale_images",) → "Enlarge pictures (upscale)"; an id without a registered step stays the
    id."""
    try:
        from emupipeline.core.registry import get_all_steps

        steps = get_all_steps()
    except Exception:  # noqa: BLE001 — without the register, show the ids
        steps = {}
    return ", ".join(steps[i].meta.label if i in steps else i for i in step_ids)


def _hint(tool: ToolSpec) -> str:
    lines = []
    if tool.installable:
        lines.append(f"emupipeline tools install {tool.id}")
    lines += list(tool.packages.values())
    return "\n".join(lines)


class EnvironmentChecker:
    """Checks the external tools that the steps use."""

    def __init__(self, cfg: object) -> None:
        self._cfg = cfg
        self._results: list[DepStatus] = []

    def _igir_enabled(self) -> bool:
        # Accepts the ConfigLoader (cfg.get) or the schema (cfg.schema.roms).
        getter = getattr(self._cfg, "get", None)
        if callable(getter):
            return bool(getter("roms", "enable_igir", True))
        roms = getattr(self._cfg, "roms", None)
        return bool(getattr(roms, "enable_igir", True))

    def check_all(self, steps_to_run: list[str] | None = None) -> list[DepStatus]:
        """
        Check the relevant tools.

        steps_to_run=None → checks all; the mandatory ones are those that a step of the automatic
        pipeline needs. With a list of step IDs, it checks only the tools of these steps.
        """
        selected = set(steps_to_run) if steps_to_run is not None else None
        needed_steps = selected if selected is not None else _pipeline_step_ids()
        self._results = []
        for tool in TOOLS:
            if selected is not None and not selected.intersection(tool.used_by):
                continue
            needed_by = tool.needed_by
            if tool.id == "igir" and not self._igir_enabled():
                needed_by = ()  # roms.enable_igir = false: the step rom_manager runs without it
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
                    needed_for=_step_labels(needed_by),
                )
            )
        return self._results

    @staticmethod
    def _version_ge(v: str, minimum: str) -> bool:
        return version_ge(v, minimum)

    def report(self) -> str:
        """Report as text for the terminal."""
        lines = ["\n🔍 CHECK OF THE ENVIRONMENT\n"]
        for s in self._results:
            if not s.found:
                icon = "❌" if s.required else "⚠️ "
                if s.needed_for:
                    why = f"necessary for: {s.needed_for}"
                    if not s.required:
                        why += "; not in the automatic pipeline"
                else:
                    why = "optional"
                lines.append(f"  {icon} {s.name:<18} NOT FOUND ({why})")
                if s.hint:
                    for line in s.hint.splitlines():
                        lines.append(f"       {line}")
            elif not s.version_ok:
                lines.append(f"  ⚠️  {s.name:<18} v{s.version} < minimum v{s.min_version}")
                if s.hint:
                    lines.append(f"       Update: {s.hint.splitlines()[0]}")
            else:
                ver = f"v{s.version}" if s.version else "(ok)"
                lines.append(f"  ✅ {s.name:<18} {ver}")
        return "\n".join(lines)

    def has_critical_failures(self) -> bool:
        """True if a mandatory tool is missing (or old)."""
        return any(s.required and (not s.found or not s.version_ok) for s in self._results)

    def fail_fast(self, steps_to_run: list[str] | None = None) -> str:
        """
        Check; if there are critical failures, stop with the report in the message.

        Return the report when all is correct (cli.py prints it).
        """
        self.check_all(steps_to_run)
        report = self.report()
        if self.has_critical_failures():
            raise SystemExit(
                f"{report}\n\n❌ Correct the dependencies above before you continue.\n"
            )
        return report
