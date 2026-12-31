"""Step 10 — Relatório KPI de uso de disco e contagem de arquivos.
Herda BaseProcessor (arquitetura consistente).
"""

from __future__ import annotations

import csv
import io
import logging
import sqlite3
from pathlib import Path
from typing import Any

from emupipeline.core import state, trash
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.paths import walk_files
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta

ORIGINALS_LABEL = f"Originais ({trash.ORIGINALS_DIRNAME})"


_NAMES = 5  # pastas citadas no aviso


def _dir_stats(path: Path) -> tuple[int, int, list[str]]:
    """
    Retorna (arquivos, bytes, o que ficou fora da conta) — links não contam.

    Arquivo que some ou não abre durante a contagem fica de fora (o resto conta).
    """
    count = size = unread = 0
    folders: list[Path] = []
    try:
        for p in walk_files(path, on_skip=folders.append):
            try:
                if p.is_symlink():
                    continue
                size += p.stat().st_size
            except OSError:
                unread += 1
                continue
            count += 1
    except OSError as exc:
        logging.getLogger("KpiReporter").warning(f"Erro ao escanear {path}: {exc}")
    left = [str(f) for f in folders if f.name not in trash.RUN_PARENTS]
    out = [f"{unread} arquivo(s) que não consegui ler"] if unread else []
    if left:
        more = f" e mais {len(left) - _NAMES}" if len(left) > _NAMES else ""
        out.append(f"pastas ocultas, links ou sem permissão: {', '.join(left[:_NAMES])}{more}")
    return count, size, out


@register
class KpiReporter(WholeRunStep):
    meta = StepMeta(
        id="kpi_report",
        menu_number=10,
        label="Relatório KPI (uso de disco)",
        group="Vídeo & Metadados",
        description="Gera relatório de arquivos e uso de disco por diretório.",
        pipeline_order=100,
    )

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("KpiReporter", mode=mode, audit=audit)

    def run(self, **kwargs: Any) -> None:
        self._start_step_metrics()
        targets = {
            "ROMs (entrada)": self.config.get("paths", "input_roms"),
            "ROMs (saída)": self.config.get("paths", "output_roms"),
            "Imagens (caixa de entrada)": self.config.get("paths", "images_inbox"),
            "Imagens": self.config.get("paths", "images"),
            "Vídeos": self.config.get("paths", "videos"),
        }

        # Cada pasta é percorrida uma vez; a tabela, o CSV e a auditoria usam o resultado.
        scanned = self._scan_targets(targets)
        originals = self._originals()
        if originals is not None:
            scanned.append(originals)
        rows = [(label, count, size / 1024 / 1024) for label, _, count, size in scanned]

        if self._mode == ExecutionMode.AUDIT:
            if not self._require_audit():
                return
            for label, path, count, size in scanned:
                self.audit.record(
                    step=self.name,
                    action="analyze_dir",
                    source=path,
                    reason=f"{label}: {count} arqs, {size / 1024 / 1024:.1f}MB",
                )
            return

        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.info(f"[DRY] Analisaria {len(rows)} diretórios.")
            return

        # NORMAL: exibe tabela via logger
        self._log_table(rows)

        # Salva CSV usando módulo csv para quoting correto
        reports_dir = self.config.get("paths", "output_reports")
        Path(str(reports_dir)).mkdir(parents=True, exist_ok=True)
        csv_path = Path(str(reports_dir)) / "kpi.csv"
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["local", "arquivos", "tamanho_mb"])
        for label, count, mb in rows:
            writer.writerow([label, count, f"{mb:.2f}"])
        csv_path.write_text(buf.getvalue(), encoding="utf-8")
        self.logger.info(f"KPI salvo em: {csv_path}")

        self.update_stat("directories_analyzed", len(rows))
        self._finish_step_metrics()

    def _scan_targets(self, targets: dict[str, Any]) -> list[tuple[str, str, int, int]]:
        """(rótulo, pasta, arquivos, bytes) de cada pasta; diz o que ficou fora da conta."""
        scanned: list[tuple[str, str, int, int]] = []
        for label, path in targets.items():
            if not path:
                continue
            if not Path(str(path)).exists():
                self.logger.warning(f"{label}: a pasta não existe, ficou fora da tabela: {path}")
                continue
            count, size, left = _dir_stats(Path(str(path)))
            if left:
                self.logger.warning(f"{label}: não entraram na conta: {'; '.join(left)}")
            scanned.append((label, str(path), count, size))
        return scanned

    def _originals(self) -> tuple[str, str, int, int] | None:
        """
        Os originais guardados nas pastas `.emupipeline-original/` (o walk as pula).

        Mesma contagem do `emupipeline trash list` (core.trash). Sem o banco local,
        nada foi guardado: não cria o banco (auditar e simular não gravam nada).
        """
        base = Path(self.config.base_dir)
        if not state.state_path(base).exists():
            return None
        try:
            runs = trash.list_runs(base, read_only=True)
        except (state.StateError, OSError, sqlite3.Error) as exc:
            self.logger.warning(f"Não consegui ler os originais guardados: {exc}")
            return None
        if not runs:
            return None
        files = sum(r.files for r in runs)
        size = sum(r.bytes for r in runs)
        return ORIGINALS_LABEL, str(base), files, size

    def _log_table(self, rows: list[tuple[str, int, float]]) -> None:
        sep = "─" * 55
        lines = [
            "",
            sep,
            f"  {'Local':<28} {'Arquivos':>9}  {'Tamanho (MB)':>12}",
            sep,
        ]
        for label, count, mb in rows:
            lines.append(f"  {label:<28} {count:>9}  {mb:>12.1f}")
        lines.append(sep)
        self.logger.info("\n".join(lines))
