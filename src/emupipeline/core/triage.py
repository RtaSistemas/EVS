"""
Triagem de imagens (EVS-WO-003 T8, D10–D12): classes e duplicatas a partir das
medidas do ImageMagick (core.imaging). Só lê e relata; nunca muda imagem.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Any

from emupipeline.core import state
from emupipeline.core.imaging import ImageStats

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class Thresholds:
    """Limites das classes (config: imaging.triage)."""

    min_long_side: int = 640
    blank_stddev: float = 0.02
    blur_sharpness: float = 0.005
    pixel_art_max_colors: int = 256
    pixel_art_min_sharpness: float = 0.05
    dhash_distance: int = 6

    @classmethod
    def from_config(cls, cfg: Any) -> Thresholds:
        """Os limites de `imaging.triage` do config."""
        return cls(**{f.name: getattr(cfg, f.name) for f in fields(cls)})


def classify(s: ImageStats, t: Thresholds) -> list[str]:
    """Classes da imagem, em ordem alfabética ([] = nada a apontar)."""
    if s.stddev < t.blank_stddev:
        return ["blank"]  # vazia: "borrada" ou "pequena" seria ruído
    classes = []
    if max(s.width, s.height) < t.min_long_side:
        classes.append("small")
    if s.sharpness < t.blur_sharpness:
        classes.append("blurry")
    if s.colors <= t.pixel_art_max_colors and s.sharpness >= t.pixel_art_min_sharpness:
        classes.append("pixel_art")
    return sorted(classes)


def hamming(a: int, b: int) -> int:
    """Bits diferentes entre dois hashes."""
    return (a ^ b).bit_count()


def duplicate_groups(hashes: dict[str, int], max_distance: int) -> list[list[str]]:
    """Grupos de imagens parecidas (distância ≤ max_distance, transitivo). Ordenados."""
    keys = sorted(hashes)
    parent = {k: k for k in keys}

    def root(k: str) -> str:
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for i, a in enumerate(keys):
        for b in keys[i + 1 :]:
            if hamming(hashes[a], hashes[b]) <= max_distance:
                parent[root(b)] = root(a)
    groups: dict[str, list[str]] = {}
    for k in keys:
        groups.setdefault(root(k), []).append(k)
    return sorted(g for g in groups.values() if len(g) > 1)


_CACHE_QUERY = (
    "SELECT format, width, height, colors, mean, stddev, sharpness, dhash "
    "FROM image_facts WHERE sha256 = ? AND magick = ?"
)


def cache_get(base_dir: Path, sha256: str, magick: str) -> tuple[ImageStats, int] | None:
    """Medidas guardadas para este conteúdo e esta versão do ImageMagick."""
    with state.connect(base_dir) as conn:
        row = conn.execute(_CACHE_QUERY, (sha256, magick)).fetchone()
    return _from_row(row)


def _cache_peek(base_dir: Path, sha256: str, magick: str) -> tuple[ImageStats, int] | None:
    """Como `cache_get`, sem criar nem migrar o banco (simular e auditar não gravam nada)."""
    if not state.state_path(base_dir).exists():
        return None
    try:
        with state.read_only(base_dir) as conn:
            row = conn.execute(_CACHE_QUERY, (sha256, magick)).fetchone()
    except sqlite3.OperationalError:  # banco de uma versão sem a tabela
        return None
    return _from_row(row)


def _from_row(row: tuple[Any, ...] | None) -> tuple[ImageStats, int] | None:
    if row is None:
        return None
    return ImageStats(*row[:7]), int(row[7], 16)


def cache_put(base_dir: Path, sha256: str, magick: str, s: ImageStats, dhash: int) -> None:
    """Guarda as medidas (substitui se já houver)."""
    with state.connect(base_dir) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO image_facts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sha256,
                magick,
                s.format,
                s.width,
                s.height,
                s.colors,
                s.mean,
                s.stddev,
                s.sharpness,
                f"{dhash:016x}",
            ),
        )


def facts(
    path: Path, base_dir: Path, *, parallel: bool = False, store: bool = True
) -> tuple[ImageStats, int, bool]:
    """
    Medidas e dHash de `path`, do cache quando o conteúdo já foi medido.

    Devolve (medidas, dhash, veio_do_cache). Usado pela triagem e pela rota do upscale.
    `store=False` (simular, auditar): lê o cache se existir e não grava nada.
    """
    from emupipeline.core import imaging
    from emupipeline.core.hashing import file_sha256

    sha = file_sha256(path)
    magick = imaging.version()
    cached = (cache_get if store else _cache_peek)(base_dir, sha, magick)
    if cached is not None:
        return cached[0], cached[1], True
    stats = imaging.measure(path.absolute(), parallel=parallel)
    dhash = imaging.dhash(path.absolute(), parallel=parallel)
    if store:
        cache_put(base_dir, sha, magick, stats, dhash)
    return stats, dhash, False
