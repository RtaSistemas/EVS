"""
Triagem de imagens no painel, com miniaturas (EVS-WO-007 T3). Sem FastAPI aqui.

O relatório HTML do step usa `file://`, que a CSP do painel bloqueia. Aqui o painel
lê o CSV mais novo (`triagem-*.csv`) e serve miniaturas pelo próprio servidor:

- só imagens dentro de `paths.images` (`core.paths.ensure_within`); linha do CSV que
  aponta para fora é ignorada, e o pedido de uma miniatura recusa "..", caminho
  absoluto e link para fora;
- a miniatura é gerada pelo ImageMagick (`core.imaging`) e guardada em
  `<base_dir>/.cache/thumbs/` com nome gerado; o cache tem tamanho máximo.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from emupipeline.core import presets
from emupipeline.core.hashing import text_sha256
from emupipeline.core.paths import UnsafePathError, ensure_within
from emupipeline.web.preview import EXTS, PreviewError, folder_for, render_into_cache

CLASSES = ("broken", "blank", "blurry", "small", "pixel_art")
PER_CLASS = 200  # miniaturas por classe mostradas de uma vez
MAX_GROUPS = 100  # grupos de duplicadas mostrados de uma vez (o total vem em groups_total)
CACHE_FILES = 800
THUMB = {"width": 160, "height": 120}
_REPORT_NAMES = ("triage-", "triagem-")  # the second one: before version 5.2
_OLD_COLUMNS = {  # the columns before version 5.2
    "arquivo": "file",
    "grupo_duplicado": "duplicate_group",
    "largura": "width",
    "altura": "height",
    "motivo": "reason",
}
LIBRARY_KEY = "paths.images"  # nome do campo nas mensagens de recusa


def thumb_dir(cfg: Any) -> Path:
    """Pasta do cache de miniaturas."""
    return Path(cfg.base_dir) / ".cache" / "thumbs"


def _latest(cfg: Any) -> Path | None:
    reports = Path(str(cfg.get("paths", "output_reports")))
    found = sorted(
        (p for p in reports.glob("triage*-*.csv") if p.name.startswith(_REPORT_NAMES)),
        key=lambda p: p.stem.partition("-")[2],
    )  # no folder: empty list
    return found[-1] if found else None


def _relative(library: Path, raw: str | None) -> str | None:
    """O caminho relativo a `paths.images`, ou None se a linha aponta para fora."""
    if not raw:
        return None
    try:
        path = Path(raw).resolve()
        ensure_within(library, path, key=LIBRARY_KEY)  # pragma: no mutate — a mensagem é descartada  # fmt: skip
        return path.relative_to(library).as_posix()
    except (UnsafePathError, ValueError, OSError):
        return None


def summary(cfg: Any) -> dict[str, Any]:
    """O relatório de triagem mais novo, pronto para a tela (ou `report: None`)."""
    body: dict[str, Any] = {
        "report": None,
        "counts": {},
        "groups": [],
        "groups_total": 0,
        "outside": 0,  # linhas de outra pasta de imagens (paths.images mudou)
        "items": {c: [] for c in CLASSES},
    }
    report = _latest(cfg)
    if report is None:
        return body
    try:
        library = folder_for(cfg, "images")
    except PreviewError:
        return body
    body["report"] = report.name
    counts = dict.fromkeys(CLASSES, 0)
    groups: dict[str, list[dict[str, str]]] = {}
    with report.open(newline="", encoding="utf-8", errors="surrogateescape") as fh:
        for raw in csv.DictReader(fh):
            row = {_OLD_COLUMNS.get(name, name): value for name, value in raw.items()}
            rel = _relative(library, row.get("file"))
            if rel is None:
                body["outside"] += 1
                continue
            size = row.get("reason") or f"{row.get('width')}x{row.get('height')}"
            item = {"path": rel, "size": size}
            if row.get("duplicate_group"):
                groups.setdefault(row["duplicate_group"], []).append(item)
            for cls in (row.get("classes") or "").split():  # pragma: no mutate — "XXXX" não é uma classe  # fmt: skip
                if cls in counts:
                    counts[cls] += 1
                    if len(body["items"][cls]) < PER_CLASS:
                        body["items"][cls].append(item)
    body["counts"] = {c: n for c, n in counts.items() if n}
    body["groups"] = list(groups.values())[:MAX_GROUPS]
    body["groups_total"] = len(groups)
    if groups:
        body["counts"]["duplicate"] = sum(len(g) for g in groups.values())
    return body


def thumbnail(cfg: Any, rel: str) -> Path:
    """A miniatura (no cache) de uma imagem de `paths.images`."""
    library = folder_for(cfg, "images")
    if "\x00" in rel:
        raise PreviewError("The path is not valid.")
    src = library / rel
    try:
        ensure_within(library, src.resolve(), key=LIBRARY_KEY)
    except UnsafePathError as exc:
        raise PreviewError(str(exc)) from None
    if not src.is_file() or src.suffix.lower() not in EXTS:
        raise PreviewError("Cannot find the picture.", 404)
    cache = thumb_dir(cfg)
    cache.mkdir(parents=True, exist_ok=True)
    stat = src.stat()
    name = text_sha256(f"{src}|{stat.st_mtime_ns}|{stat.st_size}")[:16] + ".webp"
    dest = cache / name
    if not dest.is_file():
        chain = presets.parse([{"resize": THUMB}, "strip"])
        render_into_cache(src, dest, chain, fmt="webp")
        _prune(cache)
    return dest


def _prune(cache: Path) -> None:
    files = sorted(cache.glob("*.webp"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    for old in files[CACHE_FILES:]:
        old.unlink(missing_ok=True)  # pragma: no mutate — só muda se o arquivo sumir antes  # fmt: skip
