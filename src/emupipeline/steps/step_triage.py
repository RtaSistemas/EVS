"""
Step 15 — Triagem de imagens (EVS-WO-003 T8). Só lê: nunca muda, move ou apaga.

Mede cada imagem com o ImageMagick (tamanho, cores, brilho, nitidez, hash
perceptual), classifica (small, blank, blurry, pixel_art) e acha duplicatas.
As medidas ficam no state.db por conteúdo (SHA-256) e versão do ImageMagick:
na segunda vez, só o que mudou é medido de novo.

Relatório: `triagem-<data>.csv` e `.html` em paths.output_reports. O HTML é
autocontido: miniaturas pequenas (lado maior 160 px) embutidas como `data:`, no
máximo MAX_THUMBS; abre igual pelo painel (que bloqueia `file://`) e como arquivo.
"""

from __future__ import annotations

import base64
import csv
import html
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from emupipeline.core import imaging, presets, triage
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta

EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
# Miniaturas embutidas no HTML: só reduz, lado maior THUMB_SIDE; acima de MAX_THUMBS
# imagens, as demais aparecem só pelo nome (o HTML não cresce sem limite).
THUMB_SIDE = 160
MAX_THUMBS = 300
REPORT_CLASSES = (("blank", "Vazias"), ("blurry", "Borradas"), ("small", "Pequenas"))
CLASS_LABELS = {
    "small": "pequenas",
    "blank": "vazias",
    "blurry": "borradas",
    "pixel_art": "pixel art",
    "duplicate": "em grupos de duplicadas",
}


@register
class ImageTriage(BaseProcessor):
    meta = StepMeta(
        id="image_triage",
        menu_number=15,
        label="Triagem de imagens (só relata)",
        group="Imagens",
        description="Acha imagens pequenas, vazias, borradas, pixel art e duplicadas.",
        pipeline_order=999,
        needs=("paths.images",),
    )
    default_stat_labels = {"measured": "medidas", "cached": "do cache", **CLASS_LABELS}

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("ImageTriage", mode=mode, audit=audit)
        cfg = self.config.get("imaging").triage
        self._thresholds = triage.Thresholds.from_config(cfg)
        self._folder = self.config.get("paths", "images")
        self._base = Path(self.config.base_dir)
        self._results: dict[Path, tuple[imaging.ImageStats, int, list[str]]] = {}
        self._lock = threading.Lock()

    def run(self, **kwargs: Any) -> None:
        if not self.require_tools():  # D13: sem a ferramenta, para aqui (todo modo)
            return
        folder = self._resolve_dir(self._folder, "Pasta de imagens (paths.images)")
        if folder is None:
            return
        files = self.scan(folder, extensions=EXTS)
        if not files:
            self.logger.info("Nenhuma imagem para a triagem.")
            return
        self.run_parallel(files)
        if self._mode == ExecutionMode.NORMAL and self._results:
            self._report(folder)

    def process_file(self, file_path: Path) -> str:
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(action="triage", source=str(file_path), reason="só leitura")
        if self._mode == ExecutionMode.DRY_RUN:
            return "dry_run"
        try:
            stats, dhash, cached = triage.facts(file_path, self._base, parallel=True)
            status = "cached" if cached else "measured"
        except (imaging.ImagingError, OSError) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            return "error"
        classes = triage.classify(stats, self._thresholds)
        with self._lock:
            self._results[file_path] = (stats, dhash, classes)
        for cls in classes:
            self.update_stat(cls)
        self.note(detail=", ".join(classes) or "ok")
        return status

    def _report(self, folder: Path) -> None:
        hashes = {str(p): r[1] for p, r in self._results.items()}
        groups = triage.duplicate_groups(hashes, self._thresholds.dhash_distance)
        group_of = {path: n for n, g in enumerate(groups, 1) for path in g}
        self.update_stat("duplicate", len(group_of))
        out = Path(str(self.config.get("paths", "output_reports")))
        out.mkdir(parents=True, exist_ok=True)
        stem = out / f"triagem-{datetime.now():%Y%m%d-%H%M%S}"
        rows: list[dict[str, Any]] = []
        for path in sorted(self._results):
            s, dhash, classes = self._results[path]
            rows.append(
                {
                    "arquivo": str(path),
                    "classes": " ".join(classes),
                    "grupo_duplicado": str(group_of.get(str(path), "")),
                    "largura": s.width,
                    "altura": s.height,
                    "cores": s.colors,
                    "desvio": f"{s.stddev:.4f}",
                    "nitidez": f"{s.sharpness:.5f}",
                    "dhash": f"{dhash:016x}",
                }
            )
        with stem.with_suffix(".csv").open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        shown = [p for g in groups for p in g]
        shown += [
            str(r["arquivo"])
            for c, _ in REPORT_CLASSES
            for r in rows
            if c in str(r["classes"]).split()
        ]
        thumbs = self._thumbnails(list(dict.fromkeys(shown))[:MAX_THUMBS])
        page = self._html(folder, rows, groups, thumbs)
        stem.with_suffix(".html").write_text(page, encoding="utf-8")
        self.logger.info(f"Triagem: {stem.with_suffix('.csv')} e .html")

    def _thumbnails(self, paths: list[str]) -> dict[str, str]:
        """Miniatura WebP de cada imagem como URI `data:` (quem falhar fica de fora)."""
        chain = presets.parse([{"resize": {"width": THUMB_SIDE, "height": THUMB_SIDE}}, "strip"])
        out: dict[str, str] = {}
        with tempfile.TemporaryDirectory(prefix="emupipeline-triage-") as tmp:
            dest = Path(tmp) / "thumb.webp"
            for path in paths:
                try:
                    imaging.apply(Path(path).absolute(), dest, chain, fmt="webp")
                    data = base64.b64encode(dest.read_bytes()).decode("ascii")
                except (imaging.ImagingError, OSError) as exc:
                    self.logger.warning(f"Miniatura de {Path(path).name}: {exc}")
                    continue
                out[path] = f"data:image/webp;base64,{data}"
        return out

    @staticmethod
    def _html(
        folder: Path,
        rows: list[dict[str, Any]],
        groups: list[list[str]],
        thumbs: dict[str, str],
    ) -> str:
        e = html.escape

        def img(path: str) -> str:
            uri = thumbs.get(path)
            if uri is None:
                return "<span class='none'>sem miniatura</span>"
            return f'<img src="{uri}" alt="">'

        parts = [
            "<!doctype html><meta charset='utf-8'><title>Triagem de imagens</title>",
            "<style>body{font-family:sans-serif}img{max-width:160px;max-height:160px}"
            "td{vertical-align:top;padding:4px}.none{color:#777;font-size:.85em}</style>",
            f"<h1>Triagem: {e(str(folder))}</h1>",
            "<p>Nada foi alterado. Decida você o que fazer com cada imagem.</p>",
            "<h2>Duplicadas</h2>",
        ]
        for n, group in enumerate(groups, 1):
            cells = "".join(f"<td>{img(p)}<br>{e(Path(p).name)}</td>" for p in group)
            parts.append(f"<p>Grupo {n}</p><table><tr>{cells}</tr></table>")
        for cls, title in REPORT_CLASSES:
            hits = [r for r in rows if cls in r["classes"].split()]
            parts.append(f"<h2>{title} ({len(hits)})</h2><table>")
            parts += [
                f"<tr><td>{img(r['arquivo'])}</td><td>{e(r['arquivo'])}<br>"
                f"{r['largura']}x{r['altura']}</td></tr>"
                for r in hits
            ]
            parts.append("</table>")
        return "\n".join(parts)
