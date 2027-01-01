"""
Compression with the real tools (WO-001 T3b). Skipped if the tool does not exist.

In the CI, the integration job installs chdman (mame-tools).
"""

from __future__ import annotations

import os
import shutil
from typing import TYPE_CHECKING

import pytest

from emupipeline.core.execution_mode import ExecutionMode
from emupipeline.core.hashing import file_sha256
from emupipeline.core.trash import list_runs, restore

if TYPE_CHECKING:
    from pathlib import Path


def _iso(path: Path, sectors: int = 600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(os.urandom(2048 * sectors))
    return path


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("chdman") is None, reason="chdman is not installed")
def test_chd_round_trip_with_chdman_verify(config_factory, tmp_project: Path) -> None:
    config_factory({"compress": {"delete_original": True}})
    iso = _iso(tmp_project / "source" / "roms" / "ps2" / "game.iso")
    digest = file_sha256(iso)
    from emupipeline.steps.step_compress import RomCompressor

    rc = RomCompressor(mode=ExecutionMode.NORMAL)
    rc.run()

    chd = iso.with_suffix(".chd")
    assert rc.get_stats().get("compressed") == 1, rc.get_stats()
    assert chd.exists()
    assert not iso.exists()  # it went to the kept files only after the chdman verify
    assert not list(chd.parent.glob(".emupipeline-partial-*"))

    (run,) = list_runs(tmp_project)
    restore(tmp_project, run.run_id)
    assert file_sha256(iso) == digest


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("chdman") is None, reason="chdman is not installed")
def test_reverify_redoes_a_corrupt_chd(config_factory, tmp_project: Path) -> None:
    from emupipeline.core.context import run_overrides

    config_factory()
    iso = _iso(tmp_project / "source" / "roms" / "ps2" / "game.iso")
    chd = iso.with_suffix(".chd")
    chd.write_bytes(b"MComprHD" + b"\0" * 500)  # broken CHD of an old run
    from emupipeline.steps.step_compress import RomCompressor

    rc = RomCompressor(mode=ExecutionMode.NORMAL)
    with run_overrides(reverify=True):
        rc.run()
    stats = rc.get_stats()
    assert stats.get("reverified_bad") == 1, stats
    assert stats.get("compressed") == 1, stats
    from emupipeline.core import verify

    assert verify.chd(chd)


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("maxcso") is None, reason="maxcso is not installed")
def test_zso_with_real_maxcso(config_factory, tmp_project: Path) -> None:
    """psp_format: zso used --zst, which maxcso does not accept."""
    config_factory({"compress": {"psp_format": "zso", "verify_level": "full"}})
    iso = _iso(tmp_project / "source" / "roms" / "psp" / "game.iso")
    from emupipeline.steps.step_compress import RomCompressor

    rc = RomCompressor(mode=ExecutionMode.NORMAL)
    rc.run()
    out = iso.with_suffix(".zso")
    assert rc.get_stats().get("compressed") == 1, rc.get_stats()
    assert out.read_bytes()[:4] == b"ZISO"


def _disc(path: Path, magic: bytes, at: int, size: int) -> Path:
    """Image with the header that Dolphin recognizes (GameCube or Wii); the other bytes are random."""
    data = bytearray(os.urandom(size))
    data[:0x440] = bytes(0x440)
    data[:6] = b"GTST01"
    data[at : at + 4] = magic
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("dolphin-tool") is None, reason="dolphin-tool is not installed")
@pytest.mark.parametrize("method", ["zstd", "bzip2", "lzma", "lzma2", "none"])
def test_rvz_with_real_dolphin_tool(config_factory, tmp_project: Path, method: str) -> None:
    """RVZ: the ISO goes out only after the check, comes back equal, and the RVZ gives the same ISO."""
    from emupipeline.core.exec import run
    from emupipeline.steps.step_compress import RomCompressor

    config_factory({"compress": {"delete_original": True, "rvz_compression": method}})
    iso = _disc(tmp_project / "source" / "roms" / "gc" / "game.iso",
                b"\xc2\x33\x9f\x3d", 0x1C, 4 * 1024 * 1024)  # fmt: skip
    digest = file_sha256(iso)
    rc = RomCompressor(mode=ExecutionMode.NORMAL)
    rc.run()
    rvz = iso.with_suffix(".rvz")
    assert rc.get_stats().get("compressed") == 1, rc.get_stats()
    assert rvz.read_bytes()[:4] == b"RVZ\x01" and not iso.exists()

    back = tmp_project / "volta.iso"
    done = run(
        ["dolphin-tool", "convert", "-i", str(rvz), "-o", str(back), "-f", "iso"], timeout=60
    )
    assert done.returncode == 0, done.stderr
    assert file_sha256(back) == digest

    (kept,) = list_runs(tmp_project)
    restore(tmp_project, kept.run_id)
    assert file_sha256(iso) == digest


