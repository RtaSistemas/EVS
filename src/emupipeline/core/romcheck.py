"""
Uma pasta de ROMs confrontada com o DAT, pelo conteúdo (step validate_roms).

O nome do zip não prova nada: um zip com o nome certo pode estar estragado, incompleto ou
ser de outra versão, e uma ROM boa pode ter outro nome. Aqui cada zip é comparado pelos
CRCs do que há dentro dele. Nada é gravado nem copiado.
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
_SHOWN = 5  # ROMs que faltam citadas por jogo


@dataclass(frozen=True)
class Found:
    """O que um arquivo da pasta é."""

    path: Path
    status: str
    game: Game | None = None
    detail: str = ""


@dataclass
class Check:
    """O resultado: um `Found` por arquivo, e os jogos do DAT que não apareceram."""

    files: list[Found] = field(default_factory=list)
    have: set[Game] = field(default_factory=set)  # jogos que abrem
    missing: list[Game] = field(default_factory=list)
    bios_missing: dict[str, int] = field(default_factory=dict)  # BIOS → jogos que precisam dela


class _Dat:
    """O DAT com os índices que a comparação usa."""

    def __init__(self, games: Iterable[Game]) -> None:
        self.by_name: dict[str, Game] = {}
        for g in games:
            self.by_name.setdefault(g.name, g)
        self.by_stem = {name.lower(): g for name, g in self.by_name.items()}
        self.needs = {g: romset.needed_crcs(g, self.by_name) for g in self.by_name.values()}
        self.users: dict[str, list[Game]] = defaultdict(list)  # CRC → jogos que o usam
        for g, need in self.needs.items():
            for crc in need:
                self.users[crc].append(g)

    def whole_in(self, inside: Collection[str]) -> list[Game]:
        """Jogos inteiros dentro deste zip, do maior para o menor."""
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
    Compara os zips com o DAT.

    `bad`: os que não abrem inteiros, com o motivo (`archives.problems`). `disks`: nomes dos
    CHDs da pasta, em minúsculas e sem extensão (o conteúdo deles não é lido).
    """
    dat = _Dat(games)
    result = Check()
    contents: dict[Path, frozenset[tuple[str, str]]] = {}
    rest: list[Path] = []
    # Primeiro quem tem o nome do jogo: a cópia com outro nome é que é a repetida.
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


def _accept(  # noqa: PLR0913 — o que se sabe do arquivo
    result: Check,
    dat: _Dat,
    path: Path,
    game: Game,
    inside: frozenset[tuple[str, str]],
    status: str,
    disks: Collection[str],
) -> None:
    """O zip tem tudo do jogo: falta ver o disco (CHD) e os nomes dentro dele."""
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


def _other(  # noqa: PLR0913 — o que se sabe do arquivo
    result: Check,
    dat: _Dat,
    path: Path,
    contents: Mapping[Path, frozenset[tuple[str, str]]],
    by_game: Mapping[str, Path],
    disks: Collection[str],
) -> None:
    """Um zip que não é o jogo inteiro do nome dele: o que é, então?"""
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
        # Um zip que traz as próprias ROMs da BIOS abre sem ela.
        own = {crc for _, crc in contents.get(found.path, ())}
        from_bios = romset.crcs_of(found.game) & romset.crcs_of(bios)
        if not from_bios or not from_bios <= own:
            result.bios_missing[bios.name] = result.bios_missing.get(bios.name, 0) + 1
