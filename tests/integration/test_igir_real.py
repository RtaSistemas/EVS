"""
Organizar ROMs (step 2) com o igir de verdade (D30).

Os testes de unidade simulam o igir; aqui as mesmas regras passam pelo programa real.
Sem o igir instalado, é pulado (o CI instala).
"""

from __future__ import annotations

import shutil
import zipfile
import zlib
from typing import TYPE_CHECKING, Any

import pytest

from emupipeline.core.execution_mode import ExecutionMode

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("igir") is None, reason="igir não instalado"),
]

# nome: (título, atributos, ROMs do DAT, ROMs no zip do usuário ou None)
BIOS, SHARED = ("sp1.rom", b"BIOS" * 9), ("s.bin", b"shared" * 9)
GAMES: dict[str, Any] = {
    "neogeo": ("Neo Geo", 'isbios="yes"', [BIOS], [BIOS]),
    "kof97": ("KOF 97", 'romof="neogeo"', [BIOS, ("k.bin", b"kof97")], [("k.bin", b"kof97")]),
    "samsho": ("Samurai", 'romof="neogeo"', [BIOS, ("a.bin", b"sam")], [BIOS, ("a.bin", b"sam")]),
    "sf2": ("SF II (Japan)", "", [("p.bin", b"STREET"), SHARED], [("p.bin", b"STREET"), SHARED]),
    "sf2ce": ("SF II CE (World)", 'cloneof="sf2" romof="sf2"', [("c.bin", b"CHAMP"), SHARED],
              [("c.bin", b"CHAMP"), SHARED]),
    "ffight": ("Final Fight (World)", "", [("f.bin", b"FF"), SHARED], None),
    "ffightj": ("Final Fight (Japan)", 'cloneof="ffight" romof="ffight"',
                [("j.bin", b"FFJ"), SHARED], [("j.bin", b"FFJ"), SHARED]),
    "ffightu": ("Final Fight (US)", 'cloneof="ffight" romof="ffight"',
                [("u.bin", b"FFU"), SHARED], [("u.bin", b"FFU"), SHARED]),
}  # fmt: skip


@pytest.fixture
def roms(tmp_project: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Uma pasta de ROMs como as de verdade, com o DAT que as reconhece."""
    folder = tmp_project / "source" / "roms"
    xml = "<datafile><header><name>T</name></header>"
    for name, (title, attrs, listed, held) in GAMES.items():
        driver = "neogeo" if BIOS in listed else "capcom"
        xml += f'<game name="{name}" {attrs} sourcefile="{driver}/d.cpp">'
        xml += f"<description>{title}</description>"
        for rom, data in listed:
            merge = f' merge="{rom}"' if (rom, data) in (BIOS, SHARED) and "of=" in attrs else ""
            xml += f'<rom name="{rom}" size="{len(data)}" crc="{zlib.crc32(data):08x}"{merge}/>'
        # Nunca extraído da placa: ninguém tem, e o igir recusava o jogo por isso.
        xml += '<rom name="pal.jed" size="4096" status="nodump"/>'
        xml += "</game>"
        if held is not None:
            _zip(folder / f"baixado {name}.zip", held)
    _zip(folder / "homebrew.zip", [("h", b"hb")])
    # Um original que outro step guardou: não é da biblioteca.
    kept = folder / ".emupipeline-original" / "r1"
    kept.mkdir(parents=True)
    _zip(kept / "ffight.zip", GAMES["ffight"][2])
    dat = tmp_project / "dats" / "t.dat"
    dat.write_text(xml + "</datafile>", encoding="utf-8")
    monkeypatch.chdir(tmp_project)
    return dat


def _zip(path: Path, files: list[tuple[str, bytes]]) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files:
            zf.writestr(name, data)


def _run(
    config_factory: Any, dat: Path, mode: ExecutionMode = ExecutionMode.NORMAL, **roms_cfg: Any
) -> tuple[dict[str, int], list[str]]:
    from emupipeline.steps.step_rom_manager import RomManager

    cfg = config_factory(
        {"roms": {"enable_igir": True, **roms_cfg}, "paths": {"dat_file": str(dat)}}
    )
    step = RomManager(mode=mode)
    step.run()
    out = cfg.get("paths", "output_roms")
    return step.get_stats(), sorted(p.relative_to(out).as_posix() for p in out.rglob("*.zip"))


def test_one_game_per_family_and_always_the_bios(
    config_factory: Any, roms: Path, tmp_project: Path
) -> None:
    stats, names = _run(config_factory, roms, filter_regions="WORLD,USA")
    # sf2 (principal) vence o clone; sem ffight, fica o clone da região preferida.
    assert names == ["ffightu.zip", "kof97.zip", "neogeo.zip", "samsho.zip", "sf2.zip"]
    assert stats == {"in_library": 5, "skipped_clone": 2, "skipped_not_in_dat": 1}
    assert not (tmp_project / "igir.cache").exists()
    assert (tmp_project / ".cache" / "igir.cache").is_file()


@pytest.mark.parametrize("merge", ["nonmerged", "split"])
def test_all_clones(config_factory: Any, roms: Path, merge: str) -> None:
    stats, names = _run(config_factory, roms, merge_mode=merge, exclude_clones=False)
    assert names == sorted(f"{name}.zip" for name in GAMES if name != "ffight")
    assert stats == {"in_library": 7, "skipped_not_in_dat": 1}


def test_dry_run_tells_the_same_and_writes_nothing(
    config_factory: Any, roms: Path, tmp_project: Path
) -> None:
    stats, names = _run(config_factory, roms, ExecutionMode.DRY_RUN)
    assert stats == {"dry_run": 5, "skipped_clone": 2, "skipped_not_in_dat": 1}
    assert names == [] and not list(tmp_project.rglob("igir.cache"))


def test_a_folder_per_driver(config_factory: Any, roms: Path) -> None:
    _, names = _run(config_factory, roms, organize_subfolders=True)
    assert names == ["capcom/ffightu.zip", "capcom/sf2.zip",
                     "neogeo/kof97.zip", "neogeo/neogeo.zip", "neogeo/samsho.zip"]  # fmt: skip
