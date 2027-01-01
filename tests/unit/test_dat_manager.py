"""
Unit tests for DatMaster.

Priority P0 — central logic of the pipeline.
Coverage target: 90%
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from emupipeline.core.dat_manager import (
    DatMaster,
    GameInfo,
    normalize_string,
    resolve_driver,
)

# ===========================================================================
# normalize_string
# ===========================================================================


class TestNormalizeString:
    def test_removes_region_tags(self):
        assert normalize_string("Street Fighter II (USA)") == "street fighter ii"

    def test_removes_revision_tags(self):
        assert normalize_string("Sonic (USA) [Rev B]") == "sonic"

    def test_handles_empty(self):
        assert normalize_string("") == ""

    def test_removes_accents(self):
        assert normalize_string("Três Musketeers") == "tres musketeers"

    def test_ampersand_to_and(self):
        assert normalize_string("Tom & Jerry") == "tom and jerry"

    def test_removes_special_chars(self):
        assert normalize_string("King of Fighters '97") == "king of fighters 97"

    def test_collapses_spaces(self):
        assert normalize_string("  Double   Space  ") == "double space"

    def test_multiple_tags(self):
        assert normalize_string("Game (USA) [v1.2] (Hack)") == "game"

    def test_lowercase(self):
        assert normalize_string("STREET FIGHTER") == "street fighter"


# ===========================================================================
# resolve_driver
# ===========================================================================


class TestResolveDriver:
    def test_directory_prefix(self):
        assert resolve_driver("capcom/cps1.cpp") == "capcom"

    def test_flat_file_neogeo(self):
        assert resolve_driver("neogeo.cpp") == "neogeo"

    def test_flat_file_cps1(self):
        assert resolve_driver("cps1.cpp") == "cps1"

    def test_empty_string(self):
        assert resolve_driver("") == "misc"

    def test_windows_backslash(self):
        assert resolve_driver("capcom\\cps1.cpp") == "capcom"

    def test_deep_path(self):
        assert resolve_driver("drivers/capcom/cps2.cpp") == "drivers"

    def test_pgm_driver(self):
        assert resolve_driver("pgm.cpp") == "pgm"


# ===========================================================================
# DatMaster — load
# ===========================================================================


class TestDatMasterLoad:
    def test_parses_all_games(self, sample_dat):
        dat = DatMaster(sample_dat)
        # sf2, sf2ce, kof97, mahjong_game
        assert len(dat.rom_map) == 4

    def test_clone_has_parent_set(self, sample_dat):
        dat = DatMaster(sample_dat)
        sf2ce = dat.rom_map["sf2ce"]
        assert sf2ce.parent == "sf2"

    def test_parent_points_to_itself(self, sample_dat):
        dat = DatMaster(sample_dat)
        sf2 = dat.rom_map["sf2"]
        assert sf2.parent == "sf2"

    def test_driver_extracted_correctly(self, sample_dat):
        dat = DatMaster(sample_dat)
        assert dat.rom_map["sf2"].driver == "capcom"
        assert dat.rom_map["kof97"].driver == "snk"

    def test_clean_title_generated(self, sample_dat):
        dat = DatMaster(sample_dat)
        assert dat.rom_map["sf2"].clean_title == "street fighter ii the world warrior"

    def test_title_map_points_to_parent(self, sample_dat):
        dat = DatMaster(sample_dat)
        # sf2ce (clone) must not replace sf2 (parent) in the title_map
        # for titles that exist only in the clone, the clone is added
        assert "street fighter ii the world warrior" in dat.title_map

    def test_nonexistent_dat(self, tmp_path):
        dat = DatMaster(tmp_path / "nonexistent.dat")
        assert len(dat.rom_map) == 0

    def test_malformed_xml(self, tmp_path):
        bad_dat = tmp_path / "bad.dat"
        bad_dat.write_text("<broken><xml", encoding="utf-8")
        dat = DatMaster(bad_dat)
        assert len(dat.rom_map) == 0


# ===========================================================================
# DatMaster — cache
# ===========================================================================


class TestDatMasterCache:
    """Cache in SQLite outside the folder of the DAT, without pickle (WO-001 T10).

    The old tests of this class checked the pickle cache next to the DAT, which the work order
    replaces (a load of a pickle runs code).
    """

    def _cache_db(self) -> Path:
        from emupipeline.core.config import get_config

        cfg = get_config()

        return Path(cfg.base_dir) / ".cache" / "dat-cache.db"

    def _count_parses(self, monkeypatch) -> list[int]:
        from emupipeline.core import dat_manager

        calls: list[int] = []
        real = dat_manager.iter_dat

        def counting(path):
            calls.append(1)
            return real(path)

        monkeypatch.setattr(dat_manager, "iter_dat", counting)
        return calls

    def test_cache_goes_to_base_dir_not_next_to_dat(self, sample_dat):
        DatMaster(sample_dat)
        assert self._cache_db().exists()
        assert not sample_dat.with_suffix(".pickle").exists()
        assert [p.name for p in sample_dat.parent.iterdir()] == [sample_dat.name]

    def test_second_load_does_not_read_xml(self, sample_dat, monkeypatch):
        first = DatMaster(sample_dat)
        calls = self._count_parses(monkeypatch)
        second = DatMaster(sample_dat)
        assert calls == []
        assert second.rom_map.keys() == first.rom_map.keys()
        assert second.title_map.keys() == first.title_map.keys()
        assert second.get_game("sf2").roms == first.get_game("sf2").roms

    def test_content_change_in_the_middle_of_a_big_dat_is_a_miss(self, tmp_path, monkeypatch):
        """The old cache only read the start and the end of DATs > 10 MB."""
        filler = "<!-- " + "x" * (11 * 1024 * 1024) + " -->"
        head = '<?xml version="1.0"?><datafile><header><name>t</name></header>'
        game = '<game name="g1"><description>Game One</description><rom name="a" size="1"/></game>'
        p = tmp_path / "big.dat"
        p.write_text(head + game + filler + "</datafile>", encoding="utf-8")
        DatMaster(p)
        p.write_text(head + game + filler.replace("x", "y", 1) + "</datafile>", encoding="utf-8")
        calls = self._count_parses(monkeypatch)
        DatMaster(p)
        assert calls == [1]

    def test_same_content_new_mtime_is_a_hit(self, sample_dat, monkeypatch):
        import os

        DatMaster(sample_dat)
        os.utime(sample_dat, (1_000_000_000, 1_000_000_000))
        calls = self._count_parses(monkeypatch)
        DatMaster(sample_dat)
        assert calls == []

    def test_content_change_rebuilds(self, sample_dat):
        DatMaster(sample_dat)
        original = sample_dat.read_text(encoding="utf-8")
        sample_dat.write_text(original.replace('name="sf2"', 'name="sf3"'), encoding="utf-8")
        dat2 = DatMaster(sample_dat)
        assert "sf3" in dat2.rom_map
        assert "sf2" not in dat2.rom_map

    def test_planted_pickle_is_never_opened(self, sample_dat, monkeypatch):
        planted = sample_dat.with_suffix(".pickle")
        planted.write_bytes(b"not a cache to trust")
        opened: list[str] = []
        real_open = Path.open

        def spy(self, *a, **kw):
            opened.append(str(self))
            return real_open(self, *a, **kw)

        monkeypatch.setattr(Path, "open", spy)
        dat = DatMaster(sample_dat)
        assert len(dat.rom_map) > 0
        assert str(planted) not in opened

    def test_unknown_cache_schema_is_rebuilt(self, sample_dat):
        import sqlite3

        DatMaster(sample_dat)
        with closing(sqlite3.connect(self._cache_db())) as conn, conn:
            conn.execute("PRAGMA user_version = 99")
        assert len(DatMaster(sample_dat).rom_map) > 0

    def _same_title_dat(self, tmp_path: Path, games: str) -> Path:
        p = tmp_path / "ord.dat"
        p.write_text(
            '<?xml version="1.0"?><datafile><header><name>T</name></header>'
            + games
            + "</datafile>",
            encoding="utf-8",
        )
        return p

    def test_cached_load_maps_a_title_to_the_same_game_as_a_fresh_parse(self, tmp_path):
        """The cache returned the games by the primary key (name), not in the sequence of the XML."""
        dat = self._same_title_dat(
            tmp_path,
            '<game name="zzz"><description>Tetris (USA)</description></game>'
            '<game name="aaa"><description>Tetris (Japan)</description></game>',
        )
        fresh = DatMaster(dat)
        cached = DatMaster(dat)
        assert fresh.title_map["tetris"].name == cached.title_map["tetris"].name
        assert list(cached.rom_map) == list(fresh.rom_map) == ["zzz", "aaa"]

    def test_first_parent_in_the_dat_wins_a_shared_title(self, tmp_path):
        dat = self._same_title_dat(
            tmp_path,
            '<game name="zzz"><description>Tetris (USA)</description></game>'
            '<game name="aaa"><description>Tetris (Japan)</description></game>',
        )
        assert DatMaster(dat).title_map["tetris"].name == "zzz"
        assert DatMaster(dat).title_map["tetris"].name == "zzz"

    def test_a_parent_after_its_clone_still_takes_the_title(self, tmp_path):
        dat = self._same_title_dat(
            tmp_path,
            '<game name="b" cloneof="a"><description>Tetris (Japan)</description></game>'
            '<game name="a"><description>Tetris (USA)</description></game>'
            '<game name="c" cloneof="a"><description>Tetris (Europe)</description></game>',
        )
        assert DatMaster(dat).title_map["tetris"].name == "a"
        assert DatMaster(dat).title_map["tetris"].name == "a"

    def test_a_later_clone_does_not_take_the_title_from_an_earlier_clone(self, tmp_path):
        dat = self._same_title_dat(
            tmp_path,
            '<game name="b" cloneof="x"><description>Tetris (Japan)</description></game>'
            '<game name="c" cloneof="x"><description>Tetris (Europe)</description></game>',
        )
        assert DatMaster(dat).title_map["tetris"].name == "b"

    def test_without_config_there_is_no_cache(self, tmp_path, monkeypatch):
        from emupipeline.core import dat_manager

        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        warnings: list[str] = []
        monkeypatch.setattr(dat_manager.log, "warning", warnings.append)
        assert dat_manager._default_cache_db() is None
        assert warnings == []

    def test_invalid_config_warns_instead_of_silently_dropping_the_cache(
        self, tmp_path, monkeypatch
    ):
        from emupipeline.core import dat_manager

        bad = tmp_path / "config.yaml"
        bad.write_text("videos: {crf: much}\n", encoding="utf-8")
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(bad))
        warnings: list[str] = []
        monkeypatch.setattr(dat_manager.log, "warning", warnings.append)
        assert dat_manager._default_cache_db() is None
        assert len(warnings) == 1 and "crf" in warnings[0] and "without the cache" in warnings[0]

    def test_identity(self, sample_dat):
        from emupipeline.core.hashing import file_sha256

        ident = DatMaster(sample_dat).identity
        assert ident["file"] == sample_dat.name
        assert ident["sha256"] == file_sha256(sample_dat)


# ===========================================================================
# DatMaster — search
# ===========================================================================


class TestDatMasterSearch:
    def test_exact_rom_match(self, sample_dat):
        dat = DatMaster(sample_dat)
        game, match_type = dat.search("sf2.png")
        assert game is not None
        assert match_type == "exact_rom"
        assert game.name == "sf2"

    def test_exact_rom_name_with_punctuation(self, tmp_path):
        """No-Intro: 'Tetris (Tengen)' is the name of the game; it must not become 'Tetris
        (Nintendo)'."""
        dat_path = tmp_path / "nes.dat"
        dat_path.write_text(
            '<?xml version="1.0"?><datafile><header><n>NES</n></header>'
            '<game name="Tetris (Nintendo)"><description>Tetris (Nintendo)</description></game>'
            '<game name="Tetris (Tengen)"><description>Tetris (Tengen)</description></game>'
            "</datafile>",
            encoding="utf-8",
        )
        dat = DatMaster(dat_path)
        game, match_type = dat.search("Tetris (Tengen).png")
        assert (game.name, match_type) == ("tetris (tengen)", "exact_rom")
        game, match_type = dat.search("Tetris (Nintendo).png")
        assert (game.name, match_type) == ("tetris (nintendo)", "exact_rom")

    def test_exact_rom_name_with_underscore(self, sample_dat):
        game, match_type = DatMaster(sample_dat).search("mahjong_game.png")
        assert (game.name, match_type) == ("mahjong_game", "exact_rom")

    def test_exact_title_match(self, sample_dat):
        dat = DatMaster(sample_dat)
        game, match_type = dat.search("The King of Fighters 97.png")
        assert game is not None
        assert match_type in ("exact_title", "fuzzy")
        assert game.name == "kof97"

    def test_clone_search_returns_the_clone_with_its_parent(self, sample_dat):
        dat = DatMaster(sample_dat)
        # Direct search by the name of the clone: the clone itself, which points to the parent (the
        # step organize_images must know that the picture is of the clone).
        game, _ = dat.search("sf2ce.png")
        assert game is not None
        assert (game.name, game.parent) == ("sf2ce", "sf2")

    def test_fuzzy_match_finds_close_title(self, sample_dat):
        dat = DatMaster(sample_dat)
        # "Street Fighter 2 World Warrior" must find sf2
        game, match_type = dat.search("Street Fighter 2 World Warrior.png", fuzzy_threshold=0.5)
        assert game is not None

    def test_no_match_returns_none(self, sample_dat):
        dat = DatMaster(sample_dat)
        game, match_type = dat.search("totally_unknown_game_xyz_123.png")
        assert game is None
        assert match_type is None

    def test_empty_filename_returns_none(self, sample_dat):
        dat = DatMaster(sample_dat)
        game, match_type = dat.search(".png")
        assert game is None

    def test_get_game_exact(self, sample_dat):
        dat = DatMaster(sample_dat)
        game = dat.get_game("kof97")
        assert game is not None
        assert game.description == "The King of Fighters '97"

    def test_get_game_case_insensitive(self, sample_dat):
        dat = DatMaster(sample_dat)
        assert dat.get_game("SF2") is not None
        assert dat.get_game("KOF97") is not None

    def test_get_game_missing_returns_none(self, sample_dat):
        dat = DatMaster(sample_dat)
        assert dat.get_game("nonexistent") is None


