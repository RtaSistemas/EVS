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
