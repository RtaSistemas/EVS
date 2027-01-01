"""Tests for emupipeline.catalog.diff (what is missing on each device)."""

from __future__ import annotations

import csv
import logging
import os
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from emupipeline.catalog import cli as catalog_cli
from emupipeline.catalog import scanner as scanner_mod
from emupipeline.catalog.db import CatalogError, connect
from emupipeline.catalog.diff import compare
from emupipeline.catalog.identify import QUICK_SPAN
from emupipeline.catalog.scanner import Scanner, ScanOptions
from emupipeline.catalog.volume import VolumeInfo

from .conftest import make_chd, make_zip

if TYPE_CHECKING:
    from pathlib import Path

LOG = logging.getLogger("test-catalog")


def _put(root: Path, files: dict[str, bytes]) -> Path:
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


def _scan(conn: Any, root: Path, device: str, **options: Any) -> None:
    with patch.object(scanner_mod, "volume_info", return_value=VolumeInfo(None, None, None, None)):
        Scanner(conn, ScanOptions(device=device, root=root, **options), LOG).run()


def _paths(games: list[Any]) -> list[str]:
    return [g.relpath for g in games]


@pytest.fixture
def pc(tmp_path: Path) -> Path:
    return tmp_path / "pc"


@pytest.fixture
def deck(tmp_path: Path) -> Path:
    return tmp_path / "deck"