# ===========================================================================
# GameInfo
# ===========================================================================


class TestGameInfo:
    def test_clean_title_auto_generated(self):
        g = GameInfo(
            name="sf2",
            parent="sf2",
            description="Street Fighter II: The World Warrior",
            driver="capcom",
        )
        assert g.clean_title == "street fighter ii the world warrior"

    def test_slots_prevent_extra_attributes(self):
        g = GameInfo(name="sf2", parent="sf2", description="SF2", driver="capcom")
        with pytest.raises(AttributeError):
            g.nonexistent_field = "value"  # type: ignore[attr-defined]  # — the test proves that the attribute does not exist


# ===========================================================================
# Hashes of the files (phase 1 of the catalog)
# ===========================================================================


class TestDatMasterHashes:
    def test_roms_are_kept_with_hashes(self, sample_dat):
        dat = DatMaster(sample_dat)
        rom = dat.get_game("sf2").roms[0]
        assert (rom.name, rom.size, rom.crc32) == ("sf2.zip", 1000, "deadbeef")

    def test_find_by_crc_and_size(self, sample_dat):
        dat = DatMaster(sample_dat)
        hits = dat.find_by_hash(crc32="DEADBEEF", size=1000)
        assert [g.name for g, _ in hits] == ["sf2"]

    def test_crc_without_size_finds_nothing(self, sample_dat):
        assert DatMaster(sample_dat).find_by_hash(crc32="deadbeef") == []

    def test_wrong_size_finds_nothing(self, sample_dat):
        assert DatMaster(sample_dat).find_by_hash(crc32="deadbeef", size=999) == []

    def test_find_by_sha1(self, tmp_path):
        sha = "ab" * 20
        p = tmp_path / "s.dat"
        p.write_text(
            f'<datafile><game name="g"><description>G</description>'
            f'<rom name="g.bin" size="4" crc="01020304" sha1="{sha.upper()}"/></game></datafile>',
            encoding="utf-8",
        )
        hits = DatMaster(p).find_by_hash(sha1=sha)
        assert hits[0][0].name == "g"
        assert hits[0][1].sha1 == sha

    def test_cached_load_keeps_roms(self, sample_dat):
        DatMaster(sample_dat)
        assert DatMaster(sample_dat).get_game("sf2").roms
