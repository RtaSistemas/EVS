"""Tests for emupipeline.catalog.status."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from emupipeline.catalog import scanner as scanner_mod
from emupipeline.catalog.dats import import_dat
from emupipeline.catalog.scanner import Scanner, ScanOptions
from emupipeline.catalog.status import dats, system_summary, volumes
from emupipeline.catalog.volume import VolumeInfo

from .conftest import CHD_SHA1, TETRIS, TRACK, make_chd, write_dat

if TYPE_CHECKING:
    from pathlib import Path

LOG = logging.getLogger("test-catalog")


@pytest.fixture
def filled(conn: Any, library: Path, tmp_path: Path) -> Any:
    """Catalog with the SD card, a disk with a CHD, and two DATs."""
    import_dat(conn, write_dat(tmp_path / "gb.dat", "GB", {"Tetris": [("Tetris.gb", TETRIS)]}))
    import_dat(conn, write_dat(tmp_path / "psx.dat", "PSX", {"Game": [("Game.bin", TRACK)]}))
    conn.execute(
        "UPDATE dat_rom SET sha1 = NULL WHERE name = 'Game.bin'"  # makes it match by CRC+size
    )
    with conn:
        game_id = conn.execute("SELECT id FROM dat_game WHERE name = 'Game'").fetchone()[0]
        conn.execute(
            "INSERT INTO dat_rom (game_id, name, sha1, kind, status) VALUES (?, 'game', ?, 'disk', 'good')",
            (game_id, CHD_SHA1),
        )
    hd = tmp_path / "hd"
    make_chd(hd / "Game.chd")
    with patch.object(scanner_mod, "volume_info", return_value=VolumeInfo(None, "SD", None, None)):
        Scanner(conn, ScanOptions(device="deck", root=library), LOG).run()
        Scanner(conn, ScanOptions(device="hd-1", root=hd, system="psx"), LOG).run()
    return conn


class TestSystemSummary:
    def test_counts_and_identification(self, filled: Any) -> None:
        rows = {(s.device, s.system): s for s in system_summary(filled)}
        gb = rows[("deck", "gb")]
        assert (gb.files, gb.units, gb.identified) == (1, 1, 1)  # member of the zip, by SHA1/CRC
        psx = rows[("deck", "psx")]
        assert (psx.files, psx.units, psx.identified) == (
            2,
            2,
            1,
        )  # .bin matches; .cue is not in the DAT
        assert rows[("deck", "snes")].unidentified == 1
        assert rows[("hd-1", "psx")].identified == 1  # CHD by the SHA1 of the header

    def test_filter_by_device(self, filled: Any) -> None:
        assert {s.device for s in system_summary(filled, "hd-1")} == {"hd-1"}

    def test_empty_catalog(self, conn: Any) -> None:
        assert system_summary(conn) == []


class TestVolumesAndDats:
    def test_volumes(self, filled: Any) -> None:
        rows = {r.device: r for r in volumes(filled)}
        assert rows["deck"].files == 4 and rows["deck"].label == "SD"
        assert rows["deck"].last_status == "done" and rows["deck"].last_scan

    def test_dats(self, filled: Any) -> None:
        assert [(d.name, d.games) for d in dats(filled)] == [("GB", 1), ("PSX", 1)]