class TestCompare:
    def test_missing_on_each_side(self, conn: Any, pc: Path, deck: Path) -> None:
        _scan(conn, _put(pc, {"snes/A.sfc": b"aa", "snes/B.sfc": b"bb"}), "pc")
        _scan(conn, _put(deck, {"snes/A.sfc": b"aa", "gb/C.gb": b"cc"}), "deck")
        diff = compare(conn, "pc", "deck")
        assert _paths(diff.only_left) == ["snes/B.sfc"]
        assert _paths(diff.only_right) == ["gb/C.gb"]
        assert diff.same == {"snes": 1}
        assert diff.moved == [] and diff.versions == []

    def test_the_same_content_with_another_name_is_not_missing(
        self, conn: Any, pc: Path, deck: Path
    ) -> None:
        _scan(conn, _put(pc, {"snes/A (USA).sfc": b"aa"}), "pc")
        _scan(conn, _put(deck, {"snes/game a.sfc": b"aa"}), "deck")
        diff = compare(conn, "pc", "deck")
        assert diff.only_left == [] and diff.only_right == []
        assert [(a.relpath, b.relpath) for a, b in diff.moved] == [
            ("snes/A (USA).sfc", "snes/game a.sfc")
        ]

    def test_folder_names_of_the_same_system_match(self, conn: Any, pc: Path, deck: Path) -> None:
        _scan(conn, _put(pc, {"genesis/S.md": b"ss"}), "pc")
        _scan(conn, _put(deck, {"megadrive/S.md": b"ss"}), "deck")
        diff = compare(conn, "pc", "deck")
        assert diff.same == {"megadrive": 1} and diff.moved == []

    def test_a_zip_equals_its_loose_rom(self, conn: Any, pc: Path, deck: Path) -> None:
        make_zip(pc / "gb" / "T.zip", {"T.gb": b"tetris"})
        _scan(conn, pc, "pc")
        _scan(conn, _put(deck, {"gb/T.gb": b"tetris"}), "deck")
        assert compare(conn, "pc", "deck").same == {"gb": 1}

    def test_a_zip_with_only_part_of_the_files_is_another_version(
        self, conn: Any, pc: Path, deck: Path
    ) -> None:
        make_zip(pc / "fbneo" / "sf2.zip", {"a": b"1", "b": b"2"})
        make_zip(deck / "fbneo" / "sf2.zip", {"a": b"1"})
        _scan(conn, pc, "pc")
        _scan(conn, deck, "deck")
        diff = compare(conn, "pc", "deck")
        assert len(diff.versions) == 1 and diff.same == {}

    def test_iso_and_chd_of_the_same_name_are_the_same_game(
        self, conn: Any, pc: Path, deck: Path
    ) -> None:
        """The PC has the .iso and the other device the .chd: a different format, not "missing"."""
        _scan(conn, _put(pc, {"psx/Game.iso": b"iso"}), "pc")
        make_chd(deck / "psx" / "Game.chd")
        _scan(conn, deck, "deck")
        diff = compare(conn, "pc", "deck")
        assert [(a.relpath, b.relpath) for a, b in diff.versions] == [
            ("psx/Game.iso", "psx/Game.chd")
        ]
        assert diff.only_left == [] and diff.only_right == []

    def test_the_same_name_in_another_system_is_missing(
        self, conn: Any, pc: Path, deck: Path
    ) -> None:
        _scan(conn, _put(pc, {"snes/Aladdin.zip": b"nintendo"}), "pc")
        _scan(conn, _put(deck, {"genesis/Aladdin.zip": b"sega"}), "deck")
        diff = compare(conn, "pc", "deck")
        assert _paths(diff.only_left) == ["snes/Aladdin.zip"]
        assert _paths(diff.only_right) == ["genesis/Aladdin.zip"]

    def test_tracks_count_once_with_their_cue(self, conn: Any, pc: Path, deck: Path) -> None:
        cue = b'FILE "G (Track 1).bin" BINARY\nFILE "G (Track 2).bin" BINARY\n'
        _put(
            pc,
            {"psx/G.cue": cue, "psx/G (Track 1).bin": b"1" * 10, "psx/G (Track 2).bin": b"22"},
        )
        _scan(conn, pc, "pc")
        _scan(conn, _put(deck, {"snes/x.sfc": b"x"}), "deck")
        (game,) = compare(conn, "pc", "deck").only_left
        assert game.relpath == "psx/G.cue"
        assert game.bytes == len(cue) + 12  # what must be copied: the CUE and the tracks

    def test_a_cue_with_other_text_but_the_same_tracks_is_equal(
        self, conn: Any, pc: Path, deck: Path
    ) -> None:
        cue = b'FILE "G.bin" BINARY\n'
        _scan(conn, _put(pc, {"psx/G.cue": cue, "psx/G.bin": b"track"}), "pc")
        _scan(conn, _put(deck, {"psx/G.cue": cue + b"REM x\n", "psx/G.bin": b"track"}), "deck")
        assert compare(conn, "pc", "deck").same == {"psx": 1}

    def test_playlists_are_not_games(self, conn: Any, pc: Path, deck: Path) -> None:
        """The .m3u list is not a game; its discs are compared one by one."""
        make_chd(pc / "psx" / "G (Disc 1).chd")
        make_chd(pc / "psx" / "G (Disc 2).chd", digest="a" * 40)
        _put(pc, {"psx/G.m3u": b"G (Disc 1).chd\nG (Disc 2).chd\n"})
        make_chd(deck / "psx" / "G (Disc 1).chd")
        _scan(conn, pc, "pc")
        _scan(conn, deck, "deck")
        diff = compare(conn, "pc", "deck")
        assert _paths(diff.only_left) == ["psx/G (Disc 2).chd"]
        assert diff.same == {"psx": 1}

    def test_big_files_compare_by_the_quick_fingerprint(
        self, conn: Any, pc: Path, deck: Path
    ) -> None:
        _scan(conn, _put(pc, {"gc/Z.rvz": b"zelda", "gc/M.rvz": b"mario"}), "pc")
        _scan(conn, _put(deck, {"gc/zelda.rvz": b"zelda"}), "deck")
        diff = compare(conn, "pc", "deck")
        assert _paths(diff.only_left) == ["gc/M.rvz"]
        assert len(diff.moved) == 1

    def test_empty_files_only_match_by_name(self, conn: Any, pc: Path, deck: Path) -> None:
        """Two empty files have the same hash, but they are not the same game."""
        _scan(conn, _put(pc, {"ports/A.sh": b""}), "pc")
        _scan(conn, _put(deck, {"ports/B.sh": b""}), "deck")
        diff = compare(conn, "pc", "deck")
        assert _paths(diff.only_left) == ["ports/A.sh"]
        assert _paths(diff.only_right) == ["ports/B.sh"]

    @pytest.mark.parametrize("full_first", [True, False])
    def test_a_full_scan_compares_with_a_quick_one(
        self, conn: Any, pc: Path, deck: Path, full_first: bool
    ) -> None:
        same, other = b"z" * (2 * QUICK_SPAN + 9), b"y" * (2 * QUICK_SPAN + 9)
        _scan(conn, _put(pc, {"gc/Z.rvz": same, "gc/M.rvz": same}), "pc", force_full=full_first)
        files = {"gc/Z.rvz": same, "gc/M.rvz": other}
        _scan(conn, _put(deck, files), "deck", force_full=not full_first)
        diff = compare(conn, "pc", "deck")
        assert diff.same == {"gc": 1} and diff.unknown == [] and diff.only_right == []
        assert [a.relpath for a, _ in diff.versions] == [] and len(diff.moved) == 1

    def test_two_full_hashes_beat_an_equal_fingerprint(
        self, conn: Any, pc: Path, deck: Path
    ) -> None:
        """The quick fingerprint does not see the middle of the file; with the two hashes, the hash
        decides."""
        edge = b"e" * QUICK_SPAN
        _scan(conn, _put(pc, {"gc/Z.rvz": edge + b"1" + edge}), "pc", force_full=True)
        _scan(conn, _put(deck, {"gc/Z.rvz": edge + b"2" + edge}), "deck", force_full=True)
        diff = compare(conn, "pc", "deck")
        assert len(diff.versions) == 1 and diff.same == {}

    def test_a_full_hash_without_the_fingerprint_is_not_called_another_version(
        self, conn: Any, pc: Path, deck: Path
    ) -> None:
        """Old catalog: the full scan did not keep the quick fingerprint."""
        data = b"z" * (2 * QUICK_SPAN + 9)
        _scan(conn, _put(pc, {"gc/Z.rvz": data, "gc/T.rvz": data + b"+"}), "pc", force_full=True)
        conn.execute("UPDATE file SET fingerprint = NULL")
        _scan(conn, _put(deck, {"gc/Z.rvz": data, "gc/T.rvz": data}), "deck")
        diff = compare(conn, "pc", "deck")
        assert [a.relpath for a, _ in diff.unknown] == ["gc/Z.rvz"]
        assert [a.relpath for a, _ in diff.versions] == [
            "gc/T.rvz"
        ]  # the size is already different

    def test_unread_files_are_not_called_another_version(
        self, conn: Any, pc: Path, deck: Path
    ) -> None:
        _scan(conn, _put(pc, {"psx/f.chd": b"bad", "snes/z.zip": b"broken"}), "pc")
        _scan(conn, _put(deck, {"psx/f.chd": b"bad2"}), "deck")
        make_zip(deck / "snes" / "z.zip", {"z.sfc": b"z"})
        _scan(conn, deck, "deck")
        diff = compare(conn, "pc", "deck")
        assert [a.relpath for a, _ in diff.unknown] == ["psx/f.chd", "snes/z.zip"]
        assert diff.versions == [] and diff.only_left == [] and diff.only_right == []

    def test_all_volumes_of_a_device_count(self, conn: Any, tmp_path: Path, deck: Path) -> None:
        _scan(conn, _put(tmp_path / "ssd", {"snes/A.sfc": b"aa"}), "pc")
        _scan(conn, _put(tmp_path / "hd", {"snes/B.sfc": b"bb"}), "pc")
        _scan(conn, _put(deck, {"snes/A.sfc": b"aa", "snes/B.sfc": b"bb"}), "deck")
        diff = compare(conn, "pc", "deck")
        assert diff.only_right == [] and diff.same == {"snes": 2}

    def test_one_system_only(self, conn: Any, pc: Path, deck: Path) -> None:
        _scan(conn, _put(pc, {"snes/A.sfc": b"aa", "gb/C.gb": b"cc"}), "pc")
        _scan(conn, _put(deck, {"nes/N.nes": b"nn"}), "deck")
        diff = compare(conn, "pc", "deck", system="sfc")
        assert _paths(diff.only_left) == ["snes/A.sfc"] and diff.only_right == []

    def test_unknown_device_names_the_known_ones(self, conn: Any, pc: Path) -> None:
        _scan(conn, _put(pc, {"snes/A.sfc": b"aa"}), "pc")
        with pytest.raises(CatalogError, match=r"The device is not scanned: deck\..*: pc"):
            compare(conn, "pc", "deck")

    def test_a_device_against_itself_is_refused(self, conn: Any, pc: Path) -> None:
        _scan(conn, _put(pc, {"snes/A.sfc": b"aa"}), "pc")
        with pytest.raises(CatalogError, match="two different devices"):
            compare(conn, "pc", "pc")

    def test_an_unfinished_scan_is_reported(self, conn: Any, pc: Path, deck: Path) -> None:
        """Interrupted scan: what is "missing" can be only not read."""
        _scan(conn, _put(pc, {"snes/A.sfc": b"aa"}), "pc")
        _scan(conn, _put(deck, {"snes/A.sfc": b"aa"}), "deck")
        assert compare(conn, "pc", "deck").incomplete == []
        conn.execute("UPDATE scan SET status = 'cancelled' WHERE id = (SELECT max(id) FROM scan)")
        assert compare(conn, "pc", "deck").incomplete == ["deck"]


