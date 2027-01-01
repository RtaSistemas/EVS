"""
Which games of the DAT go to the library (steps dat_split and rom_manager, D30).

igir has `--single` (one game for each family), but it selects the parent game also when the user
has only the clone, and then it copies neither of them. The selection is made here, from what igir
recognized in the folder of ROMs.
"""

from __future__ import annotations

import csv
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core.dat_manager import resolve_driver
from emupipeline.core.dat_parser import GAME_TAGS, NO_GAMES, DatParseError, why_not_a_dat

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence

# Code of the region (as in igir) → how it is shown in the titles: "(US 911003)".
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
_UNUSED = frozenset(
    [
        "adjuster",
        "chip",
        "condition",
        "configuration",
        "control",
        "device",
        "dipswitch",
        "display",
        "driver",
        "feature",
        "input",
        "port",
        "ramoption",
        "slot",
        "softwarelist",
        "sound",
        "video",
    ]
)
_UNOFFICIAL = re.compile(r"\b(hack|bootleg|homebrew)\b", re.IGNORECASE)
_ARCHIVES = (".zip", ".7z", ".rar")


@dataclass(frozen=True, eq=False)
class Game:
    """A game of a DAT, with its XML element."""

    element: ET.Element
    dat: str  # name of the DAT file, without the extension

    @property
    def name(self) -> str:
        return self.element.get("name", "")

    @property
    def description(self) -> str:
        return self.element.findtext("description") or ""

    @property
    def parent(self) -> str:
        """Name of the parent game; empty if this is not a clone."""
        return self.element.get("cloneof") or ""

    @property
    def is_bios(self) -> bool:
        return self.element.get("isbios", "no") == "yes"

    @property
    def unofficial(self) -> bool:
        """Hack, bootleg, or homebrew, from the comment of the DAT or from the title."""
        text = f"{self.element.findtext('comment') or ''} {self.description}"
        return _UNOFFICIAL.search(text) is not None

    def driver(self) -> str:
        """Folder of the game: the driver, or the name of the DAT when it does not tell the driver."""
        source = self.element.get("sourcefile")
        folder = resolve_driver(source) if source else self.dat
        return "misc" if folder in (".", "..") else folder


def read_games(path: Path) -> tuple[list[Game], ET.Element | None]:
    """
    Games and header of an XML DAT.

    Raises:
        DatParseError: the file is not an XML DAT, or it has no game.
    """
    stream = DatStream(path)
    games: list[Game] = []
    for game in stream:
        # Only in MAME, and 9/10 of its size: nothing here or in igir uses it.
        for child in [c for c in game.element if c.tag in _UNUSED]:
            game.element.remove(child)
        games.append(game)
    return games, stream.header