_WII = b"\x5d\x1c\x9e\xa3"


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("dolphin-tool") is None, reason="dolphin-tool is not installed")
def test_wii_disc(config_factory, tmp_project: Path) -> None:
    from emupipeline.steps.step_compress import RomCompressor

    config_factory()
    iso = _disc(tmp_project / "source" / "roms" / "wii" / "game.iso", _WII, 0x18, 4 * 1024 * 1024)
    data = bytearray(iso.read_bytes())
    data[0x40000:0x50000] = bytes(0x10000)  # empty partition table
    iso.write_bytes(data)
    rc = RomCompressor(mode=ExecutionMode.NORMAL)
    rc.run()
    assert rc.get_stats().get("compressed") == 1, rc.get_stats()


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("dolphin-tool") is None, reason="dolphin-tool is not installed")
def test_a_corrupt_rvz_is_caught(config_factory, tmp_project: Path) -> None:
    """`dolphin-tool verify` ends with 0 for this file: a bad RVZ would replace the ISO."""
    from emupipeline.core import verify
    from emupipeline.steps.step_compress import RomCompressor

    config_factory()
    iso = _disc(tmp_project / "source" / "roms" / "gc" / "game.iso",
                b"\xc2\x33\x9f\x3d", 0x1C, 4 * 1024 * 1024)  # fmt: skip
    RomCompressor(mode=ExecutionMode.NORMAL).run()
    rvz = iso.with_suffix(".rvz")
    assert verify.disc_image("rvz", rvz, iso)
    data = bytearray(rvz.read_bytes())
    data[len(data) // 2] ^= 0xFF
    rvz.write_bytes(data)
    assert not verify.disc_image("rvz", rvz, iso)


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("maxcso") is None, reason="maxcso is not installed")
@pytest.mark.parametrize("fmt", ["cso", "zso"])
def test_psp_original_leaves_only_after_the_check(
    config_factory, tmp_project: Path, fmt: str
) -> None:
    from emupipeline.core.exec import run
    from emupipeline.steps.step_compress import RomCompressor

    config_factory({"compress": {"delete_original": True, "psp_format": fmt}})
    iso = _iso(tmp_project / "source" / "roms" / "psp" / "game.iso")
    digest = file_sha256(iso)
    rc = RomCompressor(mode=ExecutionMode.NORMAL)
    rc.run()
    out = iso.with_suffix(f".{fmt}")
    assert rc.get_stats().get("compressed") == 1, rc.get_stats()
    assert out.is_file() and not iso.exists()

    back = tmp_project / "volta.iso"
    done = run(["maxcso", "--decompress", str(out), "-o", str(back)], timeout=60)
    assert done.returncode == 0, done.stderr
    assert file_sha256(back) == digest

    (kept,) = list_runs(tmp_project)
    restore(tmp_project, kept.run_id)
    assert file_sha256(iso) == digest


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("dolphin-tool") is None, reason="dolphin-tool is not installed")
def test_dolphin_tool_does_not_crash(tmp_path: Path) -> None:
    """The versions 0.2603.4 to 0.2606.2 crash (SIGSEGV), depending on the user folder (-u)."""
    from emupipeline.core.exec import run

    iso = _disc(tmp_path / "g.iso", b"\xc2\x33\x9f\x3d", 0x1C, 4 * 1024 * 1024)
    codes = set()
    for i in range(12):
        user = tmp_path / ("u" * (i + 1))
        base = ["dolphin-tool", "convert", "-i", str(iso), "-o", str(tmp_path / f"{i}.rvz")]
        done = run([*base, "-f", "rvz", "-b", "131072", "-c", "zstd", "-l", "5", "-u", str(user)],
                   timeout=60)  # fmt: skip
        codes.add(done.returncode)
    assert codes == {0}


def _raw_cd(sectors: int) -> bytes:
    """Raw sectors (2352 bytes) of a data CD, mode 2."""
    sync = b"\0" + b"\xff" * 10 + b"\0"
    return b"".join(sync + bytes([0, 2, n % 75, 2]) + os.urandom(2336) for n in range(sectors))


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("chdman") is None, reason="chdman is not installed")
@pytest.mark.parametrize("sheet", [None, b"\xef\xbb\xbf"])
def test_what_chdman_cannot_take_directly(config_factory, tmp_project: Path, sheet) -> None:
    """A .bin without a .cue hangs chdman; it does not read a CUE of Windows (BOM, uppercase)."""
    import subprocess

    config_factory({"compress": {"timeout_min": 1}})
    folder = tmp_project / "source" / "roms" / "psx"
    folder.mkdir(parents=True)
    data = _raw_cd(600)
    (folder / "game.bin").write_bytes(data)
    if sheet is not None:
        lines = b'FILE "GAME.BIN" BINARY\r\n  TRACK 01 MODE2/2352\r\n    INDEX 01 00:00:00\r\n'
        (folder / "game.cue").write_bytes(sheet + lines)
    from emupipeline.steps.step_compress import RomCompressor

    rc = RomCompressor(mode=ExecutionMode.NORMAL)
    rc.run()
    assert rc.get_stats().get("compressed") == 1, rc.get_stats()
    out = tmp_project / "volta.bin"
    cue = tmp_project / "volta.cue"
    subprocess.run(
        [
            shutil.which("chdman") or "",
            "extractcd",
            "-i",
            folder / "game.chd",
            "-o",
            cue,
            "-ob",
            out,
        ],
        check=True,
        capture_output=True,
    )
    assert out.read_bytes() == data


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("chdman") is None, reason="chdman is not installed")
@pytest.mark.parametrize("codec", ["zstd", "chdman"])
def test_psp_as_chd(config_factory, tmp_project: Path, codec: str) -> None:
    from emupipeline.core import verify

    config_factory({"compress": {"psp_format": "chd", "dvd_codec": codec}})
    iso = _iso(tmp_project / "source" / "roms" / "psp" / "game.iso")
    from emupipeline.steps.step_compress import RomCompressor

    rc = RomCompressor(mode=ExecutionMode.NORMAL)
    rc.run()
    assert rc.get_stats().get("compressed") == 1, rc.get_stats()
    chd = iso.with_suffix(".chd")
    assert verify.chd(chd, iso) == verify.Verified("same disc as the source (SHA-1)")
    other = _iso(tmp_project / "other.iso")
    assert verify.chd(chd, other) == verify.Failed(
        "the disc in the CHD is different from the source"
    )
