"""
Triagem de imagens (EVS-WO-003 T8, D10–D12): classes e duplicatas a partir das
medidas do ImageMagick (core.imaging). Só lê e relata; nunca muda imagem.
"""

from __future__ import annotations

import itertools
import math
import sqlite3
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Any

from emupipeline.core import state
from emupipeline.core.imaging import ImageStats

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@dataclass(frozen=True)
class Thresholds:
    """Limites das classes (config: imaging.triage)."""

    min_long_side: int = 640
    blank_stddev: float = 0.02
    blur_detail: float = 0.45
    pixel_art_max_colors: int = 256
    dhash_distance: int = 6

    @classmethod
    def from_config(cls, cfg: Any) -> Thresholds:
        """Os limites de `imaging.triage` do config."""
        return cls(**{f.name: getattr(cfg, f.name) for f in fields(cls)})


# Um ícone pequeno num fundo transparente varia pouco no total, mas não é uma imagem vazia.
_BLANK_CONTRAST = 0.2


def classify(s: ImageStats, t: Thresholds) -> list[str]:
    """Classes da imagem, em ordem alfabética ([] = nada a apontar)."""
    if s.stddev < t.blank_stddev and s.contrast < _BLANK_CONTRAST:
        return ["blank"]  # vazia: "borrada" ou "pequena" seria ruído
    classes = []
    if max(s.width, s.height) < t.min_long_side:
        classes.append("small")
    if s.sharpness < t.blur_detail:
        classes.append("blurry")
    if s.colors <= t.pixel_art_max_colors and s.hard_edges:
        classes.append("pixel_art")
    return sorted(classes)


def dhash(look: bytes) -> int:
    """
    Hash perceptual de 64 bits (dHash) da imagem 16x16 (`ImageStats.look`): cada bit diz se
    um ponto é mais claro que o segundo à direita. Imagens parecidas têm hashes próximos.
    """
    light = [r + g + b for r, g, b in zip(look[:256], look[256:512], look[512:], strict=True)]
    bits = 0
    for row in range(0, 256, 32):
        for x in range(row, row + 16, 2):
            bits = (bits << 1) | (light[x] > light[x + 2 if x < row + 14 else x + 1])
    return bits


_SAME_LOOK = 0.1  # diferença ÷ variação da própria imagem: cópias medem até 0,06
_SAME_SHAPE = 1.05  # largura ÷ altura: até 5% de diferença


@dataclass(frozen=True)
class _Look:
    """O que se compara de uma imagem, calculado uma vez."""

    shape: float
    hash: int
    pixels: tuple[int, ...]
    spread: float  # distância da imagem à sua própria cor média

    @classmethod
    def of(cls, s: ImageStats) -> _Look:
        average = []
        for c in (0, 256, 512):
            average += [sum(s.look[c : c + 256]) / 256] * 256
        return cls(s.width / s.height, dhash(s.look), tuple(s.look), math.dist(s.look, average))

    def same(self, other: _Look) -> bool:
        """A mesma imagem, talvez em outro tamanho ou formato?"""
        if max(self.shape, other.shape) > _SAME_SHAPE * min(self.shape, other.shape):
            return False
        limit = _SAME_LOOK * min(self.spread, other.spread)
        if abs(self.spread - other.spread) > limit:  # a distância dos pixels nunca é menor que isto
            return False
        return math.dist(self.pixels, other.pixels) <= limit


