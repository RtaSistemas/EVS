"""Tests for emupipeline.catalog.identify."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from emupipeline.catalog import identify as ident
from emupipeline.catalog.identify import (
    QUICK_SPAN,
    identify,
    kind_of,
    parse_7z_listing,
    read_index_refs,
)

from .conftest import CHD_SHA1, TETRIS, crc, make_chd, make_zip, sha1

BIG = 10**9


class TestKindOf:
    @pytest.mark.parametrize(
        ("name", "kind"),
        [
            ("a.zip", "archive"),
            ("a.7Z", "archive"),
            ("a.chd", "chd"),
            ("a.cue", "index"),
            ("a.gdi", "index"),
            ("a.m3u", "playlist"),
            ("a.rvz", "opaque"),
            ("a.cso", "opaque"),
            ("a.sfc", "raw"),
            ("a.iso", "raw"),
        ],
    )
    def test_extension(self, name: str, kind: str) -> None:
        assert kind_of(Path(name)) == kind


class TestZip:
    def test_members_from_central_directory(self, tmp_path: Path) -> None:
        z = make_zip(tmp_path / "t.zip", {"t.gb": TETRIS, "dir/b.bin": b"b"})
        r = identify(z, full_hash_max_bytes=BIG)
        assert r.kind == "archive" and r.hash_quality == "header" and r.error is None
        assert {(m.name, m.size, m.crc32) for m in r.members} == {
            ("t.gb", len(TETRIS), crc(TETRIS)),
            ("dir/b.bin", 1, crc(b"b")),
        }
        assert r.hashed_bytes == 0  # it did not read the contents

    def test_broken_zip_falls_back_to_file_hash(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.zip"
        bad.write_bytes(b"not a zip")
        r = identify(bad, full_hash_max_bytes=BIG)
        assert r.kind == "archive"
        assert r.sha1 == sha1(b"not a zip")
        assert "cannot read the zip" in (r.error or "")


class TestNeverRaises:
    """identify() never raises: a strange file becomes an error of the file, not of the batch."""

    def test_zip_with_an_invalid_utf8_name(self, tmp_path: Path) -> None:
        import zipfile

        bad = tmp_path / "strange.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("x.gb", b"rom")
        raw = bytearray(bad.read_bytes())
        # Mark the name as UTF-8 (bit 11) and replace it with bytes that are not correct UTF-8.
        for header, flag_at, name_at in ((b"PK\x03\x04", 6, 30), (b"PK\x01\x02", 8, 46)):
            i = raw.find(header)
            raw[i + flag_at + 1] |= 0x08  # bit 11 (0x0800): name in UTF-8
            raw[i + name_at : i + name_at + 4] = b"\xff\xfe.g"
        bad.write_bytes(bytes(raw))
        report = identify(bad, full_hash_max_bytes=BIG)
        assert report.error and "UnicodeDecodeError" in report.error

    def test_any_unexpected_error_is_reported(self, tmp_path: Path) -> None:
        rom = tmp_path / "a.zip"
        rom.write_bytes(b"x")
        with patch.object(ident, "_read_zip", side_effect=RuntimeError("library failed")):
            report = identify(rom, full_hash_max_bytes=BIG)
        assert report.error == "RuntimeError: library failed"


class Test7z:
    LISTING = (
        "Path = folder\nFolder = +\nSize = 0\n\n"
        "Path = folder/game.bin\nFolder = -\nSize = 6000\nCRC = 1A2B3C4D\n\n"
        "Path = empty.bin\nSize = 0\nCRC = \n"
    )

    def test_parse_listing(self) -> None:
        members = parse_7z_listing(self.LISTING)
        assert [(m.name, m.size, m.crc32) for m in members] == [
            ("folder/game.bin", 6000, "1a2b3c4d"),
            ("empty.bin", 0, None),
        ]

    def test_archive_header_block_is_skipped(self) -> None:
        text = "Path = x.7z\nType = 7z\nSize = 10\n\nPath = a\nSize = 1\nCRC = 00000001\n"
        assert [m.name for m in parse_7z_listing(text)] == ["a"]

    def test_reads_with_7z_binary(self, tmp_path: Path) -> None:
        f = tmp_path / "g.7z"
        f.write_bytes(b"7z")
        done = MagicMock(returncode=0, stdout=self.LISTING, stderr="")
        with (
            patch.object(ident, "seven_zip_binary", return_value="/usr/bin/7z"),
            patch("emupipeline.core.exec.subprocess.run", return_value=done) as run,
        ):
            r = identify(f, full_hash_max_bytes=BIG)
        assert run.call_args[0][0][:4] == ["/usr/bin/7z", "l", "-slt", "-ba"]
        assert len(r.members) == 2 and r.hash_quality == "header"

    def test_without_7z_hashes_the_file(self, tmp_path: Path) -> None:
        f = tmp_path / "g.7z"
        f.write_bytes(b"7zdata")
        with patch.object(ident, "seven_zip_binary", return_value=None):
            r = identify(f, full_hash_max_bytes=BIG)
        assert r.members == [] and r.sha1 == sha1(b"7zdata")
        assert "7-Zip" in (r.error or "")

    def test_7z_failure_and_timeout(self, tmp_path: Path) -> None:
        f = tmp_path / "g.7z"
        f.write_bytes(b"x")
        failed = MagicMock(returncode=2, stdout="", stderr="ERROR: bad archive")
        with (
            patch.object(ident, "seven_zip_binary", return_value="7z"),
            patch("emupipeline.core.exec.subprocess.run", return_value=failed),
        ):
            assert "bad archive" in (identify(f, full_hash_max_bytes=BIG).error or "")
        with (
            patch.object(ident, "seven_zip_binary", return_value="7z"),
            patch(
                "emupipeline.core.exec.subprocess.run",
                side_effect=subprocess.TimeoutExpired("7z", 1),
            ),
        ):
            assert "too much time" in (identify(f, full_hash_max_bytes=BIG).error or "")

    def test_binary_lookup(self) -> None:
        with patch("shutil.which", side_effect=lambda n: "/x/7z" if n == "7z" else None):
            assert ident.seven_zip_binary() == "/x/7z"  # 7zz missing: accepts the other name 7z


class TestChd:
    @pytest.mark.parametrize("version", [3, 4, 5])
    def test_sha1_from_header(self, tmp_path: Path, version: int) -> None:
        r = identify(make_chd(tmp_path / "g.chd", version), full_hash_max_bytes=BIG)
        assert (r.kind, r.sha1, r.hash_quality, r.error) == ("chd", CHD_SHA1, "header", None)

    def test_zero_sha1_is_none(self, tmp_path: Path) -> None:
        r = identify(make_chd(tmp_path / "g.chd", 5, "0" * 40), full_hash_max_bytes=BIG)
        assert r.sha1 is None and r.hash_quality == "none"

    def test_not_a_chd(self, tmp_path: Path) -> None:
        f = tmp_path / "g.chd"
        f.write_bytes(b"garbage" * 30)
        assert "not a CHD" in (identify(f, full_hash_max_bytes=BIG).error or "")

    def test_unsupported_version(self, tmp_path: Path) -> None:
        r = identify(make_chd(tmp_path / "g.chd", 2), full_hash_max_bytes=BIG)
        assert "version" in (r.error or "")


class TestRawAndOpaque:
    def test_small_raw_gets_full_hash(self, tmp_path: Path) -> None:
        f = tmp_path / "t.gb"
        f.write_bytes(TETRIS)
        r = identify(f, full_hash_max_bytes=BIG)
        assert (r.crc32, r.sha1, r.hash_quality) == (crc(TETRIS), sha1(TETRIS), "full")
        assert r.hashed_bytes == len(TETRIS)

    def test_large_raw_gets_quick_fingerprint(self, tmp_path: Path) -> None:
        f = tmp_path / "big.iso"
        f.write_bytes(b"a" * (2 * QUICK_SPAN + 10))
        r = identify(f, full_hash_max_bytes=100)
        assert r.hash_quality == "quick" and r.fingerprint and r.sha1 is None
        assert r.hashed_bytes == 2 * QUICK_SPAN

    def test_force_full_overrides_limit(self, tmp_path: Path) -> None:
        f = tmp_path / "big.iso"
        f.write_bytes(b"a" * (2 * QUICK_SPAN + 10))
        r = identify(f, full_hash_max_bytes=100, force_full=True)
        assert r.hash_quality == "full" and r.sha1
        # The quick one also: the other device can have only this one.
        assert r.fingerprint == identify(f, full_hash_max_bytes=100).fingerprint
        small = tmp_path / "s.iso"
        small.write_bytes(b"s")
        assert identify(small, full_hash_max_bytes=0, force_full=True).fingerprint is None

    def test_opaque_is_quick_by_default(self, tmp_path: Path) -> None:
        f = tmp_path / "g.rvz"
        f.write_bytes(b"r" * (2 * QUICK_SPAN + 1))
        r = identify(f, full_hash_max_bytes=BIG)
        assert (r.kind, r.hash_quality) == ("opaque", "quick")
        assert identify(f, full_hash_max_bytes=BIG, force_full=True).hash_quality == "full"

    def test_same_content_same_fingerprint(self, tmp_path: Path) -> None:
        a, b = tmp_path / "a.rvz", tmp_path / "b.rvz"
        data = b"x" * (3 * QUICK_SPAN)
        a.write_bytes(data)
        b.write_bytes(data)
        fa = identify(a, full_hash_max_bytes=0).fingerprint
        assert fa == identify(b, full_hash_max_bytes=0).fingerprint

    def test_unreadable_file_reports_error(self, tmp_path: Path) -> None:
        r = identify(tmp_path / "missing.sfc", full_hash_max_bytes=BIG)
        assert r.error and "FileNotFoundError" in r.error


class TestIndexFiles:
    def test_cue_refs_and_hash(self, tmp_path: Path) -> None:
        cue = tmp_path / "g.cue"
        cue.write_text('FILE "Track 1.bin" BINARY\nFILE Track2.bin BINARY\n', encoding="utf-8")
        r = identify(cue, full_hash_max_bytes=BIG)
        assert r.kind == "index" and r.hash_quality == "full"
        assert r.refs == ["Track 1.bin", "Track2.bin"]

    def test_gdi_refs(self, tmp_path: Path) -> None:
        gdi = tmp_path / "g.gdi"
        gdi.write_text(
            '3\n1 0 4 2352 track01.bin 0\n2 600 0 2352 "track 02.raw" 0\n\n', encoding="utf-8"
        )
        assert read_index_refs(gdi) == ["track01.bin", "track 02.raw"]

    def test_m3u_is_playlist_without_hash(self, tmp_path: Path) -> None:
        m3u = tmp_path / "g.m3u"
        m3u.write_text("# discs\nDisc 1.chd\nsub\\Disc 2.chd\n", encoding="utf-8")
        r = identify(m3u, full_hash_max_bytes=BIG)
        assert (r.kind, r.hash_quality, r.sha1) == ("playlist", "none", None)
        assert r.refs == ["Disc 1.chd", "sub/Disc 2.chd"]


class TestIgnoreList:
    def test_rom_extensions_are_never_ignored(self) -> None:
        from emupipeline.catalog.identify import DEFAULT_IGNORE_EXTS

        for ext in (".md", ".bin", ".iso", ".gb", ".sfc", ".nes", ".a26", ".32x", ".pce"):
            assert ext not in DEFAULT_IGNORE_EXTS
