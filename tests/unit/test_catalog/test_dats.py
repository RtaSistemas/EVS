"""Testes para emupipeline.catalog.dats."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from emupipeline.catalog.dats import import_dat
from emupipeline.core.dat_parser import DatParseError

from .conftest import TETRIS, TRACK, crc, write_dat

if TYPE_CHECKING:
    from pathlib import Path


class TestImportDat:
    def test_imports_games_and_roms(self, conn, tmp_path: Path) -> None:
        dat = write_dat(
            tmp_path / "gb.dat",
            "Nintendo - Game Boy",
            {"Tetris": [("Tetris.gb", TETRIS)], "Other": [("o.gb", b"o")]},
        )
        result = import_dat(conn, dat, system="gb")
        assert (result.status, result.games, result.roms) == ("imported", 2, 2)
        row = conn.execute("SELECT * FROM dat").fetchone()
        assert (row["name"], row["system"], row["games"]) == ("Nintendo - Game Boy", "gb", 2)
        rom = conn.execute("SELECT * FROM dat_rom WHERE name = 'Tetris.gb'").fetchone()
        assert (rom["size"], rom["crc32"], rom["kind"]) == (len(TETRIS), crc(TETRIS), "rom")

    def test_same_file_twice_is_unchanged(self, conn, tmp_path: Path) -> None:
        dat = write_dat(tmp_path / "gb.dat", "GB", {"T": [("t", TETRIS)]})
        import_dat(conn, dat)
        again = import_dat(conn, dat, system="gb")
        assert again.status == "unchanged"
        assert conn.execute("SELECT count(*) FROM dat").fetchone()[0] == 1
        assert conn.execute("SELECT system FROM dat").fetchone()[0] == "gb"

    def test_new_version_replaces_old(self, conn, tmp_path: Path) -> None:
        import_dat(conn, write_dat(tmp_path / "a.dat", "GB", {"T": [("t", TETRIS)]}))
        result = import_dat(conn, write_dat(tmp_path / "b.dat", "GB", {"X": [("x", TRACK)]}))
        assert result.status == "replaced"
        names = [r[0] for r in conn.execute("SELECT name FROM dat_game")]
        assert names == ["X"]
        assert conn.execute("SELECT count(*) FROM dat_rom").fetchone()[0] == 1

    def test_broken_dat_leaves_catalog_unchanged(self, conn, tmp_path: Path) -> None:
        import_dat(conn, write_dat(tmp_path / "a.dat", "GB", {"T": [("t", TETRIS)]}))
        bad = tmp_path / "bad.dat"
        bad.write_text(
            "<datafile><header><name>GB</name></header><game name='x'>", encoding="utf-8"
        )
        with pytest.raises(DatParseError):
            import_dat(conn, bad)
        assert [r[0] for r in conn.execute("SELECT name FROM dat_game")] == ["T"]
