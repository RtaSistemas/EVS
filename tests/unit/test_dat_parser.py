"""
Tests for emupipeline.core.dat_parser (streaming read of DATs).
"""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

import pytest

from emupipeline.core.dat_parser import (
    DatParseError,
    iter_dat,
    norm_crc32,
    norm_md5,
    norm_sha1,
    read_header,
)

if TYPE_CHECKING:
    from pathlib import Path

SHA_A = "a" * 40
SHA_B = "B" * 40

LOGIQX = textwrap.dedent(f"""\
    <?xml version="1.0"?>
    <datafile>
      <header>
        <name>Nintendo - Game Boy</name>
        <description>Nintendo - Game Boy (No-Intro)</description>
        <version>20261201-000000</version>
      </header>
      <game name="Tetris (World)">
        <description>Tetris (World)</description>
        <rom name="Tetris (World).gb" size="32768" crc="46DF91AD" md5="{"c" * 32}" sha1="{SHA_B}"/>
      </game>
      <game name="Tetris (World) (Rev 1)" cloneof="Tetris (World)">
        <description>Tetris (World) (Rev 1)</description>
        <rom name="Tetris (World) (Rev 1).gb" size="32768" crc="1a2b"/>
      </game>
      <game name="Broken">
        <rom name="missing.bin" size="abc" crc="zzzz" sha1="nothex"/>
        <rom size="1"/>
      </game>
      <game>
        <description>No name</description>
      </game>
    </datafile>
""")

MAME = textwrap.dedent(f"""\
    <?xml version="1.0"?>
    <mame build="0.270 (mame0270)">
      <machine name="neogeo" isbios="yes" sourcefile="neogeo/neogeo.cpp">
        <description>Neo-Geo</description>
        <rom name="sp-s2.sp1" size="131072" crc="9036d879" sha1="{SHA_A}"/>
      </machine>
      <machine name="kof98" romof="neogeo" sourcefile="neogeo/neogeo.cpp">
        <description>The King of Fighters '98</description>
        <rom name="sp-s2.sp1" merge="sp-s2.sp1" size="131072" crc="9036d879" sha1="{SHA_A}"/>
        <rom name="242-p1.p1" size="2097152" status="nodump"/>
        <disk name="kof98cd" sha1="{"d" * 40}"/>
      </machine>
    </mame>
""")


def _write(tmp_path: Path, name: str, content: str) -> Path:
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return p


class TestNormalization:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("DEADBEEF", "deadbeef"),
            ("1a2b", "00001a2b"),
            ("xyz", None),
            ("", None),
            (None, None),
            ("123456789", None),
        ],
    )
    def test_crc32(self, raw: str | None, expected: str | None) -> None:
        assert norm_crc32(raw) == expected

    def test_sha1_and_md5(self) -> None:
        assert norm_sha1(SHA_B) == SHA_B.lower()
        assert norm_sha1("abc") is None
        assert norm_md5("F" * 32) == "f" * 32
        assert norm_md5("f" * 31) is None


class TestLogiqx:
    def test_header(self, tmp_path: Path) -> None:
        h = read_header(_write(tmp_path, "gb.dat", LOGIQX))
        assert h.name == "Nintendo - Game Boy"
        assert h.version == "20261201-000000"
        assert "No-Intro" in h.description

    def test_games_and_roms(self, tmp_path: Path) -> None:
        games = list(iter_dat(_write(tmp_path, "gb.dat", LOGIQX)))
        assert [g.name for g in games] == ["Tetris (World)", "Tetris (World) (Rev 1)", "Broken"]
        rom = games[0].roms[0]
        assert (rom.size, rom.crc32, rom.sha1, rom.md5) == (
            32768,
            "46df91ad",
            SHA_B.lower(),
            "c" * 32,
        )
        assert rom.kind == "rom" and rom.status == "good"

    def test_clone_and_padded_crc(self, tmp_path: Path) -> None:
        games = list(iter_dat(_write(tmp_path, "gb.dat", LOGIQX)))
        assert games[1].cloneof == "Tetris (World)"
        assert games[1].roms[0].crc32 == "00001a2b"

    def test_invalid_values_become_none(self, tmp_path: Path) -> None:
        broken = list(iter_dat(_write(tmp_path, "gb.dat", LOGIQX)))[2]
        assert broken.description == "Broken"  # without <description>: uses the name
        assert len(broken.roms) == 1  # a <rom> without a name is ignored
        rom = broken.roms[0]
        assert (rom.size, rom.crc32, rom.sha1) == (None, None, None)


class TestMame:
    def test_header_from_build(self, tmp_path: Path) -> None:
        h = read_header(_write(tmp_path, "mame.xml", MAME))
        assert h.name == "MAME"
        assert h.version == "0.270 (mame0270)"

    def test_bios_disk_merge_and_nodump(self, tmp_path: Path) -> None:
        bios, kof98 = list(iter_dat(_write(tmp_path, "mame.xml", MAME)))
        assert bios.is_bios is True
        assert kof98.romof == "neogeo"
        assert kof98.sourcefile == "neogeo/neogeo.cpp"
        merged, nodump, disk = kof98.roms
        assert merged.merge == "sp-s2.sp1"
        assert nodump.status == "nodump" and nodump.crc32 is None
        assert disk.kind == "disk" and disk.sha1 == "d" * 40 and disk.size is None


class TestErrors:
    def test_malformed_xml(self, tmp_path: Path) -> None:
        bad = _write(tmp_path, "bad.dat", "<datafile><game name='x'>")
        with pytest.raises(DatParseError):
            list(iter_dat(bad))
        with pytest.raises(DatParseError):
            read_header(_write(tmp_path, "bad2.dat", "<datafile><header><name>x</header>"))

    def test_header_falls_back_to_file_name(self, tmp_path: Path) -> None:
        p = _write(tmp_path, "plain.dat", "<datafile><game name='a'/></datafile>")
        assert read_header(p).name == "plain"
