"""
DatMaster v5 — Parser e índice de DATs XML (FBNeo/MAME).

Melhorias em relação à v4:
  - Hash MD5 64KB substituído por SHA-256 híbrido (primeiros 512KB + últimos 64KB)
    → detecta adições no final do XML, que é onde FBNeo adiciona novos jogos
  - CACHE_VERSION: bump invalida cache automaticamente após mudança de schema
  - normalize_string() e resolve_driver() permanecem como funções de módulo
    para reutilização em steps
"""

from __future__ import annotations

import difflib
import hashlib
import pickle
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from emupipeline.core.dat_parser import DatParseError, DatRom, iter_dat
from emupipeline.core.logger import setup_logger

log = setup_logger("DatMaster")

# Bump quando GameInfo ou o formato do cache mudar
# 5.1: GameInfo.roms (tamanho e hashes de cada arquivo do jogo)
CACHE_VERSION = "5.1"


# ---------------------------------------------------------------------------
# Funções utilitárias de módulo (reutilizáveis em steps)
# ---------------------------------------------------------------------------


def normalize_string(text: str) -> str:
    """
    Normaliza título para comparação case-insensitive sem tags regionais.

    'Street Fighter II (USA) [Rev B]' → 'street fighter ii'
    """
    if not text:
        return ""
    text = re.sub(r"\s*[\(\[].*?[\)\]]", "", text)
    text = unicodedata.normalize("NFKD", text).encode("ASCII", "ignore").decode("ASCII")
    text = text.lower().replace("&", "and")
    text = re.sub(r"[^a-z0-9\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def resolve_driver(sourcefile: str) -> str:
    """
    Determina o grupo a partir do atributo sourcefile do DAT.

    'capcom/cps1.cpp' → 'capcom'
    'neogeo.cpp'      → 'neogeo'
    ''                → 'misc'
    """
    if not sourcefile:
        return "misc"
    sf = sourcefile.replace("\\", "/")
    if "/" in sf:
        return sf.split("/")[0]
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
# Modelo de dados
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class GameInfo:
    name: str  # ROM name lowercase
    parent: str  # nome do parent (ou próprio se raiz)
    description: str  # título legível original
    driver: str  # grupo/driver
    roms: tuple[DatRom, ...] = ()  # arquivos esperados, com tamanho e hashes
    clean_title: str = field(init=False)

    def __post_init__(self) -> None:
        self.clean_title = normalize_string(self.description)


# ---------------------------------------------------------------------------
# DatMaster
# ---------------------------------------------------------------------------


class DatMaster:
    """
    Carrega DAT XML, constrói índices em memória e responde consultas.

    Índices:
      rom_map   : {rom_name_lower: GameInfo}
      title_map : {clean_title:   GameInfo}   (aponta para parent)
      _bigrams  : {bigram: set[title]}        (aceleração fuzzy)
    """

    def __init__(self, dat_path: str | Path) -> None:
        self.dat_path = Path(dat_path)
        self._cache_path = self.dat_path.with_suffix(".pickle")
        self.rom_map: dict[str, GameInfo] = {}
        self.title_map: dict[str, GameInfo] = {}
        self._bigrams: dict[str, set[str]] = defaultdict(set)
        self._sha1_index: dict[str, list[tuple[GameInfo, DatRom]]] | None = None
        self._crc_index: dict[tuple[int, str], list[tuple[GameInfo, DatRom]]] | None = None
        self._load()

    # ------------------------------------------------------------------
    # Fingerprint e cache
    # ------------------------------------------------------------------

    def _fingerprint(self) -> str:
        """
        SHA-256 híbrido: mtime + tamanho + início + fim do arquivo.

        Para DATs FBNeo/MAME:
          - Novos jogos são adicionados ao FINAL do XML
          - Hash só do início (v4) ignoraria essas adições
        """
        stat = self.dat_path.stat()
        h = hashlib.sha256()
        h.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode())

        with self.dat_path.open("rb") as f:
            if stat.st_size < 10 * 1024 * 1024:
                h.update(f.read())  # < 10MB: hash completo
            else:
                h.update(f.read(512 * 1024))  # primeiros 512KB
                f.seek(-65536, 2)
                h.update(f.read())  # últimos 64KB

        return h.hexdigest()

    def _load(self) -> None:
        if self._cache_path.exists():
            try:
                with self._cache_path.open("rb") as f:
                    cached = pickle.load(f)
                if (
                    cached.get("cache_version") == CACHE_VERSION
                    and cached.get("fingerprint") == self._fingerprint()
                ):
                    log.info("Cache válido — carregamento instantâneo.")
                    self.rom_map = cached["rom_map"]
                    self.title_map = cached["title_map"]
                    self._bigrams = cached["bigrams"]
                    return
                log.info("Cache desatualizado — reconstruindo índices…")
            except Exception as exc:
                log.warning(f"Cache inválido ({exc}), reconstruindo…")

        self._parse_xml()

    def _parse_xml(self) -> None:
        if not self.dat_path.exists():
            log.error(f"DAT não encontrado: {self.dat_path}")
            return

        log.info(f"Lendo XML: {self.dat_path.name} …")
        try:
            for entry in iter_dat(self.dat_path):
                clone_of = entry.cloneof
                game = GameInfo(
                    name=entry.name.lower(),
                    parent=clone_of.lower() if clone_of else entry.name.lower(),
                    description=entry.description,
                    driver=resolve_driver(entry.sourcefile),
                    roms=tuple(entry.roms),
                )
                self.rom_map[game.name] = game

                # title_map prioriza o parent
                if game.clean_title and (game.clean_title not in self.title_map or not clone_of):
                    self.title_map[game.clean_title] = game
        except DatParseError as exc:
            log.error(f"Erro de parse XML: {exc}")
            self.rom_map, self.title_map = {}, {}
            return

        self._build_bigram_index()
        self._save_cache()
        log.info(f"Índice: {len(self.rom_map)} ROMs, {len(self.title_map)} títulos.")

    def _build_bigram_index(self) -> None:
        self._bigrams = defaultdict(set)
        for title in self.title_map:
            for bg in self._bigrams_of(title):
                self._bigrams[bg].add(title)

    @staticmethod
    def _bigrams_of(s: str) -> list[str]:
        padded = f" {s} "
        return [padded[i : i + 2] for i in range(len(padded) - 1)]

    def _save_cache(self) -> None:
        try:
            with self._cache_path.open("wb") as f:
                pickle.dump(
                    {
                        "cache_version": CACHE_VERSION,
                        "fingerprint": self._fingerprint(),
                        "rom_map": self.rom_map,
                        "title_map": self.title_map,
                        "bigrams": self._bigrams,
                    },
                    f,
                    protocol=pickle.HIGHEST_PROTOCOL,
                )
        except Exception as exc:
            log.warning(f"Não foi possível salvar cache: {exc}")

    # ------------------------------------------------------------------
    # Consultas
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
        Jogos do DAT que esperam um arquivo com este conteúdo.

        Usa o SHA1 quando ele é dado. Sem SHA1, exige CRC32 **e** tamanho,
        porque só o CRC32 tem colisões demais para identificar um arquivo.
        """
        if self._sha1_index is None or self._crc_index is None:
            self._build_hash_index()
        assert self._sha1_index is not None and self._crc_index is not None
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
        Busca em 3 camadas: exata ROM → exata título → fuzzy.
        Retorna (GameInfo, match_type) ou (None, None).
        """
        game, match_type, _ = self.search_scored(filename, fuzzy_threshold)
        return game, match_type

    def search_scored(
        self,
        filename: str,
        fuzzy_threshold: float = 0.80,
    ) -> tuple[GameInfo | None, str | None, float]:
        """Como `search`, mais a nota do match: 1.0 para exato, a semelhança para fuzzy."""
        stem = normalize_string(Path(filename).stem)
        if not stem:
            return None, None, 0.0

        # 1. Match exato pelo nome da ROM
        if stem in self.rom_map:
            game = self.rom_map[stem]
            return self.rom_map.get(game.parent, game), "exact_rom", 1.0

        # 2. Match exato pelo título limpo
        if stem in self.title_map:
            return self.title_map[stem], "exact_title", 1.0

        # 3. Fuzzy com pré-filtragem por bi-gramas
        candidates = self._fuzzy_candidates(stem, fuzzy_threshold)
        if candidates:
            scored = [(difflib.SequenceMatcher(None, stem, t).ratio(), t) for t in candidates]
            score, best = max(scored)
            return self.title_map[best], "fuzzy", round(score, 4)

        return None, None, 0.0

    def _fuzzy_candidates(self, stem: str, threshold: float) -> list[str]:
        stem_bgs = set(self._bigrams_of(stem))
        if not stem_bgs:
            return []

        scores: dict[str, int] = defaultdict(int)
        for bg in stem_bgs:
            for title in self._bigrams.get(bg, set()):
                scores[title] += 1

        n_stem = len(stem_bgs)
        rough = [
            t for t, cnt in scores.items() if cnt / (n_stem + len(self._bigrams_of(t)) - cnt) >= 0.5
        ]
        return [t for t in rough if difflib.SequenceMatcher(None, stem, t).ratio() >= threshold]
