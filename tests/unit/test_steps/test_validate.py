"""
Step validate_roms — RomValidator: the folder of ROMs compared with the DAT, by the contents.

The previous version compared only the names: a damaged zip counted as "Found".
"""

from __future__ import annotations

import csv
import zipfile
import zlib
from typing import TYPE_CHECKING, Any

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.steps.step_validate import RomValidator

if TYPE_CHECKING:
    from pathlib import Path

# name: (attributes, ROMs of the DAT as "name:contents", disc)
GAMES: dict[str, tuple[str, list[str], str]] = {
    "neogeo": ('isbios="yes"', ["sp1:bios"], ""),
    "kof97": ('romof="neogeo"', ["sp1:bios", "k:kof", "k2:kof2"], ""),
    "sf2": ("", ["s:sf2", "x:common"], ""),
    "sf2ce": ('cloneof="sf2" romof="sf2"', ["c:ce", "x:common"], ""),
    "kinst": ("", ["u:ki"], "kinst"),
    "mahjong_game": ("", ["m:mj"], ""),
}


class Env:
    def __init__(self, base: Path, config_factory: Any) -> None:
        self.base, self._config = base, config_factory
        self.roms = base / "source" / "roms"
        xml = ""
        for name, (attrs, files, disk) in GAMES.items():
            xml += f'<game name="{name}" {attrs}><description>T {name}</description>'
            for part in files:
                rom, data = part.split(":")
                merge = f' merge="{rom}"' if data in ("bios", "common") and "of=" in attrs else ""
                xml += f'<rom name="{rom}" crc="{zlib.crc32(data.encode()):08X}"{merge}/>'
            xml += f'<disk name="{disk}" sha1="ab"/>' if disk else ""
            xml += "</game>"
        (base / "dats" / "test.dat").write_text(f"<datafile>{xml}</datafile>", "utf-8")

    def rom(self, name: str, *parts: str) -> Path:
        path = self.roms / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w") as zf:
            for part in parts:
                rom, data = part.split(":")
                zf.writestr(rom, data)
        return path

    def run(self, mode: ExecutionMode = ExecutionMode.NORMAL, **roms: Any) -> dict[str, int]:
        self._config({"roms": {"blacklist": ["T mahjong"], **roms}})
        self.audit = AuditReport()
        step = RomValidator(mode=mode, audit=self.audit)
        step.run()
        return step.get_stats()

    def reports(self) -> list[Path]:
        return sorted((self.base / "output" / "reports").glob("valid*"))


@pytest.fixture
def env(tmp_project: Path, config_factory: Any) -> Env:
    return Env(tmp_project, config_factory)


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> Any:
    from emupipeline.core.logger import add_global_handler, remove_global_handler

    add_global_handler(caplog.handler)
    yield caplog
    remove_global_handler(caplog.handler)


