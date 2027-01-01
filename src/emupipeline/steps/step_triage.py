"""
Step image_triage — triage of pictures (EVS-WO-003 T8). It only reads: never changes, moves, or
deletes.

Measures each picture with ImageMagick (size, colors, brightness, sharpness, edges), puts it in
classes (broken, small, blank, blurry, pixel_art), and finds duplicates. The measures are in the
state.db by contents (SHA-256) and version of ImageMagick: the second time, only what changed is
measured again.

Report: `triage-<date>.csv` and `.html` in paths.output_reports. The HTML is complete in itself:
small thumbnails (longest side 160 px) as `data:`, MAX_THUMBS at most. It opens the same from the
panel (which blocks `file://`) and as a file.
"""

from __future__ import annotations

import base64
import contextvars
import csv
import html
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from emupipeline.core import imaging, presets, triage, verify
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.registry import register
from emupipeline.core.step_interface import After, StepMeta

EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
# Thumbnails in the HTML: only made smaller, longest side THUMB_SIDE; above MAX_THUMBS pictures, the
# others are shown only by name (the HTML does not grow without a limit).
THUMB_SIDE = 160
MAX_THUMBS = 300
REPORT_CLASSES = (
    ("broken", "Damaged"),
    ("blank", "Blank"),
    ("blurry", "Blurred"),
    ("small", "Small"),
    ("pixel_art", "Pixel art"),
)
CLASS_LABELS = {
    "small": "small",
    "blank": "blank",
    "blurry": "blurred",
    "pixel_art": "pixel art",
}