class TestCommand:
    @pytest.fixture
    def db(self, tmp_path: Path, pc: Path, deck: Path) -> str:
        path = tmp_path / "c.db"
        conn = connect(path)
        _scan(conn, _put(pc, {f"snes/J{i:02}.sfc": bytes([i]) * 9 for i in range(1, 26)}), "pc")
        _put(deck, {"snes/J01.sfc": b"\x01" * 9, "snes/new.sfc": b"\x02" * 9})
        _put(deck, {"snes/J03.sfc": b"hack", os.fsdecode(b"gb/Pok\xe9mon.gb"): b"poke"})
        _scan(conn, deck, "deck")
        conn.close()
        return str(path)

    def test_summary_and_lists(self, db: str, capsys: Any) -> None:
        assert catalog_cli.main(["--db", db, "diff", "pc", "deck"]) == 0
        out = capsys.readouterr().out
        assert "Missing on deck: 22 game(s)" in out and "198 B" in out
        assert "Missing on pc: 1 game(s)" in out and "gb/Pok\\xe9mon.gb" in out
        assert "snes/J04.sfc" in out and "snes/J25.sfc" not in out
        assert "… and 2 more" in out
        assert "snes/J02.sfc  =  snes/new.sfc" in out
        assert "snes/J03.sfc  ≠  snes/J03.sfc" in out

    def test_equal_devices(self, tmp_path: Path, pc: Path, deck: Path, capsys: Any) -> None:
        path = tmp_path / "same.db"
        conn = connect(path)
        for root, name in ((pc, "pc"), (deck, "deck")):
            _scan(conn, _put(root, {"snes/A.sfc": b"aa"}), name)
        conn.close()
        assert catalog_cli.main(["--db", str(path), "diff", "pc", "deck"]) == 0
        assert "Nothing is missing" in capsys.readouterr().out

    def test_csv_has_everything(self, db: str, tmp_path: Path, capsys: Any) -> None:
        target = tmp_path / "missing.csv"
        assert catalog_cli.main(["--db", db, "diff", "pc", "deck", "--csv", str(target)]) == 0
        with target.open(encoding="utf-8", errors="surrogateescape", newline="") as fh:
            rows = list(csv.DictReader(fh))
        assert (
            len(rows) == 25
        )  # 22 + 1 missing, 1 with a different name, 1 with a different version
        assert {r["status"] for r in rows} == {
            "missing on deck",
            "missing on pc",
            "different name or folder",
            "different format or version",
        }
        assert os.fsdecode(b"gb/Pok\xe9mon.gb") in {r["deck"] for r in rows}

    def test_csv_never_overwrites(self, db: str, tmp_path: Path, capsys: Any) -> None:
        target = tmp_path / "meu.csv"
        target.write_text("meu", encoding="utf-8")
        assert catalog_cli.main(["--db", db, "diff", "pc", "deck", "--csv", str(target)]) == 2
        assert target.read_text(encoding="utf-8") == "meu"
        assert "exists" in capsys.readouterr().err

    def test_warns_about_an_unfinished_scan(self, db: str, capsys: Any) -> None:
        conn = connect(db)
        with conn:
            conn.execute("UPDATE scan SET status = 'cancelled'")
        conn.close()
        assert catalog_cli.main(["--db", db, "diff", "pc", "deck"]) == 0
        assert "is not complete" in capsys.readouterr().out

    def test_unknown_device_exits_2(self, db: str, capsys: Any) -> None:
        assert catalog_cli.main(["--db", db, "diff", "pc", "rg35xx"]) == 2
        assert "rg35xx" in capsys.readouterr().err

    def test_what_could_not_be_compared_is_said(
        self, tmp_path: Path, pc: Path, deck: Path, capsys: Any
    ) -> None:
        path = tmp_path / "u.db"
        conn = connect(path)
        _scan(conn, _put(pc, {"psx/f.chd": b"bad"}), "pc")
        _scan(conn, _put(deck, {"psx/f.chd": b"bad2"}), "deck")
        conn.close()
        target = tmp_path / "u.csv"
        assert (
            catalog_cli.main(["--db", str(path), "diff", "pc", "deck", "--csv", str(target)]) == 0
        )
        out = capsys.readouterr().out
        assert "it was not possible to compare: 1 game(s)" in out and "--rescan" in out
        assert "not possible to compare" in target.read_text(encoding="utf-8")
