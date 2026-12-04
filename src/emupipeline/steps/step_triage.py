"""
Step 15 — Triagem de imagens (EVS-WO-003 T8). Só lê: nunca muda, move ou apaga.

Mede cada imagem com o ImageMagick (tamanho, cores, brilho, nitidez, hash
perceptual), classifica (small, blank, blurry, pixel_art) e acha duplicatas.
As medidas ficam no state.db por conteúdo (SHA-256) e versão do ImageMagick:
na segunda vez, só o que mudou é medido de novo.

Relatório: `triagem-<data>.csv` e `.html` em paths.output_reports.
"""

from __future__ import annotations

import csv
import html
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from emupipeline.core import imaging, triage
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.hashing import file_sha256
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta

EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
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
        self._folder = cfg.folder or self.config.get("paths", "input_imgs")
        self._base = Path(self.config.base_dir)
        self._results: dict[Path, tuple[imaging.ImageStats, int, list[str]]] = {}
        self._lock = threading.Lock()

    def run(self, **kwargs: Any) -> None:
        folder = self._resolve_dir(self._folder, "Pasta de imagens (imaging.triage.folder)")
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
            sha = file_sha256(file_path)
            magick = imaging.version()
            cached = triage.cache_get(self._base, sha, magick)
            if cached is None:
                path = file_path.absolute()
                stats = imaging.measure(path, parallel=True)
                dhash = imaging.dhash(path, parallel=True)
                triage.cache_put(self._base, sha, magick, stats, dhash)
                status = "measured"
            else:
                (stats, dhash), status = cached, "cached"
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
        rows = []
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
        stem.with_suffix(".html").write_text(self._html(folder, rows, groups), encoding="utf-8")
        self.logger.info(f"Triagem: {stem.with_suffix('.csv')} e .html")

    @staticmethod
    def _html(folder: Path, rows: list[dict[str, Any]], groups: list[list[str]]) -> str:
        e = html.escape

        def img(path: str) -> str:
            uri = Path(path).absolute().as_uri()
            return f'<img src="{e(uri)}" alt="" loading="lazy">'

        parts = [
            "<!doctype html><meta charset='utf-8'><title>Triagem de imagens</title>",
            "<style>body{font-family:sans-serif}img{max-width:160px;max-height:120px}"
            "td{vertical-align:top;padding:4px}</style>",
            f"<h1>Triagem: {e(str(folder))}</h1>",
            "<p>Nada foi alterado. Decida você o que fazer com cada imagem.</p>",
            "<h2>Duplicadas</h2>",
        ]
        for n, group in enumerate(groups, 1):
            cells = "".join(f"<td>{img(p)}<br>{e(Path(p).name)}</td>" for p in group)
            parts.append(f"<p>Grupo {n}</p><table><tr>{cells}</tr></table>")
        for cls, title in (("blank", "Vazias"), ("blurry", "Borradas"), ("small", "Pequenas")):
            hits = [r for r in rows if cls in r["classes"].split()]
            parts.append(f"<h2>{title} ({len(hits)})</h2><table>")
            parts += [
                f"<tr><td>{img(r['arquivo'])}</td><td>{e(r['arquivo'])}<br>"
                f"{r['largura']}x{r['altura']}</td></tr>"
                for r in hits
            ]
            parts.append("</table>")
        return "\n".join(parts)