@register
class ImageTriage(BaseProcessor):
    meta = StepMeta(
        id="image_triage",
        label="Image triage",
        group="Pictures",
        description=(
            "Finds damaged, small, blank, blurred, pixel art, and duplicate "
            "pictures. It only makes a report."
        ),
        pipeline_order=999,
        needs=("paths.images",),
        position=52,
        after=(After("organize_images", "the new pictures go into the library only in that step"),),
    )
    default_stat_labels = {"measured": "measured", "cached": "from the cache", **CLASS_LABELS}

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
        self._results: dict[Path, tuple[imaging.ImageStats, list[str]]] = {}
        self._broken: dict[Path, str] = {}  # file → why it is not readable
        self._lock = threading.Lock()

    def run(self, **kwargs: Any) -> None:
        if not self.require_tools():  # D13: without the tool, stop here (each mode)
            return
        folder = self._resolve_dir(self._folder, "Folder of pictures (paths.images)")
        if folder is None:
            return
        files = self.scan(folder, extensions=EXTS)
        if not files:
            self.logger.info("There are no pictures for the triage.")
            return
        self.run_parallel(files)
        if self._mode == ExecutionMode.NORMAL and (self._results or self._broken):
            self._report(folder)

    def process_file(self, file_path: Path) -> str:
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(action="triage", source=str(file_path), reason="read only")
        if self._mode == ExecutionMode.DRY_RUN:
            return "dry_run"
        if problem := verify.quick_problem(file_path):
            self.logger.warning(f"{file_path.name}: {problem}.")
            return self._unreadable(file_path, problem, "skipped_bad_picture")
        try:
            stats, cached = triage.facts(file_path, self._base, parallel=True)
        except (imaging.ImagingError, OSError) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            return self._unreadable(file_path, str(exc), "error")
        classes = triage.classify(stats, self._thresholds)
        with self._lock:
            self._results[file_path] = (stats, classes)
        for cls in classes:
            self.update_stat(cls)
        self.note(detail=", ".join(classes) or "ok")
        return "cached" if cached else "measured"

    def _unreadable(self, file_path: Path, why: str, status: str) -> str:
        """Keep for the report a picture that is not readable; return `status`."""
        with self._lock:
            self._broken[file_path] = why
        self.note(detail=why)
        return status

    def _report(self, folder: Path) -> None:
        seen = {str(p): s for p, (s, classes) in self._results.items() if "blank" not in classes}
        groups = triage.duplicate_groups(seen, self._thresholds.dhash_distance)
        group_of = {path: n for n, g in enumerate(groups, 1) for path in g}
        self.update_stat("duplicate", len(group_of))
        if groups:
            self.logger.info(f"Duplicates: {len(group_of)} pictures in {len(groups)} group(s).")
        out = Path(str(self.config.get("paths", "output_reports")))
        out.mkdir(parents=True, exist_ok=True)
        stem = out / f"triage-{datetime.now():%Y%m%d-%H%M%S}"
        rows = [self._row(p, group_of) for p in sorted([*self._results, *self._broken])]
        # surrogateescape: a name that is not UTF-8 (old disk) stays the same as on the disk.
        with stem.with_suffix(".csv").open(
            "w", newline="", encoding="utf-8", errors="surrogateescape"
        ) as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        shown = [p for g in groups for p in g]
        shown += [
            r["file"]
            for c, _ in REPORT_CLASSES
            for r in rows
            if c in r["classes"].split() and c != "broken"
        ]
        thumbs = self._thumbnails(list(dict.fromkeys(shown))[:MAX_THUMBS])
        page = self._html(folder, rows, groups, thumbs)
        stem.with_suffix(".html").write_text(page, encoding="utf-8", errors="replace")
        self.logger.info(f"Triage: {stem.with_suffix('.csv')} and .html")

    def _row(self, path: Path, group_of: dict[str, int]) -> dict[str, str]:
        """The line of `path` in the CSV."""
        row = {"file": str(path), "classes": "broken", "duplicate_group": ""}
        if path in self._broken:
            blank = dict.fromkeys(("width", "height", "colors", "deviation", "sharpness"), "")
            return {**row, **blank, "reason": self._broken[path]}
        s, classes = self._results[path]
        return {
            "file": str(path),
            "classes": " ".join(classes),
            "duplicate_group": str(group_of.get(str(path), "")),
            "width": str(s.width),
            "height": str(s.height),
            "colors": str(s.colors),
            "deviation": f"{s.stddev:.4f}",
            "sharpness": f"{s.sharpness:.2f}",
            "reason": "",
        }

    def _thumbnail(self, path: str, dest: Path, chain: presets.Chain) -> str | None:
        """WebP thumbnail of `path` as a `data:` URI (None, with a warning, if it fails)."""
        try:
            imaging.apply(Path(path).absolute(), dest, chain, fmt="webp", parallel=True)
            data = base64.b64encode(dest.read_bytes()).decode("ascii")
        except (imaging.ImagingError, OSError) as exc:
            self.logger.warning(f"Thumbnail of {Path(path).name}: {exc}")
            return None
        return f"data:image/webp;base64,{data}"

    def _thumbnails(self, paths: list[str]) -> dict[str, str]:
        """WebP thumbnail of each picture as a `data:` URI (the ones that fail are left out)."""
        chain = presets.parse([{"resize": {"width": THUMB_SIDE, "height": THUMB_SIDE}}, "strip"])
        with (
            tempfile.TemporaryDirectory(prefix="emupipeline-triage-") as tmp,
            ThreadPoolExecutor(max_workers=self.threads) as pool,
        ):
            jobs = {
                path: pool.submit(
                    contextvars.copy_context().run,
                    self._thumbnail,
                    path,
                    Path(tmp) / f"{n}.webp",
                    chain,
                )
                for n, path in enumerate(paths)
            }
            made = {path: job.result() for path, job in jobs.items()}
        return {path: uri for path, uri in made.items() if uri}

    @staticmethod
    def _html(
        folder: Path,
        rows: list[dict[str, str]],
        groups: list[list[str]],
        thumbs: dict[str, str],
    ) -> str:
        e = html.escape

        def img(path: str) -> str:
            uri = thumbs.get(path)
            if uri is None:
                return "<span class='none'>no thumbnail</span>"
            return f'<img src="{uri}" alt="">'

        by_path = {r["file"]: r for r in rows}

        def cell(path: str) -> str:
            row = by_path[path]
            size = row["reason"] or f"{row['width']}x{row['height']}"
            name = e(str(Path(path).relative_to(folder)))
            return f"<td>{img(path)}<br>{name}<br>{e(size)}</td>"

        def table(paths: list[str]) -> str:
            return f"<table><tr>{''.join(map(cell, paths))}</tr></table>"

        parts = [
            "<!doctype html><html lang='en'><meta charset='utf-8'>",
            "<title>Image triage</title>",
            "<style>body{font-family:sans-serif}img{max-width:160px;max-height:160px;"
            "background:#888}table,tr{display:flex;flex-wrap:wrap}"
            "td{width:170px;padding:4px;word-break:break-all;font-size:.85em}"
            ".none{color:#666}</style>",
            f"<h1>Triage: {e(str(folder))}</h1>",
            "<p>Nothing was changed. You decide what to do with each picture.</p>",
        ]
        if groups:
            parts.append(f"<h2>Duplicates ({len(groups)} groups)</h2>")
        for n, group in enumerate(groups, 1):
            parts.append(f"<p>Group {n}</p>{table(group)}")
        for cls, title in REPORT_CLASSES:
            hits = [r["file"] for r in rows if cls in r["classes"].split()]
            if hits:
                parts.append(f"<h2>{title} ({len(hits)})</h2>{table(hits)}")
        if len(parts) == 5:
            parts.append("<p>Nothing to report.</p>")
        return "\n".join(parts)
