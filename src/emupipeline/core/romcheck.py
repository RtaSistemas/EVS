"""
A folder of ROMs compared with the DAT, by the contents (step validate_roms).

The name of the zip proves nothing. A zip with the correct name can be damaged, incomplete, or from
a different version, and a good ROM can have a different name. Here each zip is compared by the CRCs
of its contents. Nothing is written or copied.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from emupipeline.core import archives, romset

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping
    from pathlib import Path

    from emupipeline.core.romset import Game

GOOD = frozenset({"rom_ok", "rom_renamed", "rom_split", "rom_inner_names", "rom_unchecked"})
_SHOWN = 5  # missing ROMs named for each game


@dataclass(frozen=True)
class Found:
    """What a file of the folder is."""

    path: Path
    status: str
    game: Game | None = None
    detail: str = ""


@dataclass
class Check:
    """The result: one `Found` for each file, and the games of the DAT that were not found."""

    files: list[Found] = field(default_factory=list)
    have: set[Game] = field(default_factory=set)  # games that start
    missing: list[Game] = field(default_factory=list)
    bios_missing: dict[str, int] = field(default_factory=dict)  # BIOS → games that need it


class _Dat:
    """The DAT with the indexes that the comparison uses."""

    def __init__(self, games: Iterable[Game]) -> None:
        self.by_name: dict[str, Game] = {}
        for g in games:
            self.by_name.setdefault(g.name, g)
        self.by_stem = {name.lower(): g for name, g in self.by_name.items()}
        self.needs = {g: romset.needed_crcs(g, self.by_name) for g in self.by_name.values()}
        self.users: dict[str, list[Game]] = defaultdict(list)  # CRC → games that use it
        for g, need in self.needs.items():
            for crc in need:
                self.users[crc].append(g)

    def whole_in(self, inside: Collection[str]) -> list[Game]:
        """Complete games in this zip, from the largest to the smallest."""
        near = {g for crc in inside for g in self.users.get(crc, ())}
        whole = [g for g in near if self.needs[g] <= set(inside)]
        return sorted(whole, key=lambda g: (-len(self.needs[g]), bool(g.parent), g.name))


def compare(
    files: Iterable[Path],
    games: Iterable[Game],
    *,
    bad: Mapping[Path, str],
    disks: Collection[str] = (),
) -> Check:
    """
    Compare the zips with the DAT.

    `bad`: the ones that are not fully readable, with the reason (`archives.problems`). `disks`:
    names of the CHDs of the folder, in lowercase and without the extension (their contents are not
    read).
    """
    dat = _Dat(games)
    result = Check()
    contents: dict[Path, frozenset[tuple[str, str]]] = {}
    rest: list[Path] = []
    # First the one with the name of the game: the copy with a different name is the repeated one.
    for path in sorted(files):
        game = dat.by_stem.get(path.stem.lower())
        if path in bad:
            result.files.append(Found(path, "rom_corrupt", game, bad[path]))
            continue
        inside = archives.entries(path)
        if inside is None:
            status = "rom_unchecked" if game else "rom_not_in_dat"
            result.files.append(Found(path, status, game))
            if game:
                result.have.add(game)
            continue
        contents[path] = inside
        crcs = {crc for _, crc in inside}
        if game is not None and dat.needs[game] <= crcs:
            _accept(result, dat, path, game, inside, "rom_ok", disks)
        else:
            rest.append(path)
    by_game = {path.stem.lower(): path for path in contents}
    for path in rest:
        _other(result, dat, path, contents, by_game, disks)
    for g in dat.by_name.values():
        if g not in result.have:
            result.missing.append(g)
    _missing_bios(result, dat, contents)
    result.files.sort(key=lambda f: f.path)
    return result


def _accept(  # noqa: PLR0913 — what is known about the file
    result: Check,
    dat: _Dat,
    path: Path,
    game: Game,
    inside: frozenset[tuple[str, str]],
    status: str,
    disks: Collection[str],
) -> None:
    """The zip has all of the game: what is left is the disk (CHD) and the names in it."""
    lost = [d for d in romset.disks_of(game) if d.lower() not in disks]
    if lost:
        detail = f"the CHD is missing: {', '.join(lost)}"
        result.files.append(Found(path, "rom_no_disk", game, detail))
        return
    need = dat.needs[game]
    names = {(n, c) for n, c in romset.named_crcs(game) if c in need}
    if status == "rom_ok" and not names <= inside:
        status = "rom_inner_names"
    result.have.add(game)
    result.files.append(Found(path, status, game))


def _other(  # noqa: PLR0913 — what is known about the file
    result: Check,
    dat: _Dat,
    path: Path,
    contents: Mapping[Path, frozenset[tuple[str, str]]],
    by_game: Mapping[str, Path],
    disks: Collection[str],
) -> None:
    """A zip that is not the complete game of its name: what is it, then?"""
    crcs = {crc for _, crc in contents[path]}
    game = dat.by_stem.get(path.stem.lower())
    whole = dat.whole_in(crcs)
    new = next((g for g in whole if g not in result.have), None)
    if new is not None:
        _accept(result, dat, path, new, contents[path], "rom_renamed", disks)
        return
    if game is not None:
        lost = dat.needs[game] - crcs
        parent = by_game.get(game.parent.lower()) if game.parent else None
        if parent is not None and lost <= {crc for _, crc in contents[parent]}:
            _accept(result, dat, path, game, contents[path], "rom_split", disks)
            return
        names = sorted({n for n, c in romset.named_crcs(game) if c in lost})
        more = "…" if len(names) > _SHOWN else ""
        detail = (
            f"{len(lost)} of {len(dat.needs[game])} are missing: {', '.join(names[:_SHOWN])}{more}"
        )
        result.files.append(Found(path, "rom_incomplete", game, detail))
    elif whole:
        result.files.append(Found(path, "rom_duplicate", whole[0], f"same as {whole[0].name}"))
    elif crcs & dat.users.keys():
        owner = dat.users[sorted(crcs & dat.users.keys())[0]][0]
        result.files.append(Found(path, "rom_piece", None, f"part of {owner.name}"))
    else:
        result.files.append(Found(path, "rom_not_in_dat"))


def _missing_bios(
    result: Check, dat: _Dat, contents: Mapping[Path, frozenset[tuple[str, str]]]
) -> None:
    for found in result.files:
        if found.game is None or found.game not in result.have:
            continue
        bios = romset.bios_of(found.game, dat.by_name)
        if bios is None or bios in result.have:
            continue
        # A zip that contains the ROMs of the BIOS starts without the BIOS.
        own = {crc for _, crc in contents.get(found.path, ())}
        from_bios = romset.crcs_of(found.game) & romset.crcs_of(bios)
        if not from_bios or not from_bios <= own:
            result.bios_missing[bios.name] = result.bios_missing.get(bios.name, 0) + 1
