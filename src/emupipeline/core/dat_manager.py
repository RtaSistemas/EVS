"""
DatMaster v5 — Parser e índice de DATs XML (FBNeo/MAME).

Melhorias em relação à v4:
  - Hash MD5 64KB substituído por SHA-256 híbrido (primeiros 512KB + últimos 64KB)
    → detecta adições no final do XML, que é onde FBNeo adiciona novos jogos
  - Cache em SQLite (core/dat_cache.py), chave = SHA-256 do conteúdo do DAT
  - normalize_string() e resolve_driver() permanecem como funções de módulo
    para reutilização em steps
"""

from __future__ import annotations

import difflib
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from emupipeline.core import dat_cache
from emupipeline.core.dat_parser import DatParseError, DatRom, iter_dat, read_header
from emupipeline.core.hashing import file_sha256
from emupipeline.core.logger import setup_logger
from emupipeline.core.titles import (
    canonical,
    could_be_same,
    is_unofficial,
    normalize_string,
    variants,
)

log = setup_logger("DatMaster")

# Bump quando GameInfo ou o formato do cache mudar
# 5.1: GameInfo.roms (tamanho e hashes de cada arquivo do jogo)


# ---------------------------------------------------------------------------
# Funções utilitárias de módulo (reutilizáveis em steps)
# ---------------------------------------------------------------------------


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
        folder = sf.split("/")[0]
        return "misc" if not folder or folder.startswith(".") else folder  # vira nome de arquivo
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


def _default_cache_db() -> Path | None:
    """
    <base_dir>/.cache/dat-cache.db do config atual (None sem config).

    Config inválido: o DAT ainda é lido (o cache é só cache), mas com um aviso;
    antes o ConfigError (um SystemExit) era engolido sem dizer nada.
    """
    from emupipeline.core.config_schema import ConfigError

    try:
        from emupipeline.core.config import get_config

        cfg = get_config()

        return Path(cfg.base_dir) / ".cache" / "dat-cache.db"
    except ConfigError as exc:
        log.warning(f"Configuração inválida; o DAT será lido sem cache.{exc.code}")
        return None
    except (FileNotFoundError, OSError, AttributeError):
        return None


def _title_rank(game: GameInfo) -> tuple[bool, bool, int]:
    """Quem fica com um título que serve a vários (menor vence; no empate, a ordem do DAT)."""
    return (is_unofficial(game.description), game.parent != game.name, len(game.name))


