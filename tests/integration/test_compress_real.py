"""
Compressão com as ferramentas reais (WO-001 T3b). Pulado se a ferramenta não existe.

No CI o job de integração instala chdman (mame-tools).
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
@pytest.mark.skipif(shutil.which("chdman") is None, reason="chdman não instalado")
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
    assert not iso.exists()  # foi para a lixeira só depois do chdman verify
    assert not list(chd.parent.glob(".emupipeline-partial-*"))

    (run,) = list_runs(tmp_project)
    restore(tmp_project, run.run_id)
    assert file_sha256(iso) == digest


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("chdman") is None, reason="chdman não instalado")
def test_reverify_redoes_a_corrupt_chd(config_factory, tmp_project: Path) -> None:
    from emupipeline.core.context import run_overrides

    config_factory()
    iso = _iso(tmp_project / "source" / "roms" / "ps2" / "game.iso")
    chd = iso.with_suffix(".chd")
    chd.write_bytes(b"MComprHD" + b"\0" * 500)  # CHD quebrado de uma execução antiga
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
@pytest.mark.skipif(shutil.which("maxcso") is None, reason="maxcso não instalado")
def test_zso_with_real_maxcso(config_factory, tmp_project: Path) -> None:
    """psp_format: zso usava --zst, que o maxcso não aceita."""
    config_factory({"compress": {"psp_format": "zso", "verify_level": "full"}})
    iso = _iso(tmp_project / "source" / "roms" / "psp" / "game.iso")
    from emupipeline.steps.step_compress import RomCompressor

    rc = RomCompressor(mode=ExecutionMode.NORMAL)
    rc.run()
    out = iso.with_suffix(".zso")
    assert rc.get_stats().get("compressed") == 1, rc.get_stats()
    assert out.read_bytes()[:4] == b"ZISO"


def _disc(path: Path, magic: bytes, at: int, size: int) -> Path:
    """Imagem com o cabeçalho que o Dolphin reconhece (GameCube ou Wii); o resto é aleatório."""
    data = bytearray(os.urandom(size))
    data[:0x440] = bytes(0x440)
    data[:6] = b"GTST01"
    data[at : at + 4] = magic
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("dolphin-tool") is None, reason="dolphin-tool não instalado")
@pytest.mark.parametrize("method", ["zstd", "bzip2", "lzma", "lzma2", "none"])
def test_rvz_with_real_dolphin_tool(config_factory, tmp_project: Path, method: str) -> None:
    """RVZ: a ISO só sai depois de conferida, volta igual, e o RVZ devolve a mesma ISO."""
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
@pytest.mark.skipif(shutil.which("dolphin-tool") is None, reason="dolphin-tool não instalado")
def test_wii_disc(config_factory, tmp_project: Path) -> None:
    from emupipeline.steps.step_compress import RomCompressor

    config_factory()
    iso = _disc(tmp_project / "source" / "roms" / "wii" / "game.iso", _WII, 0x18, 4 * 1024 * 1024)
    data = bytearray(iso.read_bytes())
    data[0x40000:0x50000] = bytes(0x10000)  # tabela de partições vazia
    iso.write_bytes(data)
    rc = RomCompressor(mode=ExecutionMode.NORMAL)
    rc.run()
    assert rc.get_stats().get("compressed") == 1, rc.get_stats()


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("dolphin-tool") is None, reason="dolphin-tool não instalado")
def test_a_corrupt_rvz_is_caught(config_factory, tmp_project: Path) -> None:
    """O `dolphin-tool verify` sai com 0 para este arquivo: a ISO sairia por um RVZ ruim."""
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
@pytest.mark.skipif(shutil.which("maxcso") is None, reason="maxcso não instalado")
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
@pytest.mark.skipif(shutil.which("dolphin-tool") is None, reason="dolphin-tool não instalado")
def test_dolphin_tool_does_not_crash(tmp_path: Path) -> None:
    """As versões 0.2603.4 a 0.2606.2 caem (SIGSEGV), conforme a pasta de uso (-u)."""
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
