"""
Quais jogos do DAT vão para a biblioteca (steps 1 e 2, D30).

O igir tem `--single` (um jogo por família), mas ele escolhe o jogo principal mesmo
quando o usuário só tem o clone, e aí não copia nenhum dos dois. A escolha é feita
aqui, a partir do que o igir reconheceu na pasta de ROMs.
"""

from __future__ import annotations

import csv
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core.dat_manager import resolve_driver
from emupipeline.core.dat_parser import GAME_TAGS

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence

# Código da região (como no igir) → como ela aparece nos títulos: "(US 911003)".
_REGION_WORDS = {
    "ARG": ("argentina",),
    "ASI": ("asia",),
    "AUS": ("australia",),
    "BEL": ("belgium",),
    "BRA": ("brazil",),
    "CAN": ("canada",),
    "CHN": ("china", "chinese"),
    "DAN": ("denmark",),
    "EUR": ("europe", "euro"),
    "FRA": ("france", "french"),
    "FYN": ("finland",),
    "GER": ("germany", "german"),
    "GRE": ("greece",),
    "HK": ("hong kong",),
    "HOL": ("netherlands", "holland"),
    "ITA": ("italy", "italian"),
    "JPN": ("japan", "japanese", "jp"),
    "KOR": ("korea", "korean"),
    "MEX": ("mexico",),
    "NOR": ("norway",),
    "NZ": ("new zealand",),
    "POR": ("portugal",),
    "RUS": ("russia",),
    "SPA": ("spain", "spanish"),
    "SWE": ("sweden",),
    "TAI": ("taiwan",),
    "UK": ("uk", "united kingdom"),
    "USA": ("usa", "us"),
    "WORLD": ("world",),
}
_UNOFFICIAL = re.compile(r"\b(hack|bootleg|homebrew)\b", re.IGNORECASE)
_ARCHIVES = (".zip", ".7z", ".rar")


@dataclass(frozen=True, eq=False)
class Game:
    """Um jogo de um DAT, com o elemento XML de onde veio."""

    element: ET.Element
    dat: str  # nome do arquivo DAT, sem extensão

    @property
    def name(self) -> str:
        return self.element.get("name", "")

    @property
    def description(self) -> str:
        return self.element.findtext("description") or ""

    @property
    def parent(self) -> str:
        """Nome do jogo principal; vazio se este não é um clone."""
        return self.element.get("cloneof") or ""

    @property
    def is_bios(self) -> bool:
        return self.element.get("isbios", "no") == "yes"

    @property
    def unofficial(self) -> bool:
        """Hack, bootleg ou homebrew, pelo comentário do DAT ou pelo título."""
        text = f"{self.element.findtext('comment') or ''} {self.description}"
        return _UNOFFICIAL.search(text) is not None

    def driver(self) -> str:
        """Pasta do jogo: o driver, ou o nome do DAT quando ele não diz o driver."""
        source = self.element.get("sourcefile")
        folder = resolve_driver(source) if source else self.dat
        return "misc" if folder in (".", "..") else folder


def read_games(path: Path) -> tuple[list[Game], ET.Element | None]:
    """
    Jogos e cabeçalho de um DAT XML.

    Raises:
        ET.ParseError: o arquivo não é XML válido.
    """
    raw = path.read_bytes().lstrip(b"\xef\xbb\xbf").replace(b"\r\n", b"\n")
    root = ET.fromstring(raw)  # noqa: S314 — XML local; o expat não resolve entidades externas (Python >= 3.7.1)
    return [Game(m, path.stem) for m in root if m.tag in GAME_TAGS], root.find("header")


def write_dat(path: Path, machines: Iterable[ET.Element], header: ET.Element | None) -> None:
    """Grava um DAT com estes jogos."""
    root = ET.Element("datafile")
    if header is not None:
        root.append(header)
    root.extend(machines)
    tree = ET.ElementTree(root)
    ET.indent(tree, space="\t")
    tree.write(path, encoding="utf-8", xml_declaration=True)


def blacklisted(game: Game, words: Sequence[str]) -> bool:
    """O título tem uma palavra proibida (`roms.blacklist`)? BIOS nunca é barrada."""
    title = game.description.lower()
    return not game.is_bios and any(w.lower() in title for w in words)


