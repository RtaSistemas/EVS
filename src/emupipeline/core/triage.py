"""
Triage of pictures (EVS-WO-003 T8, D10–D12): classes and duplicates from the measures of ImageMagick
(core.imaging). It only reads and reports; it never changes a picture.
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
    """Limits of the classes (config: imaging.triage)."""

    min_long_side: int = 640
    blank_stddev: float = 0.02
    blur_detail: float = 0.45
    pixel_art_max_colors: int = 256
    dhash_distance: int = 6

    @classmethod
    def from_config(cls, cfg: Any) -> Thresholds:
        """The limits of `imaging.triage` of the config."""
        return cls(**{f.name: getattr(cfg, f.name) for f in fields(cls)})


# A small icon on a transparent background changes little in total, but it is not a blank picture.
_BLANK_CONTRAST = 0.2


def classify(s: ImageStats, t: Thresholds) -> list[str]:
    """Classes of the picture, in alphabetical order ([] = nothing to report)."""
    if s.stddev < t.blank_stddev and s.contrast < _BLANK_CONTRAST:
        return ["blank"]  # blank: "blurry" or "small" would be noise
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
    Perceptual hash of 64 bits (dHash) of the 16x16 picture (`ImageStats.look`): each bit tells if a
    point is lighter than the second one to its right. Similar pictures have hashes that are near.
    """
    light = [r + g + b for r, g, b in zip(look[:256], look[256:512], look[512:], strict=True)]
    bits = 0
    for row in range(0, 256, 32):
        for x in range(row, row + 16, 2):
            bits = (bits << 1) | (light[x] > light[x + 2 if x < row + 14 else x + 1])
    return bits


_SAME_LOOK = 0.1  # difference ÷ variation of the picture itself: copies measure up to 0.06
_SAME_SHAPE = 1.05  # width ÷ height: up to 5% of difference


@dataclass(frozen=True)
class _Look:
    """What is compared of a picture, calculated one time."""

    shape: float
    hash: int
    pixels: tuple[int, ...]
    spread: float  # distance from the picture to its own average color

    @classmethod
    def of(cls, s: ImageStats) -> _Look:
        average = []
        for c in (0, 256, 512):
            average += [sum(s.look[c : c + 256]) / 256] * 256
        return cls(s.width / s.height, dhash(s.look), tuple(s.look), math.dist(s.look, average))

    def same(self, other: _Look) -> bool:
        """The same picture, possibly in a different size or format?"""
        if max(self.shape, other.shape) > _SAME_SHAPE * min(self.shape, other.shape):
            return False
        limit = _SAME_LOOK * min(self.spread, other.spread)
        if (
            abs(self.spread - other.spread) > limit
        ):  # the distance of the pixels is never smaller than this
            return False
        return math.dist(self.pixels, other.pixels) <= limit


def _candidates(hashes: list[int], max_distance: int) -> Iterator[tuple[int, int]]:
    """
    Pairs with up to `max_distance` different bits (a pair can come more than one time).

    With the hash cut in `max_distance + 1` parts, such a pair has one equal part: only the ones
    with an equal part are compared.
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
    Groups of the same picture (in a different size, format, or quality), sorted.

    The hash only selects the candidates: different drawings on a smooth background have the same
    hash. The comparison of the pixels decides.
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
    """Measures kept for these contents and this version of ImageMagick."""
    with state.connect(base_dir) as conn:
        row = conn.execute(_CACHE_QUERY, (sha256, magick)).fetchone()
    return _from_row(row)


def _cache_peek(base_dir: Path, sha256: str, magick: str) -> ImageStats | None:
    """As `cache_get`, and it does not make or migrate the database (simulate and audit write
    nothing)."""
    if not state.state_path(base_dir).exists():
        return None
    try:
        with state.read_only(base_dir) as conn:
            row = conn.execute(_CACHE_QUERY, (sha256, magick)).fetchone()
    except sqlite3.OperationalError:  # database of a version without the table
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
    """Keep the measures (replace them if they exist)."""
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
    Measures of `path`, from the cache when the contents were measured before.

    Return (measures, from_the_cache). The triage and the route of the upscale use it. `store=False`
    (simulate, audit): reads the cache if it exists and writes nothing.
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