class DatMaster:
    """
    Carrega DAT XML, constrói índices em memória e responde consultas.

    Índices:
      rom_map   : {rom_name_lower: GameInfo}
      title_map : {clean_title:   GameInfo}   (aponta para parent)
      _titles   : {título canônico: (GameInfo, inteiro?)} — inteiro, ou sem o subtítulo
      _joined   : {título canônico sem espaços: título canônico}  ("out run" = "outrun")
      _bigrams  : {bigram: set[título canônico]}        (aceleração fuzzy)
    """

    def __init__(self, dat_path: str | Path, cache_dir: str | Path | None = None) -> None:
        self.dat_path = Path(dat_path)
        # Cache em SQLite fora da pasta do DAT (T10). Sem cache_dir: <base_dir>/.cache.
        self._cache_db = (
            Path(cache_dir) / "dat-cache.db" if cache_dir is not None else _default_cache_db()
        )
        self.sha256 = ""
        self.header_version = ""
        self.rom_map: dict[str, GameInfo] = {}
        self.title_map: dict[str, GameInfo] = {}
        self._titles: dict[str, tuple[GameInfo, bool]] = {}
        self._joined: dict[str, str] = {}
        self._bigrams: dict[str, set[str]] = defaultdict(set)
        self._sha1_index: dict[str, list[tuple[GameInfo, DatRom]]] | None = None
        self._crc_index: dict[tuple[int, str], list[tuple[GameInfo, DatRom]]] | None = None
        self._load()

    @property
    def identity(self) -> dict[str, str]:
        """Qual DAT foi usado (vai para o metrics.json e a auditoria)."""
        return {
            "file": self.dat_path.name,
            "header_version": self.header_version,
            "sha256": self.sha256,
        }

    # ------------------------------------------------------------------
    # Cache (SQLite, chave = SHA-256 do conteúdo inteiro)
    # ------------------------------------------------------------------

    def _load(self) -> None:
        if not self.dat_path.exists():
            log.error(f"DAT não encontrado: {self.dat_path}")
            return
        legacy = self.dat_path.with_suffix(".pickle")
        if legacy.exists():
            log.info(f"Cache antigo ignorado (nunca é aberto); pode apagar: {legacy}")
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
                log.info(f"Cache válido — {len(self.rom_map)} ROMs carregadas sem ler o XML.")
                return
        self._parse_xml()

    def _index_game(self, game: GameInfo) -> None:
        self.rom_map[game.name] = game
        if not game.clean_title:
            return
        # title_map prioriza o parent; entre iguais, vence o primeiro do DAT.
        current = self.title_map.get(game.clean_title)
        if current is None or (current.parent != current.name and game.parent == game.name):
            self.title_map[game.clean_title] = game

    def _parse_xml(self) -> None:
        if not self.dat_path.exists():
            log.error(f"DAT não encontrado: {self.dat_path}")
            return

        log.info(f"Lendo XML: {self.dat_path.name} …")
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
                    )
                )
        except DatParseError as exc:
            log.error(str(exc))
            self.rom_map, self.title_map = {}, {}
            self._titles, self._joined = {}, {}
            return

        self._build_title_index()
        self._save_cache()
        log.info(f"Índice: {len(self.rom_map)} ROMs, {len(self.title_map)} títulos.")

    def _build_title_index(self) -> None:
        """Um jogo por título: o oficial antes do hack, o parent antes do clone, sf2 antes de sf2ce."""
        whole: dict[str, list[GameInfo]] = defaultdict(list)
        short: dict[str, list[GameInfo]] = defaultdict(list)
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
                    continue  # o título inteiro de um jogo vence o cortado de outro
                ranked = sorted(games, key=_title_rank)
                best = ranked[0]
                tied = {g.parent for g in ranked if _title_rank(g) == _title_rank(best)}
                if is_whole or len(tied) == 1:  # "Dungeons & Dragons" serve a dois: nenhum
                    self._titles[title] = (best, is_whole)
        self._joined = {}
        for title in self._titles:  # os inteiros vêm primeiro
            self._joined.setdefault(title.replace(" ", ""), title)
        self._build_bigram_index()

    def _build_bigram_index(self) -> None:
        self._bigrams = defaultdict(set)
        self._bigram_len: dict[str, int] = {}
        for title in self._titles:
            grams = self._bigrams_of(title)
            self._bigram_len[title] = len(grams)  # calculado uma vez, não a cada busca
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
            log.warning(f"Não foi possível salvar o cache do DAT: {exc}")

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
        if self._sha1_index is None:
            raise RuntimeError("estado interno inválido: self._sha1_index é None")
        if self._crc_index is None:
            raise RuntimeError("estado interno inválido: self._crc_index é None")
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
        Busca em 3 camadas: exata ROM → exata título → fuzzy (core.titles).
        Retorna (GameInfo, match_type) ou (None, None). O GameInfo é o do jogo casado:
        um clone continua clone (`game.parent` dá o parent).
        """
        game, match_type, _ = self.search_scored(filename, fuzzy_threshold)
        return game, match_type

    def search_scored(
        self,
        filename: str,
        fuzzy_threshold: float = 0.80,
    ) -> tuple[GameInfo | None, str | None, float]:
        """Como `search`, mais a nota do match: 1.0 para exato, a semelhança para fuzzy."""
        raw = Path(filename).stem.lower()
        stem = normalize_string(Path(filename).stem)
        if not stem:
            return None, None, 0.0

        # 1. Match exato pelo nome da ROM: primeiro o nome como está ("tetris (tengen)",
        #    "mahjong_game"); normalizar tira parênteses e "_" e cairia em outro jogo.
        for key in (raw, stem):
            if key in self.rom_map:
                # O próprio jogo (um clone continua clone): quem chama leva ao parent
                # (step 5: image_stem) e sabe se a imagem é do jogo ou de um clone.
                return self.rom_map[key], "exact_rom", 1.0

        # 2. O título: inteiro (1.0) ou sem o subtítulo (0.99: perde para o inteiro).
        name = canonical(Path(filename).stem)
        title = self._joined.get(name.replace(" ", ""))
        if title:
            game, whole = self._titles[title]
            return game, "exact_title", 1.0 if whole else 0.99

        # 3. Fuzzy com pré-filtragem por bi-gramas; número ou palavra diferente é outro jogo
        scored = [
            c for c in self._fuzzy_candidates(name, fuzzy_threshold) if could_be_same(name, c[1])
        ]
        if scored:
            score, best = max(scored)
            return self._titles[best][0], "fuzzy", round(score, 4)

        return None, None, 0.0

    def _fuzzy_candidates(self, stem: str, threshold: float) -> list[tuple[float, str]]:
        """(semelhança, título) dos títulos com semelhança >= `threshold` (cada uma calculada
        uma vez só)."""
        stem_bgs = set(self._bigrams_of(stem))
        if not stem_bgs:
            return []

        scores: dict[str, int] = defaultdict(int)
        for bg in stem_bgs:
            for title in self._bigrams.get(bg, set()):
                scores[title] += 1

        n_stem = len(stem_bgs)
        sizes = self._bigram_len
        matcher = difflib.SequenceMatcher(None, stem)  # mesma ordem de sempre (a=stem, b=título)
        scored: list[tuple[float, str]] = []
        for title, cnt in scores.items():
            if cnt / (n_stem + sizes[title] - cnt) < 0.5:
                continue
            matcher.set_seq2(title)
            ratio = matcher.ratio()
            if ratio >= threshold:
                scored.append((ratio, title))
        return scored
