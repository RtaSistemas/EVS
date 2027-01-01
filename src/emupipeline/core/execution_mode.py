"""
Execution modes and the audit report.

Three different modes — do not mix dry-run and audit:

  NORMAL   → real run, writes to the disk
  DRY_RUN  → simulates, prints what it would do, zero I/O
  AUDIT    → does all the logic of the decision, records the operations in an AuditReport that you
             can export, writes nothing to the disk

The steps get the mode in the constructor. In v4 it was a monkey-patch of a class variable: not
thread-safe and not reversible.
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
    # Organize: type of match ("exact_rom", "exact_title", "fuzzy") and score (0–1).
    match_type: str | None = None
    score: float | None = None


def _printable_tree(value: Any) -> Any:
    """`value` with all its texts (keys also) through `printable` (latin-1 name)."""
    if isinstance(value, str):
        return printable(value)
    if isinstance(value, dict):
        return {_printable_tree(k): _printable_tree(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_printable_tree(v) for v in value]
    return value


class AuditReport:
    """
    Collect the planned operations in the AUDIT mode.
    Thread-safe: parallel steps can record at the same time.
    """

    def __init__(self) -> None:
        self._entries: list[AuditEntry] = []
        self._lock = threading.Lock()
        # Data of the run at the top of audit_report.json (example: {"dat": {...}}).
        self.meta: dict[str, Any] = {}

    def record(  # noqa: PLR0913 — named options; an object of options would not be clearer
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
    # Export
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
        # A name that is not UTF-8 is shown as `\xe9` (the file stays correct UTF-8).
        text = json.dumps(_printable_tree(data), indent=2, ensure_ascii=False)
        path.write_text(text, encoding="utf-8")

    def export_html(self, path: Path) -> None:
        from html import escape as esc

        def cell(text: object) -> str:
            return esc(printable(str(text)), quote=True)  # a latin-1 name is shown as \xe9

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
            head = "<tr><th>Picture</th><th>Destination</th><th>Match</th><th>Score</th><th>Action</th></tr>"
            match_section = f"""
<h2>Matches by name ({len(exact)} exact, {len(fuzzy)} close)</h2>
<h3>Close matches (fuzzy) — examine these, from the lowest to the highest score</h3>
<table>{head}{match_rows(fuzzy)}</table>
<h3>Exact</h3>
<table>{head}{match_rows(exact)}</table>"""
        html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8">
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
  <strong>Total:</strong> {self.total} operations &nbsp;|&nbsp;
  <strong>Destructive:</strong> <span class="badge">{self.destructive_count}</span>
</div>
<table>
  <tr><th>Step</th><th>Action</th><th>Source</th><th>Destination</th><th>Reason</th></tr>
  {rows}
</table>{match_section}</body></html>"""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")

    def summary_text(self) -> str:
        """Summary of the audit for the terminal (cli.py prints it)."""
        lines = [f"\n{'=' * 60}", f"AUDIT REPORT — {self.total} planned operations"]
        if self.destructive_count:
            lines.append(f"⚠️  {self.destructive_count} DESTRUCTIVE operations (deletion)")
        lines.append(f"{'=' * 60}")
        by_step: dict[str, dict[str, int]] = {}
        for e in self.entries():
            by_step.setdefault(e.step, {})
            by_step[e.step][e.action] = by_step[e.step].get(e.action, 0) + 1
        for step_name, actions in by_step.items():
            actions_str = " | ".join(f"{a}: {n}" for a, n in actions.items())
            lines.append(f"  {step_name:<28} {actions_str}")
        return "\n".join(lines)
