"""Fixtures for the tests of the catalog."""

from __future__ import annotations

import hashlib
import struct
import zipfile
import zlib
from typing import TYPE_CHECKING, Any

import pytest

from emupipeline.catalog.db import connect

if TYPE_CHECKING:
    from pathlib import Path

TETRIS = b"TETRIS" * 1000
TRACK = b"\0" * 2352 * 10
CHD_SHA1 = "e" * 40


def crc(data: bytes) -> str:
    """CRC32 in lowercase hex with 8 digits."""
    return f"{zlib.crc32(data):08x}"


def sha1(data: bytes) -> str:
    """SHA1 in lowercase hex."""
    return hashlib.sha1(data, usedforsecurity=False).hexdigest()


def make_chd(path: Path, version: int = 5, digest: str = CHD_SHA1) -> Path:
    """Make a file with a correct CHD header for the requested version."""
    offsets = {3: 80, 4: 48, 5: 84}
    lengths = {3: 120, 4: 108, 5: 124}
    header = bytearray(124)
    header[:8] = b"MComprHD"
    header[8:16] = struct.pack(">II", lengths.get(version, 124), version)
    if version in offsets:
        header[offsets[version] : offsets[version] + 20] = bytes.fromhex(digest)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(header) + b"payload")
    return path


def make_zip(path: Path, members: dict[str, bytes]) -> Path:
    """Make a zip with the given files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


def write_dat(path: Path, name: str, games: dict[str, list[tuple[str, bytes]]]) -> Path:
    """Logiqx DAT with one <rom> for each file, with the real size, CRC32, and SHA1."""
    body = []
    for game, roms in games.items():
        rom_xml = "".join(
            f'<rom name="{rn}" size="{len(data)}" crc="{crc(data)}" sha1="{sha1(data)}"/>'
            for rn, data in roms
        )
        body.append(f'<game name="{game}"><description>{game}</description>{rom_xml}</game>')
    path.write_text(
        f'<?xml version="1.0"?><datafile><header><name>{name}</name>'
        f"<version>1</version></header>{''.join(body)}</datafile>",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def conn(tmp_path: Path) -> Any:
    """New catalog in tmp_path."""
    c = connect(tmp_path / "catalog.db")
    yield c
    c.close()


@pytest.fixture
def library(tmp_path: Path) -> Path:
    """
    SD card with the layout of EmuDeck:

        sd/Emulation/roms/gb/Tetris (World).zip
        sd/Emulation/roms/PS1/Game.cue + Game (Track 1).bin
        sd/Emulation/roms/snes/Hack.sfc
        sd/Emulation/roms/media/cover.png      (ignored)
        sd/Emulation/roms/gb/notes.txt         (ignored)
    """
    roms = tmp_path / "sd" / "Emulation" / "roms"
    make_zip(roms / "gb" / "Tetris (World).zip", {"Tetris (World).gb": TETRIS})
    (roms / "PS1").mkdir(parents=True)
    (roms / "PS1" / "Game (Track 1).bin").write_bytes(TRACK)
    (roms / "PS1" / "Game.cue").write_text(
        'FILE "Game (Track 1).bin" BINARY\n  TRACK 01 MODE2/2352\n', encoding="utf-8"
    )
    (roms / "snes").mkdir()
    (roms / "snes" / "Hack.sfc").write_bytes(b"HACK" * 500)
    (roms / "media").mkdir()
    (roms / "media" / "cover.png").write_bytes(b"png")
    (roms / "gb" / "notes.txt").write_text("x", encoding="utf-8")
    return tmp_path / "sd"
