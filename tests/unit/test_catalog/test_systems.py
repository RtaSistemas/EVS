"""Testes para emupipeline.catalog.systems."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from emupipeline.catalog.systems import (
    detect_roms_root,
    known_systems,
    normalize_key,
    system_for_folder,
)

if TYPE_CHECKING:
    from pathlib import Path


class TestSystemForFolder:
    @pytest.mark.parametrize(
        ("folder", "system"),
        [
            ("psx", "psx"),
            ("PS1", "psx"),
            ("sony-playstation", "psx"),
            ("Genesis", "megadrive"),
            ("GameCube", "gc"),
            ("TG16", "pcengine"),
            ("fba", "fbneo"),
            ("3DS", "n3ds"),
        ],
    )
    def test_aliases(self, folder: str, system: str) -> None:
        assert system_for_folder(folder) == system

    @pytest.mark.parametrize(
        ("folder", "system"),
        [
            # Batocera (es_systems.yml) e RetroBat (es_systems.cfg) usam estes nomes.
            ("wswan", "wonderswan"),
            ("wswanc", "wonderswancolor"),
            ("amiga500", "amiga"),
            ("amiga1200", "amiga"),
            ("amiga4000", "amiga"),
        ],
    )
    def test_batocera_and_retrobat_folders(self, folder: str, system: str) -> None:
        assert system_for_folder(folder) == system

    def test_unknown_folder_keeps_normalized_name(self) -> None:
        assert system_for_folder("My Homebrew_Stuff") == "myhomebrewstuff"

    def test_arcade_versions_are_not_merged(self) -> None:
        assert system_for_folder("mame") != system_for_folder("fbneo")
        assert system_for_folder("mame2003plus") == "mame2003plus"

    def test_config_aliases_win(self) -> None:
        aliases = {"Jogos PS1": "psx", "psx": "ps1-custom"}
        assert system_for_folder("jogos ps1", aliases) == "psx"
        assert system_for_folder("PSX", aliases) == "ps1custom"

    def test_normalize_key_and_list(self) -> None:
        assert normalize_key(" Sony - PlayStation ") == "sonyplaystation"
        assert "psx" in known_systems()


class TestDetectRomsRoot:
    def test_finds_emudeck_layout(self, tmp_path: Path) -> None:
        (tmp_path / "Emulation" / "roms" / "snes").mkdir(parents=True)
        assert detect_roms_root(tmp_path) == tmp_path / "Emulation" / "roms"

    def test_finds_roms_folder(self, tmp_path: Path) -> None:
        (tmp_path / "roms" / "gba").mkdir(parents=True)
        assert detect_roms_root(tmp_path) == tmp_path / "roms"

    def test_keeps_path_with_system_folders(self, tmp_path: Path) -> None:
        (tmp_path / "psx").mkdir()
        (tmp_path / "roms" / "gba").mkdir(parents=True)
        assert detect_roms_root(tmp_path) == tmp_path

    def test_keeps_path_when_nothing_found(self, tmp_path: Path) -> None:
        (tmp_path / "misc").mkdir()
        assert detect_roms_root(tmp_path) == tmp_path
        assert detect_roms_root(tmp_path / "missing") == tmp_path / "missing"
