"""
Organizar ROMs (step rom_manager) com o igir de verdade (D30).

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
    pytest.mark.skipif(shutil.which("igir") is None, reason="igir is not installed"),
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
            _zip(folder / f"downloaded {name}.zip", held)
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


def _crcs(path: Path) -> set[int]:
    with zipfile.ZipFile(path) as zf:
        assert zf.testzip() is None
        return {i.CRC for i in zf.infolist()}


def _damage(path: Path) -> None:
    """Estraga o conteúdo; o índice do zip (com os CRCs) continua certo."""
    raw = bytearray(path.read_bytes())
    raw[36:39] = b"\0\0\0"
    path.write_bytes(raw)


def test_a_damaged_zip_is_not_copied(config_factory: Any, roms: Path, tmp_project: Path) -> None:
    """O igir confia no CRC escrito no zip: copiava o arquivo estragado como bom."""
    _damage(tmp_project / "source" / "roms" / "downloaded ffightu.zip")
    _damage(tmp_project / "source" / "roms" / "downloaded neogeo.zip")
    (tmp_project / "source" / "roms" / "empty.zip").write_bytes(b"")
    for mode in (ExecutionMode.DRY_RUN, ExecutionMode.NORMAL, ExecutionMode.NORMAL):
        stats, names = _run(config_factory, roms, mode)
        assert stats["skipped_corrupt"] == 3
    # O clone que está bom entra no lugar do estragado.
    # A BIOS vem do samsho, que também a tem.
    assert names == ["ffightj.zip", "kof97.zip", "neogeo.zip", "samsho.zip", "sf2.zip"]


@pytest.mark.parametrize("content", ["old", "junk", "damaged"])
def test_a_wrong_file_in_the_output_is_replaced(
    config_factory: Any, roms: Path, tmp_project: Path, content: str
) -> None:
    """Uma ROM de outra versão (ou meio copiada) ficava na saída, contada como boa."""
    _run(config_factory, roms)
    out = tmp_project / "output" / "roms"
    good, target = _crcs(out / "sf2.zip"), out / "sf2.zip"
    if content == "old":
        _zip(target, [("p.bin", b"VERSAO ANTIGA")])
    elif content == "junk":
        target.write_text("my file")
    else:
        _damage(target)
    wrong = target.read_bytes()
    _run(config_factory, roms, ExecutionMode.DRY_RUN)
    assert target.read_bytes() == wrong
    stats, _ = _run(config_factory, roms)
    assert _crcs(target) == good
    # O igir lê também a saída: o que está lá (e nos originais) não "ficou de fora".
    assert stats == {"in_library": 5, "replaced": 1, "skipped_clone": 2, "skipped_not_in_dat": 1}
    (kept,) = (out / ".emupipeline-original").rglob("sf2.zip")
    assert kept.read_bytes() == wrong


@pytest.mark.parametrize("merge", ["nonmerged", "split", "merged"])
def test_a_good_output_is_never_replaced(config_factory: Any, roms: Path, merge: str) -> None:
    for _ in range(2):
        stats, _names = _run(config_factory, roms, merge_mode=merge, exclude_clones=False)
        assert "replaced" not in stats and "error" not in stats


def test_a_game_without_its_disk(config_factory: Any, roms: Path, tmp_project: Path) -> None:
    """O zip está certo, falta o CHD: dizer "conteúdo diferente" mandava baixar o zip de novo."""
    _zip(tmp_project / "source" / "roms" / "kinst.zip", [("ki.u98", b"KI")])
    crc = f"{zlib.crc32(b'KI'):08x}"
    game = (
        '<game name="kinst" sourcefile="midway/d.cpp"><description>KI</description>'
        f'<rom name="ki.u98" size="2" crc="{crc}"/><disk name="kinst" sha1="{"ab" * 20}"/></game>'
    )
    roms.write_text(roms.read_text("utf-8").replace("</datafile>", game + "</datafile>"), "utf-8")
    stats, names = _run(config_factory, roms)
    assert stats["skipped_no_disk"] == 1 and "skipped_mismatch" not in stats
    assert "kinst.zip" not in names


def test_what_stays_out_has_the_right_reason(
    config_factory: Any, roms: Path, tmp_project: Path
) -> None:
    folder = tmp_project / "source" / "roms"
    _zip(folder / "other copy.zip", GAMES["sf2"][2])
    _zip(folder / "one part.zip", [("f.bin", b"FF")])
    stats, _ = _run(config_factory, roms)
    assert (stats["skipped_duplicate"], stats["skipped_mismatch"]) == (1, 1)
    assert stats["skipped_not_in_dat"] == 1


def test_a_latin1_name_is_told(config_factory: Any, roms: Path, tmp_project: Path) -> None:
    """O igir não abre esse nome: a ROM sumia sem uma palavra, com ✓."""
    folder = tmp_project / "source" / "roms"
    (folder / "downloaded sf2.zip").rename(folder / "A\udce7\udce3o.zip")
    stats, names = _run(config_factory, roms)
    assert stats["skipped_name"] == 1 and "sf2.zip" not in names
