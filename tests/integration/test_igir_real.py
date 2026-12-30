"""
Organizar ROMs (step 2) com o igir de verdade.

Os testes de unidade simulam o igir e aceitavam opções que ele não tem: o step falhava
sempre ("Unknown command: USA"). Sem o igir instalado, é pulado (o CI instala).
"""

from __future__ import annotations

import shutil
import zipfile
import zlib
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("igir") is None, reason="igir não instalado"),
]

GAMES = {"sf2": ("sf2.bin", b"STREET", ""), "sf2ce": ("ce.bin", b"CHAMP", "sf2")}


@pytest.fixture
def roms(tmp_project: Path) -> Path:
    """Dois zips com o nome trocado e o DAT que os reconhece pelo conteúdo."""
    folder = tmp_project / "source" / "roms"
    xml = '<?xml version="1.0"?><datafile><header><name>T</name><version>1</version></header>'
    for name, (rom, data, parent) in GAMES.items():
        with zipfile.ZipFile(folder / f"baixado {name}.zip", "w") as zf:
            zf.writestr(rom, data)
        clone = f' cloneof="{parent}" romof="{parent}"' if parent else ""
        xml += (
            f'<game name="{name}"{clone}><description>{name}</description>'
            f'<rom name="{rom}" size="{len(data)}" crc="{zlib.crc32(data):08x}"/></game>'
        )
    (tmp_project / "dats").mkdir(exist_ok=True)
    dat = tmp_project / "dats" / "t.dat"
    dat.write_text(xml + "</datafile>", encoding="utf-8")
    return dat


def _run(config_factory: Any, dat: Path, **roms_cfg: Any) -> tuple[dict[str, int], list[str]]:
    from emupipeline.steps.step_rom_manager import RomManager

    cfg = config_factory(
        {"roms": {"enable_igir": True, **roms_cfg}, "paths": {"dat_file": str(dat)}}
    )
    step = RomManager()
    step.run()
    out = cfg.get("paths", "output_roms")
    return step.get_stats(), sorted(p.name for p in out.rglob("*.zip"))


@pytest.mark.parametrize("merge", ["nonmerged", "split"])
def test_roms_get_their_names_from_the_dat(config_factory: Any, roms: Path, merge: str) -> None:
    stats, names = _run(config_factory, roms, merge_mode=merge, exclude_clones=False)
    assert stats == {"success": 1}
    assert names == ["sf2.zip", "sf2ce.zip"]


def test_only_one_game_per_parent_without_clones(config_factory: Any, roms: Path) -> None:
    stats, names = _run(config_factory, roms, exclude_clones=True)
    assert stats == {"success": 1}
    assert len(names) == 1