def _candidates(hashes: list[int], max_distance: int) -> Iterator[tuple[int, int]]:
    """
    Pares com até `max_distance` bits diferentes (um par pode vir mais de uma vez).

    Com o hash cortado em `max_distance + 1` pedaços, um par desses tem um pedaço igual:
    só quem divide um pedaço é comparado.
    """
    cuts = [64 * n // (max_distance + 1) for n in range(max_distance + 2)]
    for low, high in itertools.pairwise(cuts):
        buckets: dict[int, list[int]] = {}
        for i, value in enumerate(hashes):
            buckets.setdefault(value >> low & ((1 << (high - low)) - 1), []).append(i)
        for bucket in buckets.values():
            for i, j in itertools.combinations(bucket, 2):
                if (hashes[i] ^ hashes[j]).bit_count() <= max_distance:
                    yield i, j


def duplicate_groups(stats: dict[str, ImageStats], max_distance: int) -> list[list[str]]:
    """
    Grupos da mesma imagem (em outro tamanho, formato ou qualidade), ordenados.

    O hash só escolhe as candidatas: nele, desenhos diferentes sobre um fundo liso são
    iguais. Quem decide é a comparação dos pixels.
    """
    keys = sorted(stats)
    looks = [_Look.of(stats[k]) for k in keys]
    parent = {k: k for k in keys}

    def root(k: str) -> str:
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for i, j in _candidates([look.hash for look in looks], max_distance):
        a, b = root(keys[i]), root(keys[j])
        if a != b and looks[i].same(looks[j]):
            parent[max(a, b)] = min(a, b)
    groups: dict[str, list[str]] = {}
    for k in keys:
        groups.setdefault(root(k), []).append(k)
    return sorted(g for g in groups.values() if len(g) > 1)


_CACHE_QUERY = (
    "SELECT format, width, height, colors, stddev, contrast, sharpness, hard_edges, look "
    "FROM image_measures WHERE sha256 = ? AND magick = ?"
)


def cache_get(base_dir: Path, sha256: str, magick: str) -> ImageStats | None:
    """Medidas guardadas para este conteúdo e esta versão do ImageMagick."""
    with state.connect(base_dir) as conn:
        row = conn.execute(_CACHE_QUERY, (sha256, magick)).fetchone()
    return _from_row(row)


def _cache_peek(base_dir: Path, sha256: str, magick: str) -> ImageStats | None:
    """Como `cache_get`, sem criar nem migrar o banco (simular e auditar não gravam nada)."""
    if not state.state_path(base_dir).exists():
        return None
    try:
        with state.read_only(base_dir) as conn:
            row = conn.execute(_CACHE_QUERY, (sha256, magick)).fetchone()
    except sqlite3.OperationalError:  # banco de uma versão sem a tabela
        return None
    return _from_row(row)


def _from_row(row: tuple[Any, ...] | None) -> ImageStats | None:
    if row is None:
        return None
    fmt, width, height, colors, stddev, contrast, sharpness, hard, look = row
    return ImageStats(
        fmt, width, height, colors, stddev, contrast, sharpness, hard_edges=bool(hard), look=look
    )


def cache_put(base_dir: Path, sha256: str, magick: str, s: ImageStats) -> None:
    """Guarda as medidas (substitui se já houver)."""
    with state.connect(base_dir) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO image_measures VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sha256,
                magick,
                s.format,
                s.width,
                s.height,
                s.colors,
                s.stddev,
                s.contrast,
                s.sharpness,
                s.hard_edges,
                s.look,
            ),
        )


def facts(
    path: Path, base_dir: Path, *, parallel: bool = False, store: bool = True
) -> tuple[ImageStats, bool]:
    """
    Medidas de `path`, do cache quando o conteúdo já foi medido.

    Devolve (medidas, veio_do_cache). Usado pela triagem e pela rota do upscale.
    `store=False` (simular, auditar): lê o cache se existir e não grava nada.
    """
    from emupipeline.core import imaging
    from emupipeline.core.hashing import file_sha256

    sha = file_sha256(path)
    magick = imaging.version()
    cached = (cache_get if store else _cache_peek)(base_dir, sha, magick)
    if cached is not None:
        return cached, True
    stats = imaging.measure(path.absolute(), parallel=parallel)
    if store:
        cache_put(base_dir, sha, magick, stats)
    return stats, False
