"""Tests for emupipeline.catalog.systems."""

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
            # Batocera (es_systems.yml) and RetroBat (es_systems.cfg) use these names.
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
        aliases = {"PS1 games": "psx", "psx": "ps1-custom"}
        assert system_for_folder("ps1 games", aliases) == "psx"
        assert system_for_folder("PSX", aliases) == "ps1custom"

    def test_normalize_key_and_list(self) -> None:
        assert normalize_key(" Sony - PlayStation ") == "sonyplaystation"
        assert "psx" in known_systems()


class TestNonUtf8FolderNames:
    """Folder with a latin-1/cp1252 name (bytes that are not UTF-8): the system is readable text."""

    def test_latin1_bytes_become_the_letter(self) -> None:
        folder = b"Games Pok\xe9mon".decode("utf-8", "surrogateescape")  # as os.listdir gives it
        assert system_for_folder(folder) == "gamespokémon"

    def test_cp1252_only_bytes_too(self) -> None:
        folder = b"Rock\x92n Roll".decode("utf-8", "surrogateescape")  # 0x92 = ’ in cp1252
        assert normalize_key(folder) == "rock’nroll"

    def test_byte_undefined_in_cp1252_falls_back_to_latin1(self) -> None:
        folder = b"X\x81Y".decode("utf-8", "surrogateescape")
        assert normalize_key(folder) == "x\x81y"

    def test_utf8_names_are_unchanged(self) -> None:
        assert system_for_folder("Games Pokémon") == "gamespokémon"

    def test_lone_surrogate_that_is_not_a_byte_is_kept(self) -> None:
        assert normalize_key("a\ud800b") == "a\ud800b"

    def test_config_alias_matches_the_latin1_folder(self) -> None:
        folder = b"Games Pok\xe9mon".decode("utf-8", "surrogateescape")
        assert system_for_folder(folder, {"Games Pokémon": "gb"}) == "gb"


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

    def test_a_bios_folder_does_not_hide_the_roms(self, tmp_path: Path) -> None:
        """The folder Emulation of EmuDeck has `bios` next to `roms`."""
        (tmp_path / "bios").mkdir()
        (tmp_path / "roms" / "snes").mkdir(parents=True)
        assert detect_roms_root(tmp_path) == tmp_path / "roms"

    def test_keeps_path_when_nothing_found(self, tmp_path: Path) -> None:
        (tmp_path / "misc").mkdir()
        assert detect_roms_root(tmp_path) == tmp_path
        assert detect_roms_root(tmp_path / "missing") == tmp_path / "missing"