class TestByContent:
    def test_complete(self, env: Env, log: Any) -> None:
        env.rom("SF2.zip", "s:sf2", "x:common", "readme:hi")
        assert env.run() == {"rom_ok": 1, "missing": 4}
        assert "Games of the DAT: 6. You have 1 (16%)." in log.text
        assert "4 are missing (1 are clones). Games with no version in the folder: 2" in log.text
        assert "1 that the list roms.blacklist removes" in log.text

    def test_damaged_is_not_found(self, env: Env, log: Any) -> None:
        path = env.rom("sf2.zip", "s:sf2", "x:common")
        raw = bytearray(path.read_bytes())
        raw[31:33] = b"??"  # the contents of "s"; the index is still correct
        path.write_bytes(raw)
        assert env.run() == {"rom_corrupt": 1, "missing": 5}
        assert "Damaged: sf2.zip (damaged: s is not correct)" in log.text

    def test_incomplete_or_other_version(self, env: Env, log: Any) -> None:
        env.rom("sf2.zip", "s:OTHER", "x:common")
        assert env.run() == {"rom_incomplete": 1, "missing": 5}
        assert "sf2.zip (1 of 2 are missing: s)" in log.text

    def test_right_game_with_another_name(self, env: Env, log: Any) -> None:
        env.rom("Street Fighter (1).zip", "s:sf2", "x:common")
        assert env.run() == {"rom_renamed": 1, "missing": 4}
        assert "Complete, with a different name: Street Fighter (1).zip (is sf2)" in log.text

    def test_the_name_of_another_game(self, env: Env) -> None:
        """Two zips with their names exchanged: the two games exist."""
        env.rom("sf2.zip", "k:kof", "k2:kof2", "sp1:bios")
        env.rom("kof97.zip", "s:sf2", "x:common")
        assert env.run()["rom_renamed"] == 2

    def test_repeated_piece_and_unknown(self, env: Env, log: Any) -> None:
        env.rom("sf2.zip", "s:sf2", "x:common")
        env.rom("a/copy.zip", "s:sf2", "x:common")
        env.rom("part.zip", "k:kof")
        env.rom("homebrew.zip", "h:hb")
        stats = env.run()
        del stats["missing"]
        assert stats == {"rom_ok": 1, "rom_duplicate": 1, "rom_piece": 1, "rom_not_in_dat": 1}
        assert "copy.zip (same as sf2)" in log.text
        assert "part.zip (part of kof97)" in log.text
        assert "Not in the DAT: homebrew.zip" in log.text

    def test_split_clone_uses_the_parent(self, env: Env) -> None:
        env.rom("sf2ce.zip", "c:ce")
        assert env.run()["rom_incomplete"] == 1
        env.rom("sf2.zip", "s:sf2", "x:common")
        stats = env.run()
        assert (stats["rom_ok"], stats["rom_split"]) == (1, 1)

    def test_other_names_inside(self, env: Env) -> None:
        env.rom("sf2.zip", "new_name:sf2", "x:common")
        assert env.run()["rom_inner_names"] == 1

    def test_disk(self, env: Env, log: Any) -> None:
        env.rom("kinst.zip", "u:ki")
        assert env.run()["rom_no_disk"] == 1
        assert "Without the disc (CHD): kinst.zip (the CHD is missing: kinst)" in log.text
        (env.roms / "kinst").mkdir()
        (env.roms / "kinst" / "kinst.chd").write_bytes(b"chd")
        assert env.run()["rom_ok"] == 1

    def test_bios(self, env: Env, log: Any) -> None:
        env.rom("kof97.zip", "k:kof", "k2:kof2")
        assert env.run()["rom_ok"] == 1
        assert "The BIOS neogeo.zip is missing: 1 game(s)" in log.text
        log.clear()
        env.rom("kof97.zip", "k:kof", "k2:kof2", "sp1:bios")  # it has its own BIOS
        env.run()
        assert "The BIOS" not in log.text
        env.rom("kof97.zip", "k:kof", "k2:kof2")
        env.rom("neogeo.zip", "sp1:bios")
        env.run()
        assert "The BIOS" not in log.text

    def test_7z_is_known_only_by_name(
        self, env: Env, log: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from emupipeline.core import archives

        monkeypatch.setattr(archives, "binary_path", lambda name: None)
        env.rom("x.zip", "h:hb")
        (env.roms / "sf2.7z").write_bytes(b"7z")
        (env.roms / "nothing.7z").write_bytes(b"7z")
        stats = env.run()
        assert (stats["rom_unchecked"], stats["rom_not_in_dat"]) == (1, 2)
        assert "In .7z (only the name was checked): sf2.7z" in log.text

    def test_kept_originals_and_other_files(self, env: Env, log: Any) -> None:
        env.rom(".emupipeline-original/r1/sf2.zip", "s:sf2", "x:common")
        (env.roms / "leia.txt").write_text("x")
        assert env.run() == {"missing": 5}
        assert "Not read by this step: 1 .txt" in log.text


class TestReports:
    def test_both(self, env: Env) -> None:
        env.rom("sf2.zip", "s:OTHER", "x:common")
        env.run()
        by_file, missing = env.reports()
        rows = list(csv.DictReader(by_file.open(encoding="utf-8-sig")))
        assert [(r["result"], r["detail"]) for r in rows] == [
            ("rom_incomplete", "sf2 — 1 of 2 are missing: s")
        ]
        lines = missing.read_text("utf-8").splitlines()[2:]
        assert lines == [
            "kinst\tT kinst\t\t",
            "kof97\tT kof97\t\t",
            "neogeo\tT neogeo\t\t",
            "sf2\tT sf2\t\tincomplete or of a different version",
            "sf2ce\tT sf2ce\tsf2\t",
        ]

    def test_latin1_name(self, env: Env) -> None:
        env.rom("sf2.zip", "s:sf2", "x:common").rename(env.roms / "A\udce7\udce3o.zip")
        assert env.run()["rom_renamed"] == 1
        assert len(env.reports()) == 2

    def test_long_lists_are_cut_in_the_log(self, env: Env, log: Any) -> None:
        for i in range(20):
            env.rom(f"h{i:02}.zip", f"h:{i}")
        env.run()
        assert "h14.zip and 5 more" in log.text

    @pytest.mark.parametrize("mode", [ExecutionMode.DRY_RUN, ExecutionMode.AUDIT])
    def test_safe_modes_tell_the_same_and_write_nothing(
        self, env: Env, mode: ExecutionMode
    ) -> None:
        env.rom("sf2.zip", "s:sf2", "x:common")
        assert env.run(mode) == {"rom_ok": 1, "missing": 4}
        assert env.reports() == [] and not (env.base / ".emupipeline").exists()
        assert len(env.audit.entries()) == (mode == ExecutionMode.AUDIT)


class TestInputs:
    def test_bad_dat(self, env: Env, log: Any) -> None:
        (env.base / "dats" / "test.dat").write_text("<html>")
        assert env.run() == {}
        assert "Cannot read the DAT" in log.text

    def test_no_dat(self, env: Env, log: Any) -> None:
        (env.base / "dats" / "test.dat").unlink()
        assert env.run() == {}
        assert "Cannot find the master DAT (paths.dat_file)" in log.text

    def test_no_folder(self, env: Env, config_factory: Any, log: Any) -> None:
        config_factory({"paths": {"input_roms": str(env.base / "nothing")}})
        step = RomValidator()
        step.run()
        assert step.get_stats() == {}

    def test_audit_without_a_report(self, env: Env, config_factory: Any) -> None:
        config_factory()
        step = RomValidator(mode=ExecutionMode.AUDIT)
        step.run()
        assert step.get_stats() == {}

    def test_empty_folder(self, env: Env, log: Any) -> None:
        env.roms.mkdir(parents=True, exist_ok=True)
        assert env.run(blacklist=[]) == {"missing": 6}

    def test_cancelled(self, env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
        env.rom("sf2.zip", "s:sf2", "x:common")
        monkeypatch.setattr(RomValidator, "cancelled", property(lambda self: True))
        assert env.run() == {} and env.reports() == []

    def test_progress(self, env: Env, log: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        from emupipeline.steps import step_validate

        monkeypatch.setattr(step_validate, "_MANY", 10)
        for i in range(10):
            env.rom(f"{i}.zip", f"h:{i}")
        env.run()
        assert "Reading the zips: 3 of 10" in log.text
