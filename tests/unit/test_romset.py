"""core.romset: which games of the DAT go to the library (D30)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from emupipeline.core import romset
from emupipeline.core.romset import Game, ReportRow


def _game(name: str, title: str = "", dat: str = "d", body: str = "", **attrs: str) -> Game:
    el = ET.fromstring(f"<game><description>{title}</description>{body}</game>")  # noqa: S314 — XML of the test
    el.attrib.update({"name": name, **attrs})
    return Game(el, dat)


class TestRegion:
    @pytest.mark.parametrize(
        ("title", "order", "rank"),
        [
            ("SF II (US 911003)", ["WORLD", "USA"], 1),
            ("Robusta (World)", ["USA", "WORLD"], 1),  # "us" only as a word
            ("World Heroes (Japan)", ["WORLD", "JPN"], 1),  # only in the parentheses
            ("Puck (Hong Kong)", ["HK"], 0),
            ("Game (Xyz)", ["XYZ"], 0),  # code that is not in the table
            ("Game", ["WORLD"], 1),
        ],
    )
    def test_rank(self, title: str, order: list[str], rank: int) -> None:
        assert romset.region_rank(title, order) == rank


class TestFamilies:
    def test_parent_in_another_dat(self) -> None:
        """The step dat_split divides by driver, and the parent can be of a different one."""
        parent, clone = _game("p", dat="a"), _game("c", dat="b", cloneof="p")
        kept, replaced = romset.choose_one_per_family([parent, clone], {parent, clone}, [])
        assert kept == [parent] and replaced == {clone: parent}

    def test_same_name_in_two_dats_are_two_games(self) -> None:
        a, b = _game("tetris", dat="gb"), _game("tetris", dat="nes")
        clone = _game("t2", dat="nes", cloneof="tetris")
        kept, replaced = romset.choose_one_per_family([a, b, clone], {a, clone}, [])
        assert kept == [a, clone] and replaced == {b: clone}

    def test_parent_not_in_any_dat(self) -> None:
        c1, c2 = _game("c1", cloneof="p"), _game("c2", cloneof="p")
        assert romset.choose_one_per_family([c1, c2], {c2}, [])[0] == [c2]
        assert romset.choose_one_per_family([c1, c2], set(), [])[0] == [c1]

    def test_nobody_owned_keeps_the_parent(self) -> None:
        parent, clone = _game("p"), _game("c", cloneof="p")
        assert romset.choose_one_per_family([clone, parent], set(), [])[0] == [parent]


class TestBios:
    def test_followed_through_the_parent(self) -> None:
        bios = _game("neogeo", isbios="yes")
        parent = _game("kof", romof="neogeo")
        names = {g.name: g for g in (bios, parent)}
        assert romset.bios_of(_game("kofa", romof="kof"), names) is bios
        assert romset.bios_of(bios, names) is None
        assert romset.bios_of(_game("x"), names) is None

    def test_a_loop_in_the_dat_ends(self) -> None:
        a, b = _game("a", romof="b"), _game("b", romof="a")
        assert romset.bios_of(a, {"a": a, "b": b}) is None

    @pytest.mark.parametrize("alone", [True, False])
    def test_bios_roms_leave_the_game(self, alone: bool) -> None:
        bios = _game("neogeo", body='<rom name="sp1" crc="1"/>', isbios="yes")
        body = '<rom name="sp1" merge="sp1" crc="1"/><rom name="k" crc="2"/>'
        body += '<rom name="s" merge="s" crc="3"/>'
        out = romset.for_igir(_game("k", body=body, romof="kof", cloneof="kof"), bios, alone=alone)
        assert [r.get("name") for r in out.findall("rom")] == ["k", "s"]
        assert ("cloneof" in out.attrib, "romof" in out.attrib) == (not alone, not alone)

    def test_roms_nobody_has_are_not_asked_for(self) -> None:
        """nodump: 6% of the games of FBNeo have one, and igir refused the complete zip."""
        body = '<rom name="a" crc="1"/><rom name="b" size="9" status="nodump"/>'
        body += '<rom name="c" sha1="2"/><rom name="d" md5="3"/><rom name="e" size="9"/><disk/>'
        out = romset.for_igir(_game("g", body=body), None, alone=True)
        assert [c.get("name") for c in out] == [None, "a", "c", "d", None]


class TestSmall:
    def test_blacklist_never_takes_the_bios(self) -> None:
        assert romset.blacklisted(_game("a", "Super MAHJONG"), ["Mahjong"])
        assert not romset.blacklisted(_game("a", "Mahjong", isbios="yes"), ["mahjong"])
        assert not romset.blacklisted(_game("a", "Other"), ["mahjong"])

    @pytest.mark.parametrize(
        ("source", "folder"),
        [("capcom/d.cpp", "capcom"), ("", "d"), ("../x.cpp", "misc"), ("./x.cpp", "misc")],
    )
    def test_folder_never_leaves_the_library(self, source: str, folder: str) -> None:
        assert _game("a", sourcefile=source).driver() == folder

    @pytest.mark.parametrize(
        ("status", "files", "complete"),
        [
            ("FOUND", ("a.zip",), True),
            ("FOUND", ("a.zip", "b.7z"), False),
            ("FOUND", ("a.zip", "a.chd"), True),
            ("MISSING", (), False),
            ("FOUND", (), False),  # game with no dumped ROM
        ],
    )
    def test_complete(self, status: str, files: tuple[str, ...], complete: bool) -> None:
        assert ReportRow("d", "g", status, tuple(map(Path, files))).complete is complete