class DatStream:
    """
    The games of an XML DAT, one at a time; `header` is valid after the first one.

    The XML of MAME has hundreds of MB: fully in memory, it used more than 2 GB. Each element is
    discarded when the next one is requested.

    Raises (during the loop):
        DatParseError: the file is not an XML DAT, or it has no game.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self.header: ET.Element | None = None

    def __iter__(self) -> Iterator[Game]:
        depth = found = 0
        root: ET.Element | None = None
        try:
            with self._path.open("rb") as fh:
                for event, elem in ET.iterparse(fh, events=("start", "end")):  # noqa: S314 — local XML; expat does not resolve external entities (Python >= 3.7.1)
                    if event == "start":
                        root = elem if root is None else root
                        depth += 1
                        continue
                    depth -= 1
                    if depth != 1 or root is None:
                        continue
                    if elem.tag == "header" and self.header is None:
                        self.header = elem
                    elif elem.tag in GAME_TAGS:
                        found += 1
                        yield Game(elem, self._path.stem)
                    root.clear()
        except ET.ParseError as exc:
            raise DatParseError(why_not_a_dat(self._path, exc)) from exc
        if not found:
            raise DatParseError(why_not_a_dat(self._path, NO_GAMES))


class DatWriter:
    """
    Write more than one DAT at the same time, game by game, with the same text as `write_dat`.

    It does not keep the files open: MAME has more drivers than the number of files that the system
    permits.
    """

    _FLUSH = 1 << 18

    def __init__(self, place: Callable[[str], Path]) -> None:
        """`place`: where to write the DAT of each name."""
        self._place = place
        self._paths: dict[str, Path] = {}
        self._pending: dict[str, list[str]] = {}
        self._size: dict[str, int] = {}

    def add(self, name: str, element: ET.Element, header: ET.Element | None) -> None:
        """Add a game to the DAT `name` (`header`: the header, for the first one)."""
        if name not in self._paths:
            self._paths[name] = self._place(name)
            self._pending[name] = ["<?xml version='1.0' encoding='utf-8'?>\n<datafile>\n"]
            self._size[name] = 0
            if header is not None:
                self._pending[name].append(_indented(header))
        text = _indented(element)
        self._pending[name].append(text)
        self._size[name] += len(text)
        if self._size[name] >= self._FLUSH:
            self._flush(name)

    def close(self) -> None:
        """Close all the DATs."""
        for name in self._paths:
            self._pending[name].append("</datafile>")
            self._flush(name)

    def _flush(self, name: str) -> None:
        with self._paths[name].open("a", encoding="utf-8", newline="\n") as fh:
            fh.writelines(self._pending[name])
        self._pending[name], self._size[name] = [], 0


def _indented(element: ET.Element) -> str:
    """The element as a child of the root, with the indent of `write_dat`."""
    ET.indent(element, space="\t", level=1)
    element.tail = "\n"
    return "\t" + ET.tostring(element, encoding="unicode")


def write_dat(path: Path, machines: Iterable[ET.Element], header: ET.Element | None) -> None:
    """Write a DAT with these games."""
    root = ET.Element("datafile")
    if header is not None:
        root.append(header)
    root.extend(machines)
    tree = ET.ElementTree(root)
    ET.indent(tree, space="\t")
    tree.write(path, encoding="utf-8", xml_declaration=True)


def blacklisted(game: Game, words: Sequence[str]) -> bool:
    """
    Does the title have a forbidden word (`roms.blacklist`)? A BIOS is never left out.

    The start of a word is sufficient: "hack" leaves out "(Hack)" and "Hacks", not "Shackled".
    """
    return not game.is_bios and any(
        re.search(rf"(?<!\w){re.escape(w)}", game.description, re.IGNORECASE) for w in words
    )


def region_rank(description: str, order: Sequence[str]) -> int:
    """Position of the region of the title in the preference (lowest = best); if not in it, the end."""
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
    One game for each family: the parent if the user has it; if not, the best clone that the user
    has.

    Return (the ones that stay, clone left out → game that stays in its place). Between clones: the
    official ones before hacks and bootlegs, then the region, then the sequence of the DAT.
    """
    in_dat = {(g.dat, g.name): g for g in reversed(games)}
    anywhere = {g.name: g for g in reversed(games)}
    families: dict[Game | str, list[Game]] = {}
    for g in games:
        # The step dat_split divides by driver: the parent can be in a different DAT.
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
    """The BIOS that the game needs, along `romof` (clone → parent → BIOS)."""
    seen: set[str] = set()
    current: Game | None = game
    while current is not None and current.name not in seen:
        seen.add(current.name)
        current = by_name.get(current.element.get("romof") or "")
        if current is not None and current.is_bios:
            return current
    return None


def named_crcs(game: Game) -> set[tuple[str, str]]:
    """Name and CRC32 (8 digits, lowercase) of each ROM of the game in the DAT."""
    return {
        (r.get("name", ""), r.get("crc", "").lower().zfill(8))
        for r in game.element.findall("rom")
        if r.get("crc")
    }


def crcs_of(game: Game) -> set[str]:
    """Only the CRC32 values (see `named_crcs`)."""
    return {crc for _, crc in named_crcs(game)}


def disks_of(game: Game) -> list[str]:
    """Disks (CHD) that the game needs, without the ones that nobody dumped."""
    return [d.get("name", "") for d in game.element.findall("disk") if d.get("sha1")]


def needed_crcs(game: Game, by_name: Mapping[str, Game], *, split: bool = False) -> set[str]:
    """What the zip of this game must have: without the BIOS and, with `split`, without the parent
    ROMs."""
    bios = bios_of(game, by_name)
    need = crcs_of(Game(for_igir(game, bios, alone=False), game.dat))
    parent = by_name.get(game.parent or "") if split else None
    return need - crcs_of(parent) if parent is not None else need


def for_igir(game: Game, bios: Game | None, *, alone: bool) -> ET.Element:
    """
    The game as igir must search for it.

    Without the ROMs of the BIOS, which are in the zip of the BIOS: the DAT of MAME lists them in
    each game, and igir would refuse a zip that does not repeat them. Without the ones that nobody
    has (`nodump`, never read from the board): igir would refuse a complete zip without them.
    `alone`: without the connection to the parent, thus igir needs the complete set (and the clone
    starts alone).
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
    """A line of the report of igir (`igir report`)."""

    dat: str
    game: str
    status: str  # FOUND | MISSING | UNUSED | DUPLICATE | IGNORED…
    files: tuple[Path, ...]

    @property
    def complete(self) -> bool:
        """Found, and in one zip only: igir copies full zips, it does not join parts of more than
        one."""
        archives = sum(f.suffix.lower() in _ARCHIVES for f in self.files)
        return self.status == "FOUND" and bool(self.files) and archives <= 1


def read_report(path: Path) -> list[ReportRow]:
    """Read the CSV of igir."""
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
