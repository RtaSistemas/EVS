"""Tests for emupipeline.catalog.scanner."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from emupipeline.catalog import scanner as scanner_mod
from emupipeline.catalog.identify import QUICK_SPAN
from emupipeline.catalog.scanner import ScanError, Scanner, ScanOptions
from emupipeline.catalog.volume import VolumeInfo

from .conftest import TETRIS, crc

if TYPE_CHECKING:
    from pathlib import Path

LOG = logging.getLogger("test-catalog")


@pytest.fixture(autouse=True)
def _no_findmnt() -> Any:
    """Volumes identified by their path, and not by the findmnt of the computer."""
    with patch.object(scanner_mod, "volume_info", return_value=VolumeInfo(None, None, None, None)):
        yield


def _scan(conn: Any, root: Path, device: str = "deck", **kw: Any) -> Any:
    return Scanner(conn, ScanOptions(device=device, root=root, **kw), LOG).run()


def _files(conn: Any) -> dict[str, Any]:
    return {r["relpath"]: r for r in conn.execute("SELECT * FROM file")}


class TestValidation:
    def test_empty_device_name(self, conn, tmp_path: Path) -> None:
        with pytest.raises(ScanError, match="--device"):
            Scanner(conn, ScanOptions(device=" ", root=tmp_path), LOG)

    def test_real_scan_needs_connection(self, tmp_path: Path) -> None:
        with pytest.raises(ScanError, match="catalog"):
            Scanner(None, ScanOptions(device="pc", root=tmp_path), LOG)

    def test_missing_folder(self, conn, tmp_path: Path) -> None:
        with pytest.raises(ScanError, match="Cannot find"):
            _scan(conn, tmp_path / "missing")


class TestDryRun:
    def test_counts_without_writing(self, conn, library: Path) -> None:
        report = Scanner(None, ScanOptions(device="deck", root=library, dry_run=True), LOG).run()
        assert report.dry_run and report.seen == 4
        assert report.by_system == {"gb": 1, "psx": 2, "snes": 1}
        assert report.by_kind["archive"] == 1
        assert report.ignored == 1  # notes.txt (media/ is not in the walk)
        assert conn.execute("SELECT count(*) FROM device").fetchone()[0] == 0


class TestFirstScan:
    def test_detects_root_and_records_files(self, conn, library: Path) -> None:
        report = _scan(conn, library)
        assert report.root == library / "Emulation" / "roms"
        assert (report.new, report.unchanged, report.removed) == (4, 0, 0)
        files = _files(conn)
        assert set(files) == {
            "gb/Tetris (World).zip",
            "PS1/Game (Track 1).bin",
            "PS1/Game.cue",
            "snes/Hack.sfc",
        }
        assert files["PS1/Game.cue"]["system"] == "psx"

    def test_progress_is_written_at_least_every_minute(
        self, conn, library: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A small number of large files: the progress comes from the clock, not only at each 500."""
        monkeypatch.setattr(scanner_mod, "PROGRESS_EVERY_S", 0.0)
        with caplog.at_level(logging.INFO, logger="test-catalog"):
            _scan(conn, library)
        assert [r.message for r in caplog.records if r.message.startswith("Identified")] == [
            f"Identified {n}/4 (0 MB read)" for n in (1, 2, 3, 4)
        ]

    def test_zip_members_and_group_link(self, conn, library: Path) -> None:
        _scan(conn, library)
        member = conn.execute("SELECT name, size, crc32 FROM member").fetchone()
        assert tuple(member) == ("Tetris (World).gb", len(TETRIS), crc(TETRIS))
        files = _files(conn)
        assert files["PS1/Game (Track 1).bin"]["group_relpath"] == "PS1/Game.cue"
        assert files["snes/Hack.sfc"]["group_relpath"] is None

    def test_device_volume_and_scan_rows(self, conn, library: Path) -> None:
        report = _scan(conn, library)
        vol = conn.execute("SELECT * FROM volume").fetchone()
        assert vol["key"].startswith("path:") and vol["last_scan_id"] == report.scan_id
        scan = conn.execute("SELECT * FROM scan").fetchone()
        assert (scan["status"], scan["files_seen"], scan["files_new"]) == ("done", 4, 4)

    def test_no_detect_root(self, conn, library: Path) -> None:
        report = _scan(conn, library, detect_root=False)
        assert report.root == library
        assert "Emulation/roms/gb/Tetris (World).zip" in _files(conn)


