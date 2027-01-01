"""
Step rom_manager — RomManager (EVS D30).

`FakeIgir` simulates igir: it reads the DATs and the zips as igir does, and a game is complete when
a zip has all its ROMs. tests/integration/test_igir_real.py checks the same rules with the real
program.
"""

from __future__ import annotations

import csv
import subprocess
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest

from emupipeline.core.execution_mode import AuditReport, ExecutionMode

DAT = """<datafile>
<game name="neogeo" isbios="yes" sourcefile="neogeo/d_neogeo.cpp">
 <description>Neo Geo</description><rom name="sp1" crc="{sp1}"/></game>
<game name="kof97" romof="neogeo" sourcefile="neogeo/d_neogeo.cpp">
 <description>KOF 97</description><rom name="sp1" merge="sp1" crc="{sp1}"/>
 <rom name="k" crc="{k}"/></game>
<game name="sf2" sourcefile="capcom/d_cps1.cpp">
 <description>Street Fighter II (World)</description><rom name="s" crc="{s}"/></game>
<game name="sf2ce" cloneof="sf2" romof="sf2" sourcefile="capcom/d_cps1.cpp">
 <description>Street Fighter II CE (World)</description><rom name="c" crc="{c}"/></game>
<game name="ffight" sourcefile="capcom/d_cps1.cpp">
 <description>Final Fight (World)</description><rom name="f" crc="{f}"/></game>
<game name="ffightb" cloneof="ffight" sourcefile="capcom/d_cps1.cpp"><comment>Bootleg</comment>
 <description>Final Fight (World)</description><rom name="fb" crc="{fb}"/></game>
<game name="ffightj" cloneof="ffight" sourcefile="capcom/d_cps1.cpp">
 <description>Final Fight (Japan)</description><rom name="fj" crc="{fj}"/></game>
<game name="ffightu" cloneof="ffight" sourcefile="capcom/d_cps1.cpp">
 <description>Final Fight (US 900112)</description><rom name="fu" crc="{fu}"/></game>
<game name="mj" sourcefile="x/d_mj.cpp">
 <description>Super Mahjong</description><rom name="m" crc="{m}"/></game>
</datafile>"""
PARTS = ("sp1", "k", "s", "c", "f", "fb", "fj", "fu", "m")


