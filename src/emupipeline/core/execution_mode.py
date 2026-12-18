"""
Modos de execução e relatório de auditoria.

Três modos distintos — não confundir dry-run com audit:

  NORMAL   → execução real, escreve em disco
  DRY_RUN  → simula, imprime o que faria, zero I/O
  AUDIT    → executa toda lógica de decisão, registra operações
             em AuditReport exportável, zero escrita em disco

O modo é injetado nos steps via construtor. Na v4 era monkey-patch
de variável de classe — thread-unsafe e não reversível.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Any

from emupipeline.core.progress import printable


class ExecutionMode(Enum):
    NORMAL = auto()
    DRY_RUN = auto()
    AUDIT = auto()


@dataclass
class AuditEntry:
    step: str
    action: str
    source: str
    dest: str | None = None
    reason: str = ""
    would_delete: bool = False
    extra: dict[str, Any] = field(default_factory=dict)
    # Organize: tipo de match ("exact_rom", "exact_title", "fuzzy") e nota (0–1).
    match_type: str | None = None
    score: float | None = None


def _printable_tree(value: Any) -> Any:
    """`value` com todo texto (chaves também) passado por `printable` (nome latin-1)."""
    if isinstance(value, str):
        return printable(value)
    if isinstance(value, dict):
        return {_printable_tree(k): _printable_tree(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_printable_tree(v) for v in value]
    return value


class AuditReport:
    """
    Coleta operações planejadas em modo AUDIT.
    Thread-safe — steps paralelos podem registrar simultaneamente.
    """

    def __init__(self) -> None:
        self._entries: list[AuditEntry] = []
        self._lock = threading.Lock()
        # Dados da execução no topo do audit_report.json (ex.: {"dat": {...}}).
        self.meta: dict[str, Any] = {}

    def record(  # noqa: PLR0913 — opções nomeadas; um objeto de opções não deixaria mais claro
        self,
        step: str,
        action: str,
        source: str,
        dest: str | None = None,
        reason: str = "",
        would_delete: bool = False,
        match_type: str | None = None,
        score: float | None = None,
        **extra: Any,
    ) -> None:
        entry = AuditEntry(
            step=step,
            action=action,
            source=source,
            dest=dest,
            reason=reason,
            would_delete=would_delete,
            extra=extra,
            match_type=match_type,
            score=score,
        )
        with self._lock:
            self._entries.append(entry)

    def entries(self) -> list[AuditEntry]:
        with self._lock:
            return list(self._entries)

    @property
    def total(self) -> int:
        with self._lock:
            return len(self._entries)

    @property
    def destructive_count(self) -> int:
        return sum(1 for e in self.entries() if e.would_delete)

    # ------------------------------------------------------------------
    # Exportação
    # ------------------------------------------------------------------

    def export_json(self, path: Path) -> None:
        data = {
            "mode": "AUDIT",
            **self.meta,
            "total_operations": self.total,
            "destructive_operations": self.destructive_count,
            "operations": [
                {
                    "step": e.step,
                    "action": e.action,
                    "source": e.source,
                    "dest": e.dest,
                    "reason": e.reason,
                    "would_delete": e.would_delete,
                    "match_type": e.match_type,
                    "score": e.score,
                    **e.extra,
                }
                for e in self.entries()
            ],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        # Nome que não é UTF-8 aparece como `\xe9` (o arquivo continua UTF-8 válido).
        text = json.dumps(_printable_tree(data), indent=2, ensure_ascii=False)
        path.write_text(text, encoding="utf-8")

    def export_html(self, path: Path) -> None:
        from html import escape as esc

        def cell(text: object) -> str:
            return esc(printable(str(text)), quote=True)  # nome latin-1 aparece como \xe9

        rows = "\n".join(
            f'<tr class="{"destructive" if e.would_delete else ""}">'
            f"<td>{cell(e.step)}</td><td>{cell(e.action)}</td>"
            f'<td title="{cell(e.source)}">{cell(Path(e.source).name)}</td>'
            f"<td>{cell(Path(e.dest).name) if e.dest else '—'}</td>"
            f"<td>{'🗑 ' if e.would_delete else ''}{cell(e.reason)}</td></tr>"
            for e in self.entries()
        )
        matches = [e for e in self.entries() if e.match_type]
        exact = [e for e in matches if e.match_type != "fuzzy"]
        fuzzy = sorted((e for e in matches if e.match_type == "fuzzy"), key=lambda e: e.score or 0)

        def match_rows(items: list[AuditEntry]) -> str:
            return "\n".join(
                f"<tr><td>{cell(Path(e.source).name)}</td>"
                f"<td>{cell(Path(e.dest).name) if e.dest else '—'}</td>"
                f"<td>{cell(e.match_type)}</td><td>{'' if e.score is None else f'{e.score:.2f}'}</td>"
                f"<td>{cell(e.action)}</td></tr>"
                for e in items
            )

        match_section = ""
        if matches:
            head = (
                "<tr><th>Imagem</th><th>Destino</th><th>Match</th><th>Nota</th><th>Ação</th></tr>"
            )
            match_section = f"""
<h2>Matches por nome ({len(exact)} exatos, {len(fuzzy)} aproximados)</h2>
<h3>Aproximados (fuzzy) — confira estes, do menor para o maior</h3>
<table>{head}{match_rows(fuzzy)}</table>
<h3>Exatos</h3>
<table>{head}{match_rows(exact)}</table>"""
        html = f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="UTF-8">
<title>EmuPipeline — Audit Report</title>
<style>
  body{{font-family:monospace;padding:20px;background:#1a1a1a;color:#e0e0e0}}
  h1{{color:#7cb8ff}} h2,h3{{color:#9fd0ff}}
  .summary{{background:#2a2a2a;padding:12px;border-radius:4px;margin-bottom:16px}}
  table{{border-collapse:collapse;width:100%;font-size:.85em;margin-bottom:18px}}
  th{{background:#333;padding:8px;text-align:left;position:sticky;top:0}}
  td{{padding:6px 8px;border-bottom:1px solid #333}}
  tr:hover{{background:#2a2a2a}} tr.destructive td{{color:#ff6b6b}}
  .badge{{display:inline-block;padding:2px 8px;border-radius:12px;background:#ff4444;color:white;font-size:.75em}}
</style></head><body>
<h1>🔍 EmuPipeline — Audit Report</h1>
<div class="summary">
  <strong>Total:</strong> {self.total} operações &nbsp;|&nbsp;
  <strong>Destrutivas:</strong> <span class="badge">{self.destructive_count}</span>
</div>
<table>
  <tr><th>Step</th><th>Ação</th><th>Fonte</th><th>Destino</th><th>Motivo</th></tr>
  {rows}
</table>{match_section}</body></html>"""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")

    def summary_text(self) -> str:
        """Resumo da auditoria para o terminal (quem imprime é o cli.py)."""
        lines = [f"\n{'=' * 60}", f"AUDIT REPORT — {self.total} operações planejadas"]
        if self.destructive_count:
            lines.append(f"⚠️  {self.destructive_count} operações DESTRUTIVAS (deleção)")
        lines.append(f"{'=' * 60}")
        by_step: dict[str, dict[str, int]] = {}
        for e in self.entries():
            by_step.setdefault(e.step, {})
            by_step[e.step][e.action] = by_step[e.step].get(e.action, 0) + 1
        for step_name, actions in by_step.items():
            actions_str = " | ".join(f"{a}: {n}" for a, n in actions.items())
            lines.append(f"  {step_name:<28} {actions_str}")
        return "\n".join(lines)