class TestOddFolders:
    """A problem file or folder must not stop the catalog or make it empty."""

    def test_a_filename_that_is_not_utf8_is_cataloged(self, conn, library: Path) -> None:
        """Before: it was skipped with an error ("rename it"); now it goes in and comes back equal."""
        from emupipeline.catalog.db import path_from_db

        roms = library / "Emulation" / "roms" / "psx"
        roms.mkdir(parents=True, exist_ok=True)
        name = os.fsdecode(b"Pok\xe9mon.bin")  # name in latin-1
        (roms / name).write_bytes(b"latin-1")
        report = _scan(conn, library)
        assert report.status == "done" and report.new == 5 and report.errors == 0
        rows = {path_from_db(r["relpath"]): r for r in conn.execute("SELECT * FROM file")}
        assert rows[f"psx/{name}"]["size"] == len(b"latin-1")
        # The second scan finds the same row (no new read, no duplicate, no removal).
        again = _scan(conn, library)
        assert (again.new, again.changed, again.removed, again.unchanged) == (0, 0, 0, 5)
        assert conn.execute("SELECT count(*) FROM file").fetchone()[0] == 5

    def test_a_root_folder_that_is_not_utf8_is_scanned(self, conn, tmp_path: Path) -> None:
        """Before: UnicodeEncodeError when the volume was written (surrogates not allowed)."""
        from emupipeline.catalog.db import path_from_db

        root = tmp_path / os.fsdecode(b"Games (c\xf3py)")
        (root / "snes").mkdir(parents=True)
        (root / "snes" / "a.sfc").write_bytes(b"a")
        report = _scan(conn, root, detect_root=False)
        assert report.status == "done" and report.new == 1
        (vol,) = conn.execute("SELECT root, key FROM volume").fetchall()
        assert path_from_db(vol["root"]) == str(root)
        again = _scan(conn, root, detect_root=False)
        assert again.unchanged == 1 and again.new == 0
        assert conn.execute("SELECT count(*) FROM volume").fetchone()[0] == 1

    def test_a_system_folder_that_is_not_utf8_gets_a_readable_name(
        self, conn, tmp_path: Path
    ) -> None:
        root = tmp_path / "roms"
        (root / os.fsdecode(b"pok\xe9mon")).mkdir(parents=True)
        (root / os.fsdecode(b"pok\xe9mon") / "a.sfc").write_bytes(b"a")
        report = _scan(conn, root, detect_root=False)
        assert report.new == 1
        (system,) = conn.execute("SELECT system FROM file").fetchone()
        assert system == "pokémon"  # latin-1 read as text, not "\\xe3"

    def test_a_cue_with_a_non_utf8_track_links_it(self, conn, tmp_path: Path) -> None:
        from emupipeline.catalog.db import path_from_db

        root = tmp_path / "roms"
        psx = root / "psx"
        psx.mkdir(parents=True)
        track = os.fsdecode(b"Jog\xe9 (Track 1).bin")
        (psx / track).write_bytes(b"\0" * 2352)
        (psx / os.fsdecode(b"Jog\xe9.cue")).write_bytes(
            b'FILE "Jog\xe9 (Track 1).bin" BINARY\n  TRACK 01 MODE2/2352\n'
        )
        _scan(conn, root, detect_root=False)
        rows = {
            path_from_db(r["relpath"]): r["group_relpath"]
            for r in conn.execute("SELECT relpath, group_relpath FROM file")
        }
        assert path_from_db(rows[f"psx/{track}"]) == "psx/" + os.fsdecode(b"Jog\xe9.cue")

    def test_an_unreadable_folder_does_not_remove_its_files(
        self, conn, library: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Bad SD card: the folder goes out of the scan, but its games stay in the catalog."""
        import os

        _scan(conn, library)
        real_walk = os.walk

        def flaky_walk(top: Any, *a: Any, onerror: Any = None, **k: Any) -> Any:
            for dirpath, dirnames, filenames in real_walk(top, *a, **k):
                if dirpath.endswith("snes"):
                    if onerror is not None:
                        onerror(PermissionError(13, "Permission denied", dirpath))
                    continue
                yield dirpath, dirnames, filenames

        monkeypatch.setattr(scanner_mod.os, "walk", flaky_walk)
        report = _scan(conn, library)
        assert report.removed == 0 and "snes/Hack.sfc" in _files(conn)
        assert report.errors >= 1


class TestConcurrentScans:
    """Two scans of the same catalog at the same time deleted the rows of each other."""

    def test_a_second_scan_is_refused_while_one_runs(self, conn, library: Path) -> None:
        from emupipeline.catalog.db import connect

        _scan(conn, library)
        (library / "Emulation" / "roms" / "gb" / "New.gb").write_bytes(b"new")
        db = library.parent / "catalog.db"
        real = scanner_mod.identify
        refused: list[str] = []
        fired: list[bool] = []

        def during(path: Path, **kw: Any) -> Any:
            if not fired:
                fired.append(True)
                other = connect(db)
                try:
                    _scan(other, library)
                except ScanError as exc:
                    refused.append(str(exc))
                finally:
                    other.close()
            return real(path, **kw)

        with patch.object(scanner_mod, "identify", side_effect=during):
            report = _scan(conn, library)
        assert refused and "different scan" in refused[0]
        assert report.status == "done" and report.removed == 0
        assert len(_files(conn)) == 5

    def test_the_lock_is_released_after_the_scan(self, conn, library: Path) -> None:
        _scan(conn, library)
        assert _scan(conn, library).status == "done"

    def test_the_lock_is_released_after_a_failure(self, conn, library: Path) -> None:
        with (
            patch.object(Scanner, "_store", side_effect=RuntimeError("disk is gone")),
            pytest.raises(RuntimeError),
        ):
            _scan(conn, library)
        assert _scan(conn, library).status == "done"

    def test_the_lock_file_sits_next_to_the_catalog(self, conn, library: Path) -> None:
        _scan(conn, library)
        assert (library.parent / "catalog.db.lock").exists()

    def test_an_in_memory_catalog_needs_no_lock(self, library: Path) -> None:
        from emupipeline.catalog.db import connect

        mem = connect(":memory:")
        try:
            assert _scan(mem, library).new == 4
        finally:
            mem.close()


class TestEmptyRoot:
    """Network folder not mounted: the root is empty, and it must not make the catalog empty."""

    def test_an_empty_root_does_not_remove_the_volume_rows(
        self, conn, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        lib = tmp_path / "share"
        (lib / "gb").mkdir(parents=True)
        (lib / "gb" / "a.gb").write_bytes(b"a")
        _scan(conn, lib, detect_root=False)
        (lib / "gb" / "a.gb").unlink()
        (lib / "gb").rmdir()
        with caplog.at_level(logging.WARNING, logger=LOG.name):
            report = _scan(conn, lib, detect_root=False)
        assert report.seen == 0 and report.removed == 0
        assert "gb/a.gb" in _files(conn)
        assert any("empty" in r.getMessage() for r in caplog.records)

    def test_a_root_with_files_still_removes_what_vanished(self, conn, tmp_path: Path) -> None:
        lib = tmp_path / "share"
        (lib / "gb").mkdir(parents=True)
        (lib / "gb" / "a.gb").write_bytes(b"a")
        (lib / "gb" / "b.gb").write_bytes(b"b")
        _scan(conn, lib, detect_root=False)
        (lib / "gb" / "a.gb").unlink()
        report = _scan(conn, lib, detect_root=False)
        assert report.removed == 1 and set(_files(conn)) == {"gb/b.gb"}

    def test_an_empty_first_scan_is_quiet(
        self, conn, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        lib = tmp_path / "new"
        lib.mkdir()
        with caplog.at_level(logging.WARNING, logger=LOG.name):
            report = _scan(conn, lib, detect_root=False)
        assert report.status == "done" and report.removed == 0
        assert not any("empty" in r.getMessage() for r in caplog.records)


class TestIncremental:
    def test_second_scan_reads_nothing(self, conn, library: Path) -> None:
        _scan(conn, library)
        report = _scan(conn, library)
        assert (report.new, report.changed, report.unchanged) == (0, 0, 4)
        assert report.hashed_bytes == 0

    def test_changed_new_and_removed_files(self, conn, library: Path) -> None:
        _scan(conn, library)
        roms = library / "Emulation" / "roms"
        hack = roms / "snes" / "Hack.sfc"
        hack.write_bytes(b"NEW" * 100)
        os.utime(hack, ns=(1, 10**18))
        (roms / "gb" / "New.gb").write_bytes(b"new")
        (roms / "PS1" / "Game.cue").unlink()

        report = _scan(conn, library)
        assert (report.new, report.changed, report.removed) == (1, 1, 1)
        files = _files(conn)
        assert "PS1/Game.cue" not in files
        assert files["PS1/Game (Track 1).bin"]["group_relpath"] is None  # the index went away
        assert files["snes/Hack.sfc"]["size"] == 300

    def test_rescan_rereads_everything(self, conn, library: Path) -> None:
        _scan(conn, library)
        assert _scan(conn, library, rescan=True).changed == 4

    def test_full_upgrades_quick_fingerprints(self, conn, tmp_path: Path) -> None:
        big = tmp_path / "lib" / "ps2" / "Big.iso"
        big.parent.mkdir(parents=True)
        big.write_bytes(b"i" * (2 * QUICK_SPAN + 5))
        _scan(conn, tmp_path / "lib", full_hash_max_mb=0)
        assert _files(conn)["ps2/Big.iso"]["hash_quality"] == "quick"
        report = _scan(conn, tmp_path / "lib", force_full=True)
        assert report.changed == 1
        assert _files(conn)["ps2/Big.iso"]["hash_quality"] == "full"

    def test_cancel_keeps_old_rows(self, conn, library: Path) -> None:
        _scan(conn, library)
        (library / "Emulation" / "roms" / "snes" / "Hack.sfc").unlink()
        with (
            patch.object(Scanner, "_store", side_effect=KeyboardInterrupt),
            patch.object(Scanner, "walk", side_effect=KeyboardInterrupt),
        ):
            report = _scan(conn, library)
        assert report.status == "cancelled" and report.removed == 0
        assert "snes/Hack.sfc" in _files(conn)
        status = conn.execute("SELECT status FROM scan ORDER BY id DESC").fetchone()[0]
        assert status == "cancelled"

    def test_cancel_stops_reading_the_rest(self, conn, library: Path) -> None:
        """Cancel (Ctrl+C or the button of the panel) does not read the files that are still in the
        queue."""
        roms = library / "Emulation" / "roms" / "snes"
        for i in range(40):
            (roms / f"x{i}.sfc").write_bytes(bytes([i]) * 10)
        read: list[str] = []
        real = scanner_mod.identify

        def slow(path: Path, **kw: Any) -> Any:
            import time

            read.append(path.name)
            time.sleep(0.01)
            return real(path, **kw)

        with (
            patch.object(scanner_mod, "identify", side_effect=slow),
            patch.object(Scanner, "_store", side_effect=KeyboardInterrupt),
        ):
            report = _scan(conn, library, threads=2)
        assert report.status == "cancelled"
        assert len(read) < 20, len(read)  # it stopped near its place, and did not read the 44

    def test_unexpected_error_marks_scan_failed(self, conn, library: Path) -> None:
        with (
            patch.object(Scanner, "_store", side_effect=RuntimeError("disk is gone")),
            pytest.raises(RuntimeError),
        ):
            _scan(conn, library)
        assert conn.execute("SELECT status FROM scan").fetchone()[0] == "failed"
        assert conn.execute("SELECT last_scan_id FROM volume").fetchone()[0] is None


class TestFiltersAndSystems:
    def test_forced_system(self, conn, tmp_path: Path) -> None:
        lib = tmp_path / "hd"
        (lib / "sub").mkdir(parents=True)
        (lib / "a.bin").write_bytes(b"a")
        (lib / "sub" / "b.bin").write_bytes(b"b")
        _scan(conn, lib, system="PS1")
        assert {r["system"] for r in _files(conn).values()} == {"psx"}

    def test_files_at_root_have_no_system(self, conn, tmp_path: Path) -> None:
        lib = tmp_path / "flat"
        lib.mkdir()
        (lib / "a.bin").write_bytes(b"a")
        _scan(conn, lib, detect_root=False)
        assert _files(conn)["a.bin"]["system"] is None

    def test_config_aliases_and_extra_ignores(self, conn, tmp_path: Path) -> None:
        lib = tmp_path / "lib"
        (lib / "PS1 games").mkdir(parents=True)
        (lib / "PS1 games" / "g.bin").write_bytes(b"g")
        (lib / "PS1 games" / "g.bak").write_bytes(b"b")
        (lib / "junk").mkdir()
        (lib / "junk" / "x.bin").write_bytes(b"x")
        _scan(
            conn,
            lib,
            detect_root=False,
            aliases={"ps1 games": "psx"},
            ignore_dirs=frozenset({"junk"}),
            ignore_exts=frozenset({".bak"}),
        )
        files = _files(conn)
        assert set(files) == {"PS1 games/g.bin"}
        assert files["PS1 games/g.bin"]["system"] == "psx"

    def test_wildcards_in_the_ignore_lists(self, conn, tmp_path: Path) -> None:
        """`*` and `?` are valid in folder and file names; uppercase has no effect."""
        lib = tmp_path / "lib"
        (lib / "snes" / "Hacks (old)").mkdir(parents=True)
        (lib / "snes" / "Hacks (old)" / "h.sfc").write_bytes(b"h")
        (lib / "snes" / "Game.sfc").write_bytes(b"j")
        (lib / "snes" / "Game (Beta).sfc").write_bytes(b"b")
        (lib / "snes" / "Game (beta 2).sfc").write_bytes(b"b2")
        report = _scan(
            conn,
            lib,
            detect_root=False,
            ignore_dirs=frozenset({"hacks*"}),
            ignore_files=("*(BETA*",),
        )
        assert set(_files(conn)) == {"snes/Game.sfc"}
        assert report.ignored == 2  # the two betas; the full folder does not go in

    def test_brackets_are_plain_text(self, conn, tmp_path: Path) -> None:
        """`*[BIOS]*` is the text "[BIOS]", not "any B, I, O, or S" (which would skip almost all)."""
        lib = tmp_path / "lib"
        (lib / "psx").mkdir(parents=True)
        (lib / "psx" / "scph1001 [BIOS].bin").write_bytes(b"bios")
        (lib / "psx" / "Bomberman.bin").write_bytes(b"game")
        _scan(conn, lib, detect_root=False, ignore_files=("*[BIOS]*",))
        assert set(_files(conn)) == {"psx/Bomberman.bin"}

    def test_hidden_and_symlinks_are_skipped(self, conn, tmp_path: Path) -> None:
        lib = tmp_path / "lib"
        (lib / "gb" / ".cache").mkdir(parents=True)
        (lib / "gb" / ".cache" / "x.gb").write_bytes(b"x")
        (lib / "gb" / ".hidden.gb").write_bytes(b"h")
        (lib / "gb" / "real.gb").write_bytes(b"r")
        (lib / "gb" / "link.gb").symlink_to(lib / "gb" / "real.gb")
        report = _scan(conn, lib, detect_root=False)
        assert set(_files(conn)) == {"gb/real.gb"}
        assert report.ignored == 2

    def test_a_fifo_is_ignored_and_does_not_hang(self, conn, tmp_path: Path) -> None:
        """A FIFO (or socket, device) in the folder stopped the scan forever."""
        lib = tmp_path / "lib"
        (lib / "gb").mkdir(parents=True)
        (lib / "gb" / "real.gb").write_bytes(b"r")
        os.mkfifo(lib / "gb" / "pipe.gb")
        report = _scan(conn, lib, detect_root=False)
        assert set(_files(conn)) == {"gb/real.gb"}
        assert report.ignored == 1 and report.seen == 1

    def test_system_change_is_updated_without_reading(self, conn, tmp_path: Path) -> None:
        lib = tmp_path / "lib"
        (lib / "md").mkdir(parents=True)
        (lib / "md" / "s.md").write_bytes(b"s")
        _scan(conn, lib, detect_root=False)
        report = _scan(conn, lib, detect_root=False, aliases={"md": "genesis-custom"})
        assert report.unchanged == 1 and report.hashed_bytes == 0
        assert _files(conn)["md/s.md"]["system"] == "genesiscustom"

    def test_errors_are_recorded(self, conn, tmp_path: Path) -> None:
        lib = tmp_path / "lib"
        (lib / "gb").mkdir(parents=True)
        (lib / "gb" / "bad.zip").write_bytes(b"broken")
        report = _scan(conn, lib, detect_root=False)
        assert report.errors == 1
        assert "bad.zip" in report.error_samples[0]
        assert "cannot read the zip" in _files(conn)["gb/bad.zip"]["error"]

    def test_parallel_threads_give_same_result(self, conn, library: Path) -> None:
        report = _scan(conn, library, threads=4)
        assert report.new == 4
        assert conn.execute("SELECT count(*) FROM member").fetchone()[0] == 1


class TestVolumeKeyMigration:
    """Old key `uuid:U:<relative>` becomes `uuid:U:<fsroot>/<relative>` and loses no rows."""

    @staticmethod
    def _scan_as(conn: Any, root: Path, info: VolumeInfo) -> Any:
        with patch.object(scanner_mod, "volume_info", return_value=info):
            return _scan(conn, root, detect_root=False)

    @staticmethod
    def _old_catalog(conn: Any, root: Path, info: VolumeInfo, legacy: str) -> int:
        report = TestVolumeKeyMigration._scan_as(conn, root, info)
        with conn:
            conn.execute("UPDATE volume SET key = ?", (legacy,))
        return report.new

    def test_fsroot_slash_keeps_the_rows(self, conn, tmp_path: Path) -> None:
        root = tmp_path / "sd"
        (root / "snes").mkdir(parents=True)
        (root / "snes" / "a.sfc").write_bytes(b"a")
        info = VolumeInfo("U", None, None, tmp_path, "/")
        assert self._old_catalog(conn, root, info, "uuid:U:sd") == 1
        (vol_id,) = conn.execute("SELECT id FROM volume").fetchone()
        again = self._scan_as(conn, root, info)
        assert (again.new, again.unchanged, again.removed) == (0, 1, 0)
        assert [tuple(r) for r in conn.execute("SELECT id, key FROM volume")] == [
            (vol_id, "uuid:U:/sd")
        ]

    def test_disk_mounted_elsewhere_keeps_the_rows(self, conn, tmp_path: Path) -> None:
        """The usual case: the SD at a different mount path (FSROOT "/") finds the old volume."""
        a, b = tmp_path / "mnt-a", tmp_path / "mnt-b"
        for m in (a, b):
            (m / "roms" / "snes").mkdir(parents=True)
            (m / "roms" / "snes" / "x.sfc").write_bytes(b"x")
            os.utime(m / "roms" / "snes" / "x.sfc", ns=(10**18, 10**18))
        self._old_catalog(conn, a / "roms", VolumeInfo("U", None, None, a, "/"), "uuid:U:roms")
        again = self._scan_as(conn, b / "roms", VolumeInfo("U", None, None, b, "/"))
        assert (again.new, again.unchanged, again.removed) == (0, 1, 0)
        assert [r[0] for r in conn.execute("SELECT key FROM volume")] == ["uuid:U:/roms"]

    def test_other_fsroot_with_the_same_root_keeps_the_rows(self, conn, tmp_path: Path) -> None:
        root = tmp_path / "x"
        (root / "snes").mkdir(parents=True)
        (root / "snes" / "a.sfc").write_bytes(b"a")
        info = VolumeInfo("U", None, "btrfs", tmp_path, "/home")
        self._old_catalog(conn, root, info, "uuid:U:x")
        again = self._scan_as(conn, root, info)
        assert (again.new, again.unchanged) == (0, 1)
        assert [r[0] for r in conn.execute("SELECT key FROM volume")] == ["uuid:U:/home/x"]

    def test_other_fsroot_elsewhere_gets_its_own_volume(self, conn, tmp_path: Path) -> None:
        """The old key of a different folder (bind mount) is not taken: its rows stay."""
        sd, bind = tmp_path / "sd", tmp_path / "r"
        for d in (sd, bind):
            (d / "snes").mkdir(parents=True)
            (d / "snes" / f"{d.name}.sfc").write_bytes(d.name.encode())
        self._old_catalog(conn, sd, VolumeInfo("U", None, None, sd, "/"), "uuid:U:.")
        report = self._scan_as(conn, bind, VolumeInfo("U", None, None, bind, "/roms"))
        assert (report.new, report.removed) == (1, 0)
        keys = sorted(r[0] for r in conn.execute("SELECT key FROM volume"))
        assert keys == ["uuid:U:.", "uuid:U:/roms"]
        assert conn.execute("SELECT count(*) FROM file").fetchone()[0] == 2

    def test_new_key_already_there_wins(self, conn, tmp_path: Path) -> None:
        root = tmp_path / "sd"
        (root / "snes").mkdir(parents=True)
        (root / "snes" / "a.sfc").write_bytes(b"a")
        info = VolumeInfo("U", None, None, tmp_path, "/")
        self._scan_as(conn, root, info)  # already with the new key
        with conn:
            conn.execute(
                "INSERT INTO volume (device_id, key, root) SELECT device_id, 'uuid:U:sd', root"
                " FROM volume"
            )
        again = self._scan_as(conn, root, info)
        assert again.unchanged == 1
        keys = sorted(r[0] for r in conn.execute("SELECT key FROM volume"))
        assert keys == ["uuid:U:/sd", "uuid:U:sd"]

    def test_other_device_is_not_touched(self, conn, tmp_path: Path) -> None:
        root = tmp_path / "sd"
        (root / "snes").mkdir(parents=True)
        (root / "snes" / "a.sfc").write_bytes(b"a")
        info = VolumeInfo("U", None, None, tmp_path, "/")
        self._old_catalog(conn, root, info, "uuid:U:sd")
        with patch.object(scanner_mod, "volume_info", return_value=info):
            _scan(conn, root, device="pc", detect_root=False)
        rows = sorted(
            tuple(r)
            for r in conn.execute(
                "SELECT d.name, v.key FROM volume v JOIN device d ON d.id = v.device_id"
            )
        )
        assert rows == [("deck", "uuid:U:sd"), ("pc", "uuid:U:/sd")]


def _lib(root: Path, files: dict[str, bytes]) -> Path:
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


class TestEmulationFolder:
    def test_the_wrong_entries_of_an_older_scan_leave(self, conn, tmp_path: Path) -> None:
        """Before, all of `Emulation` went in as the system "roms"."""
        top = _lib(tmp_path / "Emulation", {"bios/b.bin": b"b", "roms/snes/z.sfc": b"z"})
        _scan(conn, top, detect_root=False)
        assert _files(conn)["roms/snes/z.sfc"]["system"] == "roms"
        report = _scan(conn, top)
        assert report.root == top / "roms"
        assert {k: v["system"] for k, v in _files(conn).items()} == {"snes/z.sfc": "snes"}

    def test_a_second_roms_folder_is_told(self, conn, tmp_path: Path, caplog: Any) -> None:
        top = _lib(tmp_path / "hd", {"pc/a.exe": b"a", "roms/snes/z.sfc": b"z"})
        with caplog.at_level(logging.WARNING, logger="test-catalog"):
            assert _scan(conn, top).root == top
        assert str(top / "roms") in caplog.text


class TestErrorsAreRetried:
    def test_a_file_that_failed_is_read_again(self, conn, tmp_path: Path) -> None:
        lib = _lib(tmp_path / "lib", {"snes/x.7z": b"7z", "snes/ok.sfc": b"ok"})
        with patch("emupipeline.catalog.identify.seven_zip_binary", return_value=None):
            assert _scan(conn, lib).errors == 1
            again = _scan(conn, lib)
        assert (again.errors, again.retried, again.unchanged, again.changed) == (1, 1, 1, 0)


class TestWhatIsSkippedIsTold:
    def test_extensions_and_folders_are_counted_by_name(self, conn, tmp_path: Path) -> None:
        lib = _lib(
            tmp_path / "lib",
            {
                "snes/a.sfc": b"a",
                "snes/a.png": b"p",
                "snes/b.PNG": b"q",
                "snes/.x": b"h",
                "snes/titles/t.sfc": b"t",
                "psx/titles/t.bin": b"t",
                "psx/no.bak": b"n",
            },
        )
        report = _scan(conn, lib, ignore_files=("*.bak",))
        assert report.ignored_by == {".png": 2, "hidden": 1, "catalog.ignore_files": 1}
        assert report.ignored == 4
        assert report.skipped_dirs == {"titles": 2}

    def test_pico8_carts_are_games(self, conn, tmp_path: Path) -> None:
        _scan(conn, _lib(tmp_path / "lib", {"pico-8/celeste.p8.png": b"c"}), detect_root=False)
        assert set(_files(conn)) == {"pico-8/celeste.p8.png"}

    def test_audio_tracks_of_a_cue_are_part_of_the_game(self, conn, tmp_path: Path) -> None:
        cue = b'FILE "S.bin" BINARY\nFILE "S 02.ogg" OGG\n'
        lib = _lib(
            tmp_path / "lib",
            {"segacd/S.cue": cue, "segacd/S.bin": b"d", "segacd/S 02.OGG": b"m"}
            | {"segacd/other.ogg": b"o"},
        )
        report = _scan(conn, lib)
        assert set(_files(conn)) == {"segacd/S.cue", "segacd/S.bin", "segacd/S 02.OGG"}
        assert report.ignored_by == {".ogg": 1}

    def test_an_unreadable_cue_does_not_stop_the_scan(self, conn, tmp_path: Path) -> None:
        lib = _lib(tmp_path / "lib", {"segacd/S.cue": b"x", "segacd/m.ogg": b"m"})
        with patch.object(scanner_mod, "read_index_refs", side_effect=OSError("bad")):
            assert _scan(conn, lib).ignored_by == {".ogg": 1}


class TestLinks:
    def test_linked_folders_and_files_are_read(self, conn, tmp_path: Path) -> None:
        sd = _lib(tmp_path / "sd", {"psx/ff7.bin": b"ff7", "one.sfc": b"1"})
        lib = _lib(tmp_path / "lib", {"snes/a.sfc": b"a"})
        (lib / "psx").symlink_to(sd / "psx")
        (lib / "snes" / "one.sfc").symlink_to(sd / "one.sfc")
        report = _scan(conn, lib)
        assert set(_files(conn)) == {"psx/ff7.bin", "snes/a.sfc", "snes/one.sfc"}
        assert _files(conn)["snes/one.sfc"]["size"] == 1
        assert report.unfollowed == []

    def test_loops_and_repeats_are_not_followed_and_are_told(self, conn, tmp_path: Path) -> None:
        sd = _lib(tmp_path / "sd", {"psx/ff7.bin": b"ff7"})
        lib = _lib(tmp_path / "lib", {"genesis/s.md": b"s"})
        (lib / "genesis" / "volta").symlink_to(lib)  # loop
        (lib / "megadrive").symlink_to(lib / "genesis")  # the same folder, in the library
        (lib / "psx").symlink_to(sd / "psx")
        (lib / "zz").symlink_to(sd)  # contains one that was already read
        (sd / "psx" / "volta").symlink_to(sd / "psx")  # loop in the folder of the link
        report = _scan(conn, lib)
        assert set(_files(conn)) == {"genesis/s.md", "psx/ff7.bin"}
        assert sorted(rel for rel, _ in report.unfollowed) == [
            "genesis/volta",
            "megadrive",
            "psx/volta",
            "zz",
        ]

    def test_a_broken_link_keeps_what_was_there(self, conn, tmp_path: Path, caplog: Any) -> None:
        """SD not mounted: the link breaks, but its games did not go away."""
        sd = _lib(tmp_path / "sd", {"psx/ff7.bin": b"ff7"})
        lib = _lib(tmp_path / "lib", {"snes/a.sfc": b"a"})
        (lib / "psx").symlink_to(sd / "psx")
        _scan(conn, lib)
        sd.rename(tmp_path / "outside")
        with caplog.at_level(logging.WARNING, logger="test-catalog"):
            report = _scan(conn, lib)
        assert set(_files(conn)) == {"psx/ff7.bin", "snes/a.sfc"}
        assert report.removed == 0 and report.unfollowed == [("psx", "the target does not exist")]
        assert "psx" in caplog.text

    def test_a_broken_link_with_nothing_cataloged_does_not_stop_the_cleanup(
        self, conn, tmp_path: Path
    ) -> None:
        lib = _lib(tmp_path / "lib", {"snes/a.sfc": b"a", "snes/b.sfc": b"b"})
        (lib / "old").symlink_to(tmp_path / "nothing")
        _scan(conn, lib)
        (lib / "snes" / "b.sfc").unlink()
        assert _scan(conn, lib).removed == 1