def region_rank(description: str, order: Sequence[str]) -> int:
    """Posição da região do título na preferência (menor = melhor); fora dela, o fim."""
    labels = " ".join(re.findall(r"\(([^)]*)\)", description)).lower()
    for i, code in enumerate(order):
        words = _REGION_WORDS.get(code, (code.lower(),))
        if any(re.search(rf"\b{re.escape(w)}\b", labels) for w in words):
            return i
    return len(order)


def choose_one_per_family(
    games: Sequence[Game], owned: Collection[Game], regions: Sequence[str]
) -> tuple[list[Game], dict[Game, Game]]:
    """
    Um jogo por família: o principal se o usuário o tem; senão, o melhor clone que ele tem.

    Devolve (os que ficam, clone deixado de fora → jogo que ficou no lugar). Entre
    clones: os oficiais antes de hack e bootleg, depois a região, depois a ordem do DAT.
    """
    in_dat = {(g.dat, g.name): g for g in reversed(games)}
    anywhere = {g.name: g for g in reversed(games)}
    families: dict[Game | str, list[Game]] = {}
    for g in games:
        # O step 1 divide por driver: o principal pode estar em outro DAT.
        parent = in_dat.get((g.dat, g.parent)) or anywhere.get(g.parent) if g.parent else g
        families.setdefault(parent or g.parent, []).append(g)

    kept: set[Game] = set()
    replaced: dict[Game, Game] = {}
    for head, members in families.items():
        have = [g for g in members if g in owned]
        if isinstance(head, Game) and (head in owned or not have):
            best = head
        else:
            best = min(
                have or members,
                key=lambda g: (g.unofficial, region_rank(g.description, regions)),
            )
        kept.add(best)
        replaced.update({g: best for g in members if g is not best})
    return [g for g in games if g in kept], replaced


def bios_of(game: Game, by_name: Mapping[str, Game]) -> Game | None:
    """A BIOS de que o jogo precisa, seguindo `romof` (clone → principal → BIOS)."""
    seen: set[str] = set()
    current: Game | None = game
    while current is not None and current.name not in seen:
        seen.add(current.name)
        current = by_name.get(current.element.get("romof") or "")
        if current is not None and current.is_bios:
            return current
    return None


def for_igir(game: Game, bios: Game | None, *, alone: bool) -> ET.Element:
    """
    O jogo como o igir deve procurá-lo.

    Sem as ROMs da BIOS, que ficam no zip dela: o DAT do MAME as lista em cada jogo, e o
    igir recusaria o zip que não as repete. Sem as que ninguém tem (`nodump`, nunca
    extraídas da placa): por falta delas ele recusaria um zip completo. `alone`: sem a ligação com o principal, para
    ele exigir o conjunto completo (é o que faz o clone abrir sozinho).
    """
    drop = {"cloneof", "romof"} if alone else set()
    out = ET.Element(
        game.element.tag, {k: v for k, v in game.element.attrib.items() if k not in drop}
    )
    shared = {r.get("name") for r in bios.element.findall("rom")} if bios is not None else set()
    out.extend(
        c
        for c in game.element
        if c.tag != "rom"
        or (c.get("merge") not in shared and any(c.get(h) for h in ("crc", "sha1", "md5")))
    )
    return out


@dataclass(frozen=True)
class ReportRow:
    """Uma linha do relatório do igir (`igir report`)."""

    dat: str
    game: str
    status: str  # FOUND | MISSING | UNUSED | DUPLICATE | IGNORED…
    files: tuple[Path, ...]

    @property
    def complete(self) -> bool:
        """Achado, e num zip só: o igir copia zips inteiros, não junta pedaços de vários."""
        archives = sum(f.suffix.lower() in _ARCHIVES for f in self.files)
        return self.status == "FOUND" and bool(self.files) and archives <= 1


def read_report(path: Path) -> list[ReportRow]:
    """Lê o CSV do igir."""
    with path.open(encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return [
            ReportRow(
                row["DAT Name"],
                row["Game Name"],
                row["Status"],
                tuple(Path(f) for f in row["ROM Files"].split("|") if f),
            )
            for row in csv.DictReader(fh)
        ]