class FakeIgir:
    """`igir [copy] report` on real zips."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str]) -> tuple[int, str, str]:
        self.calls.append(cmd)

        def opt(name: str) -> str:
            return cmd[cmd.index(name) + 1]

        zips: dict[Path, set[str]] = {}
        root = Path(opt("--input"))
        for path in sorted(root.rglob("*")):
            if path.is_file() and not any(p.startswith(".") for p in path.parts):
                zips[path] = _crcs(path)
        where: dict[str, list[Path]] = defaultdict(list)
        for path, crcs in zips.items():
            for crc in crcs:
                where[crc].append(path)
        rows: list[list[str]] = []
        used: set[Path] = set()
        for dat in sorted(Path(opt("--dat")).parent.glob("*.dat")):
            tree = ET.parse(dat).getroot()  # noqa: S314 — DAT that the test itself wrote
            group = tree.findtext("header/name") or ""
            for game in tree.findall("game"):
                need = {r.get("crc", "") for r in game.findall("rom")}
                whole = [p for p, crcs in zips.items() if need <= crcs]
                parts = whole[:1] or sorted({where[c][0] for c in need if where[c]})
                found = bool(whole) or ("copy" not in cmd and all(where[c] for c in need))
                files = parts if found else []
                used.update(files)
                if found and "copy" in cmd:
                    folder = Path(opt("--output"))
                    folder = folder / group if "--dir-dat-name" in cmd else folder
                    folder.mkdir(parents=True, exist_ok=True)
                    out = folder / f"{game.get('name')}.zip"
                    if not out.exists():  # the real one does not overwrite
                        out.write_bytes(files[0].read_bytes())
                    files = [out]
                status = "FOUND" if found else "MISSING"
                rows.append([group, game.get("name", ""), status, "|".join(map(str, files))])
        rows += [["", "", "UNUSED", str(p)] for p in zips if p not in used]
        with Path(opt("--report-output")).open("w", newline="") as fh:
            csv.writer(fh).writerows([["DAT Name", "Game Name", "Status", "ROM Files"], *rows])
        return (0, "", "")


def _crcs(path: Path) -> set[str]:
    if not zipfile.is_zipfile(path):
        return set()
    with zipfile.ZipFile(path) as zf:
        return {f"{i.CRC:08x}" for i in zf.infolist()}


class Env:
    def __init__(self, base: Path, config_factory: Any, igir: FakeIgir) -> None:
        self.base, self._config, self.igir = base, config_factory, igir
        self.roms = base / "source" / "roms"

    def rom(self, name: str, *parts: str) -> None:
        path = self.roms / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w") as zf:
            for part in parts:
                zf.writestr(part, part * 9)

    def run(
        self, mode: ExecutionMode = ExecutionMode.NORMAL, audit: Any = None, **roms: Any
    ) -> dict[str, int]:
        from emupipeline.steps.step_rom_manager import RomManager

        self._config({"roms": {"enable_igir": True, "blacklist": [], **roms}})
        step = RomManager(mode=mode, audit=audit)
        step.run()
        return {k: v for k, v in step.get_stats().items() if not k.startswith("bytes")}

    def out(self) -> list[str]:
        folder = self.base / "output" / "roms"
        return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*.zip"))


@pytest.fixture
def env(
    tmp_project: Path, config_factory: Any, programs: Any, monkeypatch: pytest.MonkeyPatch
) -> Env:
    igir = FakeIgir()
    monkeypatch.setattr("shutil.which", lambda name, **kw: f"/usr/bin/{name}")
    programs.on("igir", igir)
    crcs = {p: f"{zlib.crc32((p * 9).encode()):08x}" for p in PARTS}
    (tmp_project / "dats" / "test.dat").write_text(DAT.format(**crcs), encoding="utf-8")
    return Env(tmp_project, config_factory, igir)


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> Any:
    from emupipeline.core.logger import add_global_handler, remove_global_handler

    add_global_handler(caplog.handler)
    yield caplog
    remove_global_handler(caplog.handler)


class TestWhatGoes:
    def test_bios_and_the_games_that_need_it(self, env: Env) -> None:
        env.rom("neogeo.zip", "sp1")
        env.rom("kof97.zip", "k")  # without the BIOS again, as in real romsets
        assert env.run() == {"in_library": 2}
        assert env.out() == ["kof97.zip", "neogeo.zip"]

    def test_clone_stays_when_the_parent_is_missing(self, env: Env) -> None:
        env.rom("sf2ce.zip", "c")
        assert env.run() == {"in_library": 1}
        assert env.out() == ["sf2ce.zip"]

    def test_parent_wins_when_you_have_it(self, env: Env, log: Any) -> None:
        env.rom("sf2.zip", "s")
        env.rom("sf2ce.zip", "c")
        assert env.run() == {"in_library": 1, "skipped_clone": 1}
        assert env.out() == ["sf2.zip"]
        assert "roms.exclude_clones=false" in log.text and "sf2ce.zip" in log.text

    def test_a_parent_spread_over_zips_does_not_replace_the_clone(self, env: Env) -> None:
        """igir copies full zips: a parent in pieces would not be copied."""
        dat = env.base / "dats" / "test.dat"
        extra = f'<rom name="z" crc="{zlib.crc32(b"z" * 9):08x}"/>'
        dat.write_text(dat.read_text().replace('(World)</description><rom name="s"',
                                               f'(World)</description>{extra}<rom name="s"'))  # fmt: skip
        env.rom("a.zip", "s")
        env.rom("b.zip", "z")
        env.rom("sf2ce.zip", "c")
        env.run()
        assert env.out() == ["sf2ce.zip"]

    @pytest.mark.parametrize(
        ("have", "regions", "best"),
        [
            (("fb", "fj", "fu"), "WORLD,USA,JPN", "ffightu"),  # bootleg last
            (("fb", "fj", "fu"), "JPN,USA", "ffightj"),
            (("fb",), "JPN", "ffightb"),
        ],
    )
    def test_best_clone_follows_the_regions(
        self, env: Env, have: tuple[str, ...], regions: str, best: str
    ) -> None:
        for part in have:
            env.rom(f"{part}.zip", part)
        env.run(filter_regions=regions)
        assert env.out() == [f"{best}.zip"]

    def test_all_clones_when_asked(self, env: Env) -> None:
        env.rom("sf2.zip", "s")
        env.rom("sf2ce.zip", "c")
        assert env.run(exclude_clones=False) == {"in_library": 2}
        assert len(env.igir.calls) == 1  # no selection is necessary

    @pytest.mark.parametrize("on", [True, False])
    def test_subfolders(self, env: Env, on: bool) -> None:
        env.rom("neogeo.zip", "sp1")
        env.rom("sf2.zip", "s")
        env.run(organize_subfolders=on)
        expected = ["capcom/sf2.zip", "neogeo/neogeo.zip"] if on else ["neogeo.zip", "sf2.zip"]
        assert env.out() == expected

    def test_dats_from_step_1_are_used(self, env: Env) -> None:
        folder = env.base / "output" / "dats"
        folder.mkdir(parents=True, exist_ok=True)
        text = (env.base / "dats" / "test.dat").read_text()
        (folder / "capcom.dat").write_text(text.replace('name="sf2"', 'name="other"'))
        env.rom("sf2.zip", "s")
        env.run()
        assert env.out() == ["other.zip"]


class TestWhatStaysIsTold:
    def test_each_reason_in_the_log_and_in_the_report(self, env: Env, log: Any) -> None:
        env.rom("sf2.zip", "s")
        env.rom("kof97.zip", "old_version")
        env.rom("homebrew.zip", "hb")
        env.rom("mj.zip", "m")
        assert env.run(blacklist=["Mahjong"]) == {
            "in_library": 1,
            "skipped_blacklist": 1,
            "skipped_mismatch": 1,
            "skipped_not_in_dat": 1,
        }
        assert "Not copied, not in the DAT: homebrew.zip" in log.text
        assert "Not copied, with contents different from the DAT: kof97.zip" in log.text
        (report,) = (env.base / "output" / "reports").glob("rom_manager-*.csv")
        text = report.read_text(encoding="utf-8")
        assert all(name in text for name in ("homebrew.zip", "kof97.zip", "mj.zip", "sf2.zip"))

    def test_blacklisted_by_step_1_is_not_called_unknown(self, env: Env) -> None:
        """The step dat_split removes the game from the DAT; the reason comes from the master DAT."""
        from emupipeline.steps.step_dat_split import DatSplitter

        env.rom("mj.zip", "m")
        env._config({"roms": {"enable_igir": True, "blacklist": ["mahjong"]}})
        DatSplitter().run()
        assert env.run(blacklist=["mahjong"]) == {"skipped_blacklist": 1}

    def test_repeated_game(self, env: Env, programs: Any) -> None:
        env.rom("sf2.zip", "s")
        env.rom("sf2 copy.zip", "s")

        def igir(cmd: list[str]) -> Any:
            out = env.igir(cmd)
            report = Path(cmd[cmd.index("--report-output") + 1])
            report.write_text(report.read_text().replace("UNUSED", "DUPLICATE"))
            return out

        programs.on("igir", igir)
        assert env.run() == {"in_library": 1, "skipped_duplicate": 1}

    def test_unreadable_master_does_not_stop_the_report(self, env: Env, log: Any) -> None:
        folder = env.base / "output" / "dats"
        folder.mkdir(parents=True, exist_ok=True)
        (env.base / "dats" / "test.dat").rename(folder / "a.dat")
        env.rom("homebrew.zip", "hb")
        assert env.run(blacklist=["mahjong"]) == {"skipped_not_in_dat": 1}
        assert "Cannot read the master DAT" in log.text

    def test_long_lists_are_cut_in_the_log(self, env: Env, log: Any) -> None:
        for i in range(17):
            env.rom(f"hb{i:02}.zip", f"hb{i}")
        env.run()
        assert (
            "hb14.zip and 2 more" in log.text and "hb15.zip" not in log.text.split("and 2 more")[0]
        )

    def test_missing_bios(self, env: Env, log: Any) -> None:
        env.rom("kof97.zip", "k")
        env.run()
        assert "The BIOS neogeo.zip is not in the folder of ROMs: 1 game(s)" in log.text

    def test_empty_folder(self, env: Env, log: Any) -> None:
        assert env.run() == {}
        assert "There are no ROMs in" in log.text


class TestSafeModes:
    """Simulate and audit count what the real run does, and write nothing."""

    def _roms(self, env: Env) -> None:
        env.rom("sf2.zip", "s")
        env.rom("sf2ce.zip", "c")
        env.rom("homebrew.zip", "hb")

    def _tree(self, env: Env) -> list[str]:
        return sorted(str(p) for p in env.base.rglob("*") if "logs" not in p.parts and p.is_file())

    def test_dry_run(self, env: Env) -> None:
        self._roms(env)
        before = self._tree(env)
        assert env.run(ExecutionMode.DRY_RUN) == {
            "dry_run": 1, "skipped_clone": 1, "skipped_not_in_dat": 1,
        }  # fmt: skip
        assert self._tree(env) == before
        assert all("copy" not in c and "--disable-cache" in c for c in env.igir.calls)

    def test_audit(self, env: Env) -> None:
        self._roms(env)
        before = self._tree(env)
        audit = AuditReport()
        env.run(ExecutionMode.AUDIT, audit)
        (entry,) = audit.entries()
        assert (entry.action, Path(entry.source).name) == ("copy_rom", "sf2.zip")
        assert self._tree(env) == before

    def test_audit_without_a_report(self, env: Env) -> None:
        env.run(ExecutionMode.AUDIT, None)
        assert env.igir.calls == []


class TestCommand:
    def test_cache_stays_with_the_program(self, env: Env) -> None:
        """igir wrote igir.cache to the folder from which the program was started."""
        env.rom("sf2.zip", "s")
        env.run(threads_io=3)
        for cmd in env.igir.calls:
            assert cmd[cmd.index("--cache-path") + 1] == str(env.base / ".cache" / "igir.cache")
            assert cmd[cmd.index("--reader-threads") + 1] == "3"
            assert cmd[cmd.index("--writer-threads") + 1] == "3"

    def test_originals_kept_by_other_steps_are_not_roms(self, env: Env) -> None:
        env.run()
        cmd = env.igir.calls[-1]
        assert cmd[cmd.index("--input-exclude") + 1] == f"{env.roms}/**/.*/**"

    @pytest.mark.parametrize(("clones", "mode"), [(True, "nonmerged"), (False, "split")])
    def test_merge_mode_is_for_who_keeps_the_clones(
        self, env: Env, clones: bool, mode: str
    ) -> None:
        env.run(merge_mode="split", exclude_clones=clones)
        cmd = env.igir.calls[-1]
        assert cmd[cmd.index("--merge-roms") + 1] == mode


class TestFailures:
    @pytest.mark.parametrize("clones", [True, False])  # failure in the plan or in the copy
    @pytest.mark.parametrize(
        "boom", [subprocess.TimeoutExpired("igir", 1), FileNotFoundError("igir")]
    )
    def test_program_errors(self, env: Env, programs: Any, boom: Exception, clones: bool) -> None:
        def fail(cmd: list[str]) -> Any:
            raise boom

        programs.on("igir", fail)
        assert env.run(exclude_clones=clones) == {"error": 1}

    def test_the_reason_comes_from_stdout(self, env: Env, programs: Any, log: Any) -> None:
        """igir writes the error to the standard output; the log showed only "failed (code 1)"."""
        programs.on("igir", lambda cmd: (1, "help\nERROR: Unknown command: USA\n", ""))
        assert env.run() == {"error": 1}
        assert "Unknown command: USA" in log.text

    def test_no_report_is_an_error(self, env: Env, programs: Any) -> None:
        programs.on("igir", lambda cmd: (0, "", ""))
        assert env.run() == {"error": 1}

    @pytest.mark.parametrize("text", [None, "this is not XML", "<datafile/>"])
    def test_dat_without_games(self, env: Env, text: str | None, log: Any) -> None:
        dat = env.base / "dats" / "test.dat"
        dat.unlink() if text is None else dat.write_text(text)
        assert env.run() == {"error": 1}
        assert "There are no games in the DATs" in log.text and env.igir.calls == []


class TestWithoutIgir:
    def test_missing(self, env: Env, monkeypatch: pytest.MonkeyPatch, log: Any) -> None:
        monkeypatch.setattr("shutil.which", lambda name, **kw: None)
        assert env.run() == {}
        assert "emupipeline tools install igir" in log.text

    def test_disabled_does_not_need_it(
        self, env: Env, monkeypatch: pytest.MonkeyPatch, log: Any
    ) -> None:
        monkeypatch.setattr("shutil.which", lambda name, **kw: None)
        env.run(enable_igir=False)
        assert "Cannot find igir" not in log.text and "is off" in log.text


@pytest.mark.parametrize(("minutes", "seconds"), [(None, 7200), (0, None), (10, 600)])
def test_igir_time_limit_comes_from_the_config(config_factory, minutes, seconds):
    config_factory({} if minutes is None else {"roms": {"igir_timeout_min": minutes}})
    from emupipeline.steps.step_rom_manager import RomManager

    assert RomManager()._timeout == seconds


class TestOutputFolder:
    """What is already in the output and is not of this copy."""

    def _out(self, env: Env) -> Path:
        out = env.base / "output" / "roms"
        out.mkdir(parents=True, exist_ok=True)
        return out

    def test_pieces_of_a_killed_copy_are_cleaned(self, env: Env, log: Any) -> None:
        """An igir that is killed in the middle leaves sf2.zip.1eu7o97 forever."""
        out = self._out(env)
        env.rom("sf2.zip", "s")
        (out / "sf2.zip.1eu7o97").write_bytes(b"PK cut")
        # Killed between the copy and the new name: complete, equal to the one that goes there.
        (out / "sf2.zip.syrb5h").write_bytes((env.roms / "sf2.zip").read_bytes())
        (out / "sf2.zip.backup").write_bytes((env.roms / "sf2.zip").read_bytes())  # complete
        (out / "meu.zip.1eu7o97").write_bytes(b"not of a game")
        env.run(mode=ExecutionMode.DRY_RUN)
        assert (out / "sf2.zip.1eu7o97").exists()
        env.run()
        left = sorted(p.name for p in out.iterdir() if p.is_file())
        assert left == ["meu.zip.1eu7o97", "sf2.zip", "sf2.zip.backup"]

    def test_a_damaged_zip_that_cannot_be_replaced_is_told(self, env: Env, log: Any) -> None:
        env.rom("sf2.zip", "s")
        (self._out(env) / "ffight.zip").write_bytes(b"damaged")
        env.run()
        assert (self._out(env) / "ffight.zip").exists()
        assert "Damaged in the output, with no replacement: ffight.zip" in log.text

    @pytest.mark.parametrize("mode", list(ExecutionMode))
    def test_a_wrong_rom_is_replaced(self, env: Env, log: Any, mode: ExecutionMode) -> None:
        env.rom("downloaded.zip", "s")
        target = self._out(env) / "sf2.zip"
        target.write_bytes(b"old version")
        stats = env.run(mode=mode, audit=AuditReport())
        if mode == ExecutionMode.NORMAL:
            assert stats == {"in_library": 1, "replaced": 1}
            assert target.read_bytes() == (env.roms / "downloaded.zip").read_bytes()
            (kept,) = (self._out(env) / ".emupipeline-original").rglob("sf2.zip")
            assert kept.read_bytes() == b"old version"
        else:
            assert target.read_bytes() == b"old version"
            assert "Would be replaced in the output (incorrect contents): sf2.zip" in log.text

    def test_a_copy_that_does_not_check_is_an_error(
        self, env: Env, programs: Any, log: Any
    ) -> None:
        env.rom("sf2.zip", "s")
        target = self._out(env) / "sf2.zip"

        def igir(cmd: list[str]) -> Any:
            result = env.igir(cmd)
            if "copy" in cmd:
                target.write_bytes(b"cut")
            return result

        programs.on("igir", igir)
        assert env.run()["error"] == 1
        assert "The copy does not agree with the DAT: sf2.zip" in log.text

    def test_igir_failing_on_the_second_copy(self, env: Env, programs: Any) -> None:
        env.rom("sf2.zip", "s")
        target = self._out(env) / "sf2.zip"
        target.write_bytes(b"old")
        programs.on(
            "igir",
            lambda cmd: env.igir(cmd) if target.exists() or "copy" not in cmd else (1, "", "x"),
        )
        assert env.run()["error"] == 1
        (kept,) = (self._out(env) / ".emupipeline-original").rglob("sf2.zip")
        assert kept.read_bytes() == b"old"


class TestInputContent:
    def test_7z_without_7zip_is_told(
        self, env: Env, log: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from emupipeline.core import archives

        monkeypatch.setattr(archives, "binary_path", lambda name: None)
        env.rom("sf2.zip", "s")
        (env.roms / "game.7z").write_bytes(b"7z")
        env.run()
        assert "1 .7z file(s), contents not checked" in log.text

    def test_progress_of_a_big_folder(
        self, env: Env, log: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from emupipeline.steps import step_rom_manager

        monkeypatch.setattr(step_rom_manager, "_MANY", 20)
        monkeypatch.setattr(step_rom_manager, "_SLOW", 20)
        for i in range(20):
            env.rom(f"{i}.zip", "s")
        env.run(mode=ExecutionMode.DRY_RUN)
        assert "Checking the contents of the zips: 2 of 20" in log.text
        assert "20 zips: this takes some minutes" in log.text

    def test_cancelled_while_reading_copies_nothing(
        self, env: Env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from emupipeline.steps.step_rom_manager import RomManager

        env.rom("sf2.zip", "s")
        monkeypatch.setattr(RomManager, "cancelled", property(lambda self: True))
        env.run()
        assert env.igir.calls == []

    def test_a_loose_arcade_rom_is_told(self, env: Env, programs: Any, log: Any) -> None:
        env.rom("sf2.zip", "s")

        def igir(cmd: list[str]) -> Any:
            result = env.igir(cmd)
            report = Path(cmd[cmd.index("--report-output") + 1])
            report.write_text(report.read_text().replace("sf2.zip", "s"))
            return result

        programs.on("igir", igir)
        env.run(mode=ExecutionMode.DRY_RUN)
        assert "Loose ROMs, without a zip (the arcade emulator does not open them): sf2" in log.text
