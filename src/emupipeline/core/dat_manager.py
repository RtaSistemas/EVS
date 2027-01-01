"""
DatMaster v5 — parser and index of XML DATs (FBNeo/MAME).

Differences from v4:
  - Cache in SQLite (core/dat_cache.py), key = SHA-256 of the contents of the DAT
  - normalize_string() and resolve_driver() stay as module functions, for use in steps
"""

from __future__ import annotations

import difflib
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core import dat_cache
from emupipeline.core.dat_parser import DatParseError, DatRom, iter_dat, read_header
from emupipeline.core.hashing import file_sha256
from emupipeline.core.logger import setup_logger
from emupipeline.core.titles import (
    canonical,
    could_be_same,
    file_key,
    full_key,
    is_unofficial,
    normalize_string,
    picture_name,
    variants,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

log = setup_logger("DatMaster")

# Increase it when GameInfo or the format of the cache changes
# 5.1: GameInfo.roms (size and hashes of each file of the game)


# ---------------------------------------------------------------------------
# Module functions (also for the steps)
# ---------------------------------------------------------------------------


def resolve_driver(sourcefile: str) -> str:
    """
    Find the group from the attribute sourcefile of the DAT.

    'capcom/cps1.cpp' → 'capcom'
    'neogeo.cpp'      → 'neogeo'
    ''                → 'misc'
    """
    if not sourcefile:
        return "misc"
    sf = sourcefile.replace("\\", "/")
    if "/" in sf:
        folder = sf.split("/")[0]
        return (
            "misc" if not folder or folder.startswith(".") else folder
        )  # becomes the name of a file
    stem = sf.split(".")[0]
    _ALIASES = {
        "cps1": "cps1",
        "cps2": "cps2",
        "cps3": "cps3",
        "neogeo": "neogeo",
        "pgm": "pgm",
        "cave": "cave",
    }
    for key, val in _ALIASES.items():
        if key in stem:
            return val
    return stem or "misc"


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class GameInfo:
    name: str  # ROM name lowercase
    parent: str  # name of the parent (or its own, if it is the root)
    description: str  # original readable title
    driver: str  # group/driver
    roms: tuple[DatRom, ...] = ()  # expected files, with size and hashes
    year: str = ""  # as in the DAT: "1991", "199?"…
    manufacturer: str = ""  # "Capcom", "Capcom (Romstar license)"…
    is_bios: bool = False
    clean_title: str = field(init=False)

    def __post_init__(self) -> None:
        self.clean_title = normalize_string(self.description)


# ---------------------------------------------------------------------------
# DatMaster
# ---------------------------------------------------------------------------


def _default_cache_db() -> Path | None:
    """
    <base_dir>/.cache/dat-cache.db of the current config (None without a config).

    Incorrect config: the DAT is still read (a cache is only a cache), but with a warning. Before,
    the ConfigError (a SystemExit) was ignored without a message.
    """
    from emupipeline.core.config_schema import ConfigError

    try:
        from emupipeline.core.config import get_config

        cfg = get_config()

        return Path(cfg.base_dir) / ".cache" / "dat-cache.db"
    except ConfigError as exc:
        log.warning(
            f"The configuration is not valid. The DAT will be read without the cache.{exc.code}"
        )
        return None
    except (FileNotFoundError, OSError, AttributeError):
        return None


def _title_rank(game: GameInfo) -> tuple[bool, bool, int]:
    """Which game gets a title that fits more than one (the lowest wins; if equal, the sequence of
    the DAT)."""
    return (is_unofficial(game.description), game.parent != game.name, len(game.name))


class DatMaster:
    """
    Load an XML DAT, make indexes in memory, and answer queries.

    Indexes:
      rom_map   : {rom_name_lower: GameInfo}
      title_map : {clean_title:   GameInfo}   (the best game with this title)
      _full     : {full description, with the version: GameInfo}
      _titles   : {canonical title: (GameInfo, full?)} — full, or without the subtitle
      _joined   : {canonical title without spaces: canonical title}  ("out run" = "outrun")
      _bigrams  : {bigram: set[canonical title]}        (makes the fuzzy search faster)
    """

    def __init__(self, dat_path: str | Path, cache_dir: str | Path | None = None) -> None:
        self.dat_path = Path(dat_path)
        # Cache in SQLite outside the folder of the DAT (T10). Without cache_dir: <base_dir>/.cache.
        self._cache_db = (
            Path(cache_dir) / "dat-cache.db" if cache_dir is not None else _default_cache_db()
        )
        self.sha256 = ""
        self.header_version = ""
        self.rom_map: dict[str, GameInfo] = {}
        self.title_map: dict[str, GameInfo] = {}
        self._titles: dict[str, tuple[GameInfo, bool]] = {}
        self._joined: dict[str, str] = {}
        self._full: dict[str, GameInfo] = {}
        self._bigrams: dict[str, set[str]] = defaultdict(set)
        self._sha1_index: dict[str, list[tuple[GameInfo, DatRom]]] | None = None
        self._crc_index: dict[tuple[int, str], list[tuple[GameInfo, DatRom]]] | None = None
        self._load()

    @property
    def identity(self) -> dict[str, str]:
        """Which DAT was used (it goes to metrics.json and to the audit)."""
        return {
            "file": self.dat_path.name,
            "header_version": self.header_version,
            "sha256": self.sha256,
        }

    # ------------------------------------------------------------------
    # Cache (SQLite, key = SHA-256 of the full contents)
    # ------------------------------------------------------------------

    def _load(self) -> None:
        if not self.dat_path.exists():
            log.error(f"Cannot find the DAT: {self.dat_path}")
            return
        legacy = self.dat_path.with_suffix(".pickle")
        if legacy.exists():
            log.info(f"Old cache ignored (the program never opens it). You can delete it: {legacy}")
        self.sha256 = file_sha256(self.dat_path)
        try:
            self.header_version = read_header(self.dat_path).version
        except DatParseError:
            self.header_version = ""
        if self._cache_db is not None:
            cached = dat_cache.load(self._cache_db, self.sha256)
            if cached:
                for g in cached:
                    self._index_game(GameInfo(**g))
                self._build_title_index()
                log.info(
                    f"The cache is valid — {len(self.rom_map)} ROMs loaded and the XML "
                    "was not read."
                )
                return
        self._parse_xml()

    def _index_game(self, game: GameInfo) -> None:
        self.rom_map[game.name] = game

    def _parse_xml(self) -> None:
        if not self.dat_path.exists():
            log.error(f"Cannot find the DAT: {self.dat_path}")
            return

        log.info(f"Reading the XML: {self.dat_path.name} …")
        try:
            for entry in iter_dat(self.dat_path):
                clone_of = entry.cloneof
                self._index_game(
                    GameInfo(
                        name=entry.name.lower(),
                        parent=clone_of.lower() if clone_of else entry.name.lower(),
                        description=entry.description,
                        driver=resolve_driver(entry.sourcefile),
                        roms=tuple(entry.roms),
                        year=entry.year,
                        manufacturer=entry.manufacturer,
                        is_bios=entry.is_bios,
                    )
                )
        except DatParseError as exc:
            log.error(str(exc))
            self.rom_map, self.title_map = {}, {}
            self._titles, self._joined, self._full = {}, {}, {}
            return

        self._build_title_index()
        self._save_cache()
        log.info(f"Index: {len(self.rom_map)} ROMs, {len(self.title_map)} titles.")

    def _build_title_index(self) -> None:
        """One game for each title: the official one before the hack, the parent before the clone,
        sf2 before sf2ce."""
        whole: dict[str, list[GameInfo]] = defaultdict(list)
        short: dict[str, list[GameInfo]] = defaultdict(list)
        self._index_descriptions()
        for game in self.rom_map.values():
            full, cut = variants(game.description)
            for title in full:
                whole[title].append(game)
            for title in cut:
                short[title].append(game)
        self._titles = {}
        for index, is_whole in ((whole, True), (short, False)):
            for title, games in index.items():
                if title in self._titles:
                    continue  # the full title of a game wins over the cut title of a different one
                ranked = sorted(games, key=_title_rank)
                best = ranked[0]
                tied = {g.parent for g in ranked if _title_rank(g) == _title_rank(best)}
                if is_whole or len(tied) == 1:  # "Dungeons & Dragons" fits two: none
                    self._titles[title] = (best, is_whole)
        self._joined = {}
        for title in self._titles:  # the full ones come first
            self._joined.setdefault(title.replace(" ", ""), title)
        self._build_bigram_index()

    def _index_descriptions(self) -> None:
        """The full description and the title without the version; the best game gets each one."""
        self.title_map, self._full = {}, {}
        ranked = sorted(self.rom_map.values(), key=_title_rank)
        for key in (file_key, full_key):  # "S.O.S." and "SOS": only the punctuation is different
            for game in ranked:
                self._full.setdefault(key(game.description), game)
        for game in ranked:
            if game.clean_title:
                self.title_map.setdefault(game.clean_title, game)

    def _build_bigram_index(self) -> None:
        self._bigrams = defaultdict(set)
        self._bigram_len: dict[str, int] = {}
        for title in self._titles:
            grams = self._bigrams_of(title)
            self._bigram_len[title] = len(grams)  # calculated one time, not for each search
            for bg in grams:
                self._bigrams[bg].add(title)

    @staticmethod
    def _bigrams_of(s: str) -> list[str]:
        padded = f" {s} "
        return [padded[i : i + 2] for i in range(len(padded) - 1)]

    def _save_cache(self) -> None:
        if self._cache_db is None or not self.rom_map:
            return
        try:
            dat_cache.save(
                self._cache_db,
                self.sha256,
                file_name=self.dat_path.name,
                header_version=self.header_version,
                games=list(self.rom_map.values()),
            )
        except (OSError, sqlite3.Error) as exc:
            log.warning(f"Cannot save the cache of the DAT: {exc}")

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def get_game(self, name: str) -> GameInfo | None:
        return self.rom_map.get(name.lower())

    def find_by_hash(
        self,
        *,
        sha1: str | None = None,
        crc32: str | None = None,
        size: int | None = None,
    ) -> list[tuple[GameInfo, DatRom]]:
        """
        Games of the DAT that expect a file with these contents.

        Uses the SHA1 when it is given. Without a SHA1, it needs the CRC32 **and** the size, because
        the CRC32 alone has too many collisions to identify a file.
        """
        if self._sha1_index is None or self._crc_index is None:
            self._build_hash_index()
        if self._sha1_index is None:
            raise RuntimeError("invalid internal state: self._sha1_index is None")
        if self._crc_index is None:
            raise RuntimeError("invalid internal state: self._crc_index is None")
        if sha1:
            return list(self._sha1_index.get(sha1.lower(), []))
        if crc32 and size is not None:
            return list(self._crc_index.get((size, crc32.lower().zfill(8)), []))
        return []

    def _build_hash_index(self) -> None:
        sha1_index: dict[str, list[tuple[GameInfo, DatRom]]] = defaultdict(list)
        crc_index: dict[tuple[int, str], list[tuple[GameInfo, DatRom]]] = defaultdict(list)
        for game in self.rom_map.values():
            for rom in game.roms:
                if rom.sha1:
                    sha1_index[rom.sha1].append((game, rom))
                if rom.crc32 and rom.size is not None:
                    crc_index[(rom.size, rom.crc32)].append((game, rom))
        self._sha1_index = dict(sha1_index)
        self._crc_index = dict(crc_index)

    def search(
        self,
        filename: str,
        fuzzy_threshold: float = 0.80,
    ) -> tuple[GameInfo | None, str | None]:
        """
        Search in 3 layers: exact ROM → exact title → fuzzy (core.titles).
        Return (GameInfo, match_type) or (None, None). The GameInfo is the one of the matched game:
        a clone stays a clone (`game.parent` gives the parent).
        """
        game, match_type, _ = self.search_scored(filename, fuzzy_threshold)
        return game, match_type

    def search_scored(
        self,
        filename: str,
        fuzzy_threshold: float = 0.80,
    ) -> tuple[GameInfo | None, str | None, float]:
        """As `search`, with the score of the match: 1.0 for exact, the similarity for fuzzy."""
        stem = Path(filename).stem
        base, _ = picture_name(stem)
        for name in dict.fromkeys((stem, base)):  # the suffix of a scraper only if it is necessary
            for exact in self._exact(name):
                return exact

        # Fuzzy with a bigram pre-filter; a different number or word is a different game
        name = canonical(base)
        scored = [
            c for c in self._fuzzy_candidates(name, fuzzy_threshold) if could_be_same(name, c[1])
        ]
        if scored:
            score, best = max(scored)
            return self._titles[best][0], "fuzzy", round(score, 4)
        return None, None, 0.0

    def _exact(self, stem: str) -> Iterator[tuple[GameInfo, str, float]]:
        """
        The games with this ROM name or title, from the strongest signal to the weakest.

        The matched game is the one itself (a clone stays a clone). The caller goes to the parent
        (step organize_images: image_stem) and knows if the picture is of the game or of a clone.
        """
        raw, clean = stem.lower(), normalize_string(stem)
        if not clean:
            return
        rom = self.rom_map.get(raw)
        full = self._full.get(file_key(stem)) or self._full.get(full_key(stem))
        # A ROM name is in lowercase: "block" is the ROM; "Block" is the title, if there is one.
        if rom and (stem == raw or rom is full):
            yield rom, "exact_rom", 1.0
        if full:
            yield full, "exact_title", 1.0
        # A version that the DAT does not have ("(Brazil)") loses to the title without a doubt.
        sure = 0.995 if "(" in stem else 1.0
        if game := self.title_map.get(clean):
            yield game, "exact_title", sure
        if rom:
            yield rom, "exact_rom", 1.0
        title = self._joined.get(canonical(stem).replace(" ", ""))
        found, whole = self._titles[title] if title else (None, False)
        if found and whole:
            yield found, "exact_title", sure
        if game := self.rom_map.get(clean):  # "sf2 (USA)"
            yield game, "exact_rom", sure
        if found:  # without the subtitle: loses to the full one
            yield found, "exact_title", 0.99

    def _fuzzy_candidates(self, stem: str, threshold: float) -> list[tuple[float, str]]:
        """(similarity, title) of the titles with a similarity >= `threshold` (each one calculated
        only one time)."""
        stem_bgs = set(self._bigrams_of(stem))
        if not stem_bgs:
            return []

        scores: dict[str, int] = defaultdict(int)
        for bg in stem_bgs:
            for title in self._bigrams.get(bg, set()):
                scores[title] += 1

        n_stem = len(stem_bgs)
        sizes = self._bigram_len
        matcher = difflib.SequenceMatcher(None, stem)  # always the same sequence (a=stem, b=title)
        scored: list[tuple[float, str]] = []
        for title, cnt in scores.items():
            if cnt / (n_stem + sizes[title] - cnt) < 0.5:
                continue
            matcher.set_seq2(title)
            ratio = matcher.ratio()
            if ratio >= threshold:
                scored.append((ratio, title))
        return scored
