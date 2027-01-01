"""Tests of the trash (core/trash.py, core/state.py, emupipeline trash) — WO-001 T2."""

from __future__ import annotations

import errno
import json
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from emupipeline.core import trash as trash_mod
from emupipeline.core.hashing import file_sha256
from emupipeline.core.trash import Trash, TrashError, list_runs, purge, restore
from emupipeline.core.verify import Verified

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

# A real WebP (Clean decodes it before it discards the original — WO-001 T3).
_VALID_WEBP = (_FIXTURES / "valid.webp").read_bytes()


def _file(path: Path, data: bytes = b"original contents") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _manifest(run_dir: Path) -> list[dict]:
    lines = (run_dir / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines]


class TestDiscard:
    def test_moves_into_base_trash_and_records(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "images" / "sf2.png")
        digest = file_sha256(src)
        t = Trash(base, "20261204-010101-aaaaaa")

        held = t.discard(src, step="Clean", reason="converted")

        assert not src.exists()
        folder = base / "images" / ".emupipeline-original"
        assert held == folder / t.run_id / "files" / "sf2.png"
        assert held is not None and file_sha256(held) == digest
        (entry,) = _manifest(folder / t.run_id)
        assert entry["source"] == str(src)
        assert entry["sha256"] == digest
        assert entry["step"] == "Clean"
        assert entry["size"] == len(b"original contents")
        assert t.summary.files == 1
        assert t.summary.bytes == entry["size"]

    def test_cross_device_error_keeps_source(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        exdev = OSError(errno.EXDEV, "Invalid cross-device link")
        with patch.object(Path, "replace", side_effect=exdev), pytest.raises(TrashError):
            Trash(base, "r1").discard(src, step="s", reason="x")
        assert src.read_bytes() == b"original contents"

    def test_same_file_twice_gets_suffix(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        first = t.discard(_file(base / "a.png", b"1"), step="s", reason="x")
        second = t.discard(_file(base / "a.png", b"2"), step="s", reason="x")
        assert first is not None and second is not None
        assert first.read_bytes() == b"1"
        assert second.name == "a.png.1"


def _gone(base: Path, run_id: str, src: Path, **kw: Any) -> None:
    """As an old version left it (`permanent`): deleted, with a line without `trash_path`."""
    held = Trash(base, run_id).discard(src, step="s", reason="x", **kw)
    held.unlink()
    manifest = held.parents[1] / "manifest.jsonl"
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(text.replace(json.dumps(str(held)), "null"), encoding="utf-8")


class TestRestore:
    def test_restores_byte_identical(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        srcs = [_file(base / "imgs" / f"{n}.png", n.encode() * 50) for n in ("a", "b")]
        digests = [file_sha256(p) for p in srcs]
        t = Trash(base, "r1")
        for p in srcs:
            t.discard(p, step="s", reason="x")

        res = restore(base, "r1")

        assert sorted(res.restored) == sorted(str(p) for p in srcs)
        assert [file_sha256(p) for p in srcs] == digests
        assert restore(base, "r1").already == res.restored  # second time: nothing to do

    @pytest.mark.parametrize("replace", [False, True])
    def test_a_file_put_aside_twice_comes_back_as_the_first_version(
        self, tmp_path: Path, replace: bool
    ) -> None:
        """Preset and then upscale in the same run: the original comes back, not the intermediate
        one."""
        base = tmp_path / "base"
        src = _file(base / "sf2.webp", b"original")
        t = Trash(base, "r1")
        t.discard(src, step="presets", reason="x")
        _file(src, b"after the preset")
        t.discard(src, step="upscale", reason="x")
        _file(src, b"after the upscale")

        res = restore(base, "r1", replace_existing=True)
        assert src.read_bytes() == b"original"
        assert res.restored == [str(src)] and res.superseded == [str(src)]
        # The intermediate one is still kept; a second restore does not bring it back.
        again = restore(base, "r1", replace_existing=replace)
        assert src.read_bytes() == b"original"
        assert again.superseded == [str(src)] and again.restored == []

    def test_after_an_intermediate_version_the_other_files_still_come_back(
        self, tmp_path: Path
    ) -> None:
        base = tmp_path / "base"
        a = _file(base / "a.webp", b"a original")
        t = Trash(base, "r1")
        t.discard(a, step="presets", reason="x")
        _file(a, b"a half")
        t.discard(a, step="upscale", reason="x")
        b = _file(base / "b.webp", b"b original")
        t.discard(b, step="upscale", reason="x")
        res = restore(base, "r1", replace_existing=True)
        assert a.read_bytes() == b"a original" and b.read_bytes() == b"b original"
        assert sorted(res.restored) == sorted([str(a), str(b)])

    def test_dry_run_moves_nothing(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        Trash(base, "r1").discard(src, step="s", reason="x")
        res = restore(base, "r1", dry_run=True)
        assert res.restored == [str(src)]
        assert not src.exists()

    def test_existing_file_is_not_overwritten(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.mp4", b"old")
        Trash(base, "r1").discard(src, step="s", reason="x")
        src.write_bytes(b"new")
        res = restore(base, "r1")
        assert res.conflicts == [str(src)]
        assert src.read_bytes() == b"new"

    def test_replace_existing_sends_current_to_trash(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.mp4", b"old")
        Trash(base, "r1").discard(src, step="s", reason="x")
        src.write_bytes(b"new")
        res = restore(base, "r1", replace_existing=True)
        assert res.replaced == [str(src)]
        assert src.read_bytes() == b"old"
        swap = [r for r in list_runs(base) if r.run_id.startswith("restore-r1-")]
        assert len(swap) == 1
        assert swap[0].files == 1  # the "new" one is kept, and can also be restored

    def test_changed_trash_file_is_not_restored(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        held = Trash(base, "r1").discard(src, step="s", reason="x")
        assert held is not None
        held.write_bytes(b"tampered")
        res = restore(base, "r1")
        assert res.corrupt == [str(src)]
        assert not src.exists()

    def test_unknown_run(self, tmp_path: Path) -> None:
        with pytest.raises(TrashError, match="Cannot find"):
            restore(tmp_path, "does-not-exist")


class TestListAndPurge:
    def _age(self, base: Path, run_id: str, created: str) -> None:
        from emupipeline.core import state

        with state.connect(base) as conn:
            conn.execute("UPDATE trash_dirs SET created = ? WHERE run_id = ?", (created, run_id))

    def test_list_counts_and_sizes(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        t.discard(_file(base / "a", b"12345"), step="s", reason="x")
        t.discard(_file(base / "b", b"123"), step="s", reason="x")
        (info,) = list_runs(base)
        assert (info.run_id, info.files, info.bytes) == ("r1", 2, 8)

    def test_disconnected_disk_is_reported(self, tmp_path: Path) -> None:
        import shutil

        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        run_dir = base / ".emupipeline-original" / "r1"
        shutil.move(str(run_dir), str(tmp_path / "turned-off"))
        (info,) = list_runs(base)
        assert info.missing_dirs == [run_dir]

    @pytest.mark.parametrize("days", [float("nan"), -1.0, float("-inf")])
    def test_nonsense_ages_are_refused(self, tmp_path: Path, days: float) -> None:
        """`--older-than nan` deleted all the runs (created >= nan is always false)."""
        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a.png"), step="s", reason="x")
        for dry in (True, False):
            with pytest.raises(TrashError) as info:
                purge(base, older_than_days=days, dry_run=dry)
            assert str(info.value) == (
                f"This age is not valid: {days} days. Use a number of days that is 0 or more."
            )
        assert [r.run_id for r in list_runs(base)] == ["r1"]

    def test_purge_only_old_runs(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "old").discard(_file(base / "a"), step="s", reason="x")
        Trash(base, "new").discard(_file(base / "b"), step="s", reason="x")
        self._age(base, "old", "2020-01-01T00:00:00")

        assert [r.run_id for r in purge(base, older_than_days=30, dry_run=True)] == ["old"]
        assert (base / ".emupipeline-original" / "old").exists()

        purged = purge(base, older_than_days=30)

        assert [r.run_id for r in purged] == ["old"]
        assert not (base / ".emupipeline-original" / "old").exists()
        assert [r.run_id for r in list_runs(base)] == ["new"]

    def test_newer_state_db_is_refused(self, tmp_path: Path) -> None:
        import sqlite3

        from emupipeline.core import state

        path = state.state_path(tmp_path)
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("PRAGMA user_version = 99")
        with pytest.raises(state.StateError, match="newer"), state.connect(tmp_path):
            pass


class TestStateReadOnly:
    """`state.read_only`: reads an old database without a migration and without WAL."""

    @staticmethod
    def _old_db(base: Path) -> Path:
        import sqlite3

        from emupipeline.core import state

        held = base / "img" / ".emupipeline-original" / "r1"
        _file(held / "a.png", b"kept")
        (held / "manifest.jsonl").write_text(
            json.dumps({"source": str(base / "img" / "a.png"),
                        "trash_path": str(held / "a.png"), "size": 8}) + "\n",
            encoding="utf-8",
        )  # fmt: skip
        path = state.state_path(base)
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(state._MIGRATIONS[1])
            conn.execute("INSERT INTO trash_dirs VALUES ('r1', ?, 'x')", (str(held),))
            conn.execute("PRAGMA user_version = 1")
        return path

    @staticmethod
    def _version_and_mode(path: Path) -> tuple[int, str]:
        import sqlite3

        with closing(sqlite3.connect(path)) as conn:
            ((version,),) = conn.execute("PRAGMA user_version").fetchall()
            ((mode,),) = conn.execute("PRAGMA journal_mode").fetchall()
        return int(version), str(mode)

    def test_read_only_leaves_an_old_database_as_it_is(self, tmp_path: Path) -> None:
        from emupipeline.core import state

        path = self._old_db(tmp_path)
        before = path.read_bytes()
        with state.read_only(tmp_path) as conn:
            assert conn.execute("SELECT run_id FROM trash_dirs").fetchall() == [("r1",)]
        assert path.read_bytes() == before
        assert self._version_and_mode(path) == (1, "delete")
        assert sorted(p.name for p in path.parent.iterdir()) == ["state.db"]

    def test_default_migrates_and_turns_on_wal(self, tmp_path: Path) -> None:
        from emupipeline.core import state

        path = self._old_db(tmp_path)
        (run,) = list_runs(tmp_path)
        assert run.run_id == "r1"
        assert self._version_and_mode(path) == (state.SCHEMA_VERSION, "wal")

    def test_read_only_without_a_database_creates_nothing(self, tmp_path: Path) -> None:
        import sqlite3

        from emupipeline.core import state

        with pytest.raises(sqlite3.OperationalError), state.read_only(tmp_path):
            pass
        assert list(tmp_path.iterdir()) == []

    def test_read_only_refuses_a_newer_database(self, tmp_path: Path) -> None:
        import sqlite3

        from emupipeline.core import state

        path = self._old_db(tmp_path)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("PRAGMA user_version = 99")
        with pytest.raises(state.StateError, match="newer"), state.read_only(tmp_path):
            pass


# ---------------------------------------------------------------------------
# Destructive steps: NORMAL → trash → restore → identical originals
# ---------------------------------------------------------------------------


class TestStepsUseTrash:
    def _restore_all(self, base: Path) -> list[str]:
        (info,) = [r for r in list_runs(base) if not r.run_id.startswith("restore-")]
        res = restore(base, info.run_id)
        assert not res.conflicts and not res.corrupt
        return res.restored

    def test_convert(self, config_factory, tmp_project: Path, fake_magick) -> None:
        """The converted PNG stays in .emupipeline-original and comes back with restore (WO-005)."""
        config_factory()
        from emupipeline.steps.step_convert import WebPConverter

        out = tmp_project / "output" / "images"
        png = _file(out / "sf2.png", b"\x89PNG" * 40 + b"IEND")
        digest = file_sha256(png)
        WebPConverter().run()
        assert not png.exists() and (out / "sf2.webp").is_file()
        assert self._restore_all(tmp_project) == [str(png)]
        assert file_sha256(png) == digest
        assert not (out / "sf2.webp").exists()  # the output does not stay next to the original

    def test_compress_cue_and_bin(self, config_factory, tmp_project: Path) -> None:
        config_factory({"compress": {"delete_original": True}})
        from emupipeline.steps.step_compress import RomCompressor

        ps1 = tmp_project / "source" / "roms" / "ps1"
        bin_ = _file(ps1 / "game.bin", b"B" * 3000)
        cue = _file(ps1 / "game.cue", b'FILE "game.bin" BINARY\n  TRACK 01 MODE2/2352\n')
        digests = {p: file_sha256(p) for p in (bin_, cue)}
        rc = RomCompressor()

        def fake_compress(fmt, src, dest, **kw):
            dest.write_bytes(b"C" * 1000)
            return True

        with (
            patch("emupipeline.steps.step_compress.binary_path", return_value="/usr/bin/true"),
            patch.object(rc, "_compress", side_effect=fake_compress),
            patch(
                "emupipeline.steps.step_compress.verify.disc_image",
                return_value=Verified(),
            ),
        ):
            rc.run()
        assert not bin_.exists() and not cue.exists()
        assert rc.trashed_bytes == 3000 + len(b'FILE "game.bin" BINARY\n  TRACK 01 MODE2/2352\n')
        self._restore_all(tmp_project)
        assert {p: file_sha256(p) for p in (bin_, cue)} == digests

    def _optimize(self, config_factory, tmp_project: Path, name: str) -> tuple[Path, str]:
        from tests.conftest import FakePrograms, probed

        videos = tmp_project / "source" / "videos"
        src = _file(videos / name, b"VIDEO-ORIGINAL" * 100)
        digest = file_sha256(src)
        config_factory({"videos": {"extensions": [".mkv", ".mp4"]}})
        from emupipeline.steps.step_optimize import VideoOptimizer

        opt = VideoOptimizer()
        programs = FakePrograms()
        programs.on("ffprobe", out=probed("h264"))
        programs.on("ffmpeg", lambda cmd: Path(cmd[-1]).write_bytes(b"NEWS" * 50) and None)

        with (
            patch("emupipeline.core.exec.subprocess.run", programs),
            patch("emupipeline.steps.step_optimize.verify.video", return_value=Verified()),
        ):
            opt.run()
        assert opt.get_stats().get("optimized") == 1
        return src, digest

    def test_optimize_other_container(
        self, config_factory, tmp_project: Path, fake_ffmpeg: None
    ) -> None:
        src, digest = self._optimize(config_factory, tmp_project, "intro.mkv")
        assert not src.exists()
        assert src.with_suffix(".mp4").read_bytes() == b"NEWS" * 50
        self._restore_all(tmp_project)
        assert file_sha256(src) == digest
        # Before: intro.mkv came back and intro.mp4 stayed next to it (optimize skipped the two).
        assert not src.with_suffix(".mp4").exists()

    def test_optimize_mp4_in_place_keeps_original_in_trash(
        self, config_factory, tmp_project: Path, fake_ffmpeg: None
    ) -> None:
        src, digest = self._optimize(config_factory, tmp_project, "intro.mp4")
        assert src.read_bytes() == b"NEWS" * 50  # replaced in place
        (info,) = list_runs(tmp_project)
        # The unchanged output of the run itself goes out (kept) and the original comes back.
        res = restore(tmp_project, info.run_id, dry_run=True)
        assert res.conflicts == [] and res.restored == [str(src)]
        res = restore(tmp_project, info.run_id)
        assert res.conflicts == [] and res.removed_outputs == [str(src)]
        assert file_sha256(src) == digest

    def test_organize_overwrite(self, config_factory, tmp_project: Path, sample_dat: Path) -> None:
        config_factory({"images": {"overwrite": True, "organization_mode": "flat"}})
        from emupipeline.core.dat_manager import DatMaster
        from emupipeline.steps.step_organize import ImageOrganizer

        org = ImageOrganizer()
        org._dat = DatMaster(sample_dat)
        out = tmp_project / "output" / "images"
        old = _file(out / "sf2.png", b"OLD-PICTURE")
        digest = file_sha256(old)
        src = _file(tmp_project / "source" / "images" / "sf2.png", b"BM-NEW-PICTURE")
        assert org._match_and_place(src, out) == "copied"
        assert old.read_bytes() == b"BM-NEW-PICTURE"
        (info,) = list_runs(tmp_project)
        restore(tmp_project, info.run_id, replace_existing=True)
        assert file_sha256(old) == digest


# ---------------------------------------------------------------------------
# Summary of the run and the command `emupipeline trash`
# ---------------------------------------------------------------------------


class TestSummaryAndCli:
    def test_pipeline_reports_trash(self, config_factory, tmp_project: Path) -> None:
        from emupipeline.core.execution_mode import ExecutionMode
        from emupipeline.core.pipeline import Pipeline
        from emupipeline.core.registry import get_step

        config_factory()
        target = _file(tmp_project / "output" / "junk.txt", b"12345")

        def fake_run(self, **kw) -> None:
            self.discard(target, reason="test")

        with patch.object(get_step("compare_folders"), "run", fake_run):
            result = Pipeline([get_step("compare_folders")], ExecutionMode.NORMAL).run()
        assert result.trash["files"] == 1
        assert result.trash["bytes"] == 5
        assert result.run_id
        restore(tmp_project, result.run_id)
        assert target.read_bytes() == b"12345"

    def test_summary_line(self) -> None:
        from emupipeline.core.pipeline import trash_summary_line

        assert trash_summary_line(0, 0, "r") is None
        line = trash_summary_line(3, 2048, "r1")
        assert line is not None
        assert "3 file(s) in the folder of kept files (2.0 KB)" in line
        assert ".emupipeline-original" in line and "trash" not in line.replace(
            "emupipeline trash", ""
        )
        assert "emupipeline trash restore r1" in line

    def test_cli_list_restore_purge(self, config_factory, tmp_project: Path, capsys) -> None:
        from emupipeline.trash.cli import main

        config_factory()
        src = _file(tmp_project / "a.png", b"x" * 10)
        Trash(tmp_project, "20200101-000000-abcdef").discard(src, step="s", reason="x")

        assert main(["list"]) == 0
        assert "20200101-000000-abcdef" in capsys.readouterr().out

        assert main(["restore", "20200101-000000-abcdef", "--dry-run"]) == 0
        assert "Would restore" in capsys.readouterr().out
        assert not src.exists()

        assert main(["restore", "20200101-000000-abcdef"]) == 0
        assert src.exists()

        Trash(tmp_project, "old").discard(src, step="s", reason="x")
        from emupipeline.core import state

        with state.connect(tmp_project) as conn:
            conn.execute("UPDATE trash_dirs SET created = '2020-01-01T00:00:00'")
        assert main(["purge", "--older-than", "1"]) == 0
        assert "Deleted: old" in capsys.readouterr().out
        assert main(["restore", "does-not-exist"]) == 2

    @pytest.mark.parametrize("dry", [True, False])
    def test_purge_with_the_disk_unplugged_does_not_say_deleted(
        self, config_factory, tmp_project: Path, capsys, dry: bool
    ) -> None:
        """Before: "Deleted … 0 B free", and the files were still on the disk that was not
        connected."""
        from emupipeline.core import state
        from emupipeline.trash.cli import main

        config_factory()
        Trash(tmp_project, "old").discard(_file(tmp_project / "a.png", b"x"), step="s", reason="x")
        kept = tmp_project / ".emupipeline-original"
        kept.rename(tmp_project / "turned-off")
        with state.connect(tmp_project) as conn:
            conn.execute("UPDATE trash_dirs SET created = '2020-01-01T00:00:00'")
        assert main(["purge", "--older-than", "1", *(["--dry-run"] if dry else [])]) == 0
        out = capsys.readouterr().out
        assert "Delete" not in out and "free now" not in out and "to free" not in out
        assert "old" in out and "not found (is the disk off?)" in out and str(kept) in out
        assert "stays" in out


class TestCliNonUtf8Names:
    """A latin-1 name (surrogate) in a UTF-8 terminal: the command does not stop in the middle."""

    def test_restore_prints_the_name_escaped(
        self, config_factory, tmp_project: Path, strict_stdio
    ) -> None:
        """Before: the files came back and the print raised UnicodeEncodeError (traceback)."""
        import os

        from emupipeline.trash.cli import main

        config_factory()
        src = _file(tmp_project / "imgs" / os.fsdecode(b"jog\xe9.png"), b"x")
        Trash(tmp_project, "20200101-000000-abcdef").discard(src, step="s", reason="x")
        with strict_stdio() as read:
            assert main(["list"]) == 0
            assert main(["restore", "20200101-000000-abcdef", "--dry-run"]) == 0
            assert main(["restore", "20200101-000000-abcdef"]) == 0
        assert src.read_bytes() == b"x"
        out, _err = read()
        assert "Restored: " in out and "jog\\xe9.png" in out

    def test_failure_lines_are_escaped(
        self, config_factory, tmp_project: Path, strict_stdio
    ) -> None:
        import os

        from emupipeline.trash.cli import main

        config_factory()
        src = _file(tmp_project / os.fsdecode(b"caf\xe9.png"), b"x")
        Trash(tmp_project, "r1").discard(src, step="s", reason="x")
        with (
            patch.object(Path, "replace", side_effect=OSError(f"denied: {src}")),
            strict_stdio() as read,
        ):
            assert main(["restore", "r1"]) == 1
        out, _err = read()
        assert out.count("caf\\xe9.png") == 2


class TestCliWithoutConfig:
    """Without a configuration (or with an incorrect one): message and code 2, no traceback."""

    @pytest.mark.parametrize("argv", [["list"], ["restore", "r1"], ["purge", "--older-than", "1"]])
    def test_nothing_configured(self, tmp_path: Path, monkeypatch, capsys, argv) -> None:
        from emupipeline.trash.cli import main

        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        assert main(argv) == 2
        assert "emupipeline --web" in capsys.readouterr().err

    def test_invalid_config(self, tmp_path: Path, monkeypatch, capsys) -> None:
        from emupipeline.trash.cli import main

        bad = tmp_path / "config.yaml"
        bad.write_text("videos: {crf: much}\n", encoding="utf-8")
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(bad))
        assert main(["list"]) == 2
        assert "crf" in capsys.readouterr().err


class TestRemainingBranches:
    """Branches of errors and rare cases: the target of trash.py is 100% (WO-001 T14)."""

    def test_discard_refuses_directory(self, tmp_path: Path) -> None:
        (tmp_path / "folder").mkdir()
        with pytest.raises(TrashError, match="Not a file"):
            Trash(tmp_path, "r1").discard(tmp_path / "folder", step="s", reason="x")

    def test_permanent_entries_are_listed_and_not_restored(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        _gone(base, "r1", src)
        manifest = base / ".emupipeline-original" / "r1" / "manifest.jsonl"
        manifest.write_text(manifest.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        (info,) = list_runs(base)
        assert (info.permanent, info.files) == (1, 0)
        assert restore(base, "r1").permanent == [str(src)]

    def test_run_dir_without_manifest(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        (base / ".emupipeline-original" / "r1" / "manifest.jsonl").unlink()
        (info,) = list_runs(base)
        assert info.files == 0

    def test_replace_existing_dry_run_touches_nothing(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.mp4", b"old")
        Trash(base, "r1").discard(src, step="s", reason="x")
        src.write_bytes(b"new")
        res = restore(base, "r1", replace_existing=True, dry_run=True)
        assert res.replaced == res.restored == [str(src)]
        assert src.read_bytes() == b"new"
        assert [r.run_id for r in list_runs(base)] == ["r1"]

    def test_purge_refuses_unexpected_folder(self, tmp_path: Path) -> None:
        from emupipeline.core import state

        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        odd = tmp_path / "my-files"
        odd.mkdir()
        with state.connect(base) as conn:
            conn.execute(
                "UPDATE trash_dirs SET trash_dir = ?, created = ?",
                (str(odd), "2020-01-01T00:00:00"),
            )
        with pytest.raises(TrashError, match="was not deleted"):
            purge(base, older_than_days=1)
        assert odd.exists()

    def test_other_move_error_keeps_source(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        with (
            patch.object(Path, "replace", side_effect=PermissionError("denied")),
            pytest.raises(TrashError, match="Cannot move"),
        ):
            Trash(base, "r1").discard(src, step="s", reason="x")
        assert src.read_bytes() == b"original contents"

    def test_replace_existing_uses_one_swap_run(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        srcs = [_file(base / f"{n}.mp4", b"old") for n in ("a", "b")]
        t = Trash(base, "r1")
        for p in srcs:
            t.discard(p, step="s", reason="x")
            p.write_bytes(b"new")
        res = restore(base, "r1", replace_existing=True)
        assert sorted(res.replaced) == sorted(str(p) for p in srcs)
        swaps = [r for r in list_runs(base) if r.run_id.startswith("restore-")]
        assert len(swaps) == 1 and swaps[0].files == 2


class TestMutationGaps:
    """Gaps that the mutation test found (EVS-WO-003 T15): each test kills mutants."""

    def test_summary_dict_and_counters(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        t.discard(_file(base / "a", b"12345"), step="s", reason="x")
        t.discard(_file(base / "b", b"123"), step="s", reason="x")
        assert t.summary.to_dict() == {
            "files": 2,
            "bytes": 8,
            "trash_dirs": [str(base / ".emupipeline-original" / "r1")],
        }

    def test_dangling_symlink_is_moved_without_hash(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        base.mkdir()
        link = base / "link.png"
        link.symlink_to(base / "does-not-exist.png")
        held = Trash(base, "r1").discard(link, step="s", reason="x")
        assert held is not None and held.is_symlink()
        (entry,) = _manifest(base / ".emupipeline-original" / "r1")
        assert entry["sha256"] == ""

    def test_cross_device_message(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        exdev = OSError(errno.EXDEV, "Invalid cross-device link")
        with patch.object(Path, "replace", side_effect=exdev), pytest.raises(TrashError) as info:
            Trash(base, "r1").discard(src, step="s", reason="x")
        assert str(info.value) == (
            f"{src} and the folder of kept files {base / '.emupipeline-original'} are on "
            "different disks; the file was not changed."
        )

    def test_manifest_fields_are_readable(self, tmp_path: Path) -> None:
        import re

        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="by hand, déjà")
        run_dir = base / ".emupipeline-original" / "r1"
        (entry,) = _manifest(run_dir)
        assert entry["reason"] == "by hand, déjà"
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", entry["time"])
        # Readable for people: an accent is written as an accent, not as \u00e0.
        assert "by hand, déjà" in (run_dir / "manifest.jsonl").read_text(encoding="utf-8")

    def test_free_name_counts_up_and_reserves(self, tmp_path: Path) -> None:
        t = Trash(tmp_path, "r1")
        wanted = tmp_path / "files" / "a.png"
        names = [t._free_name(wanted).name for _ in range(3)]
        assert names == ["a.png", "a.png.1", "a.png.2"]
        other = tmp_path / "files" / "b.png"
        _file(other)  # it exists on the disk already, without a reservation
        assert Trash(tmp_path, "r2")._free_name(other).name == "b.png.1"


class TestMutationGapsListRestorePurge:
    """List, restore, and delete (EVS-WO-003 T15)."""

    def test_list_is_newest_first_and_survives_a_missing_dir(self, tmp_path: Path) -> None:
        import shutil

        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a", b"123"), step="s", reason="x")
        Trash(base, "r2").discard(_file(base / "b"), step="s", reason="x")
        shutil.rmtree(base / ".emupipeline-original" / "r2")  # the newest one went away
        runs = list_runs(base)
        assert [r.run_id for r in runs] == ["r2", "r1"]
        assert (runs[1].files, runs[1].bytes) == (1, 3)

    def test_list_counts_permanent_and_entries_without_size(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        _gone(base, "r1", _file(base / "a"))
        _gone(base, "r1", _file(base / "b"))
        t = Trash(base, "r2")
        t.discard(_file(base / "c"), step="s", reason="x")
        manifest = base / ".emupipeline-original" / "r2" / "manifest.jsonl"
        (entry,) = _manifest(manifest.parent)
        del entry["size"]
        manifest.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        info = {r.run_id: r for r in list_runs(base)}
        assert info["r1"].permanent == 2
        assert (info["r2"].files, info["r2"].bytes) == (1, 0)

    @pytest.mark.parametrize("first", ["permanent", "conflict", "corrupt"])
    def test_one_skipped_entry_does_not_stop_the_rest(self, tmp_path: Path, first: str) -> None:
        base = tmp_path / "base"
        a, b = _file(base / "a"), _file(base / "b")
        if first == "permanent":
            _gone(base, "r1", a)
        else:
            held = Trash(base, "r1").discard(a, step="s", reason="x")
        if first == "conflict":
            _file(a, b"new")
        if first == "corrupt":
            assert held is not None
            held.write_bytes(b"tampered")
        Trash(base, "r1").discard(b, step="s", reason="x")
        assert restore(base, "r1").restored == [str(b)]

    def test_swap_entry_says_why(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.mp4", b"old")
        Trash(base, "r1").discard(src, step="s", reason="x")
        src.write_bytes(b"new")
        restore(base, "r1", replace_existing=True)
        (swap,) = [r for r in list_runs(base) if r.run_id.startswith("restore-r1-")]
        (entry,) = _manifest(swap.trash_dirs[0])
        assert (entry["step"], entry["reason"]) == ("trash restore", "restore of r1")

    def _created(self, base: Path, run_id: str) -> float:
        import time

        (info,) = [r for r in list_runs(base) if r.run_id == run_id]
        return time.mktime(time.strptime(info.created, "%Y-%m-%dT%H:%M:%S"))

    def test_purge_age_boundary(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        created = self._created(base, "r1")
        with patch.object(trash_mod.time, "time", lambda: created + 86400):
            assert purge(base, older_than_days=1, dry_run=True) == []  # exactly 1 day
        with patch.object(trash_mod.time, "time", lambda: created + 86400.5):
            assert [r.run_id for r in purge(base, older_than_days=1, dry_run=True)] == ["r1"]

    def test_purge_skips_new_runs_and_goes_on(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        Trash(base, "r2").discard(_file(base / "b"), step="s", reason="x")
        TestListAndPurge()._age(base, "r1", "2020-01-01T00:00:00")
        assert [r.run_id for r in purge(base, older_than_days=30)] == ["r1"]

    def test_purge_refuses_run_named_folder_outside_a_trash(self, tmp_path: Path) -> None:
        from emupipeline.core import state

        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        odd = tmp_path / "my-files" / "r1"  # correct name, incorrect place
        odd.mkdir(parents=True)
        with state.connect(base) as conn:
            conn.execute(
                "UPDATE trash_dirs SET trash_dir = ?, created = ?",
                (str(odd), "2020-01-01T00:00:00"),
            )
        with pytest.raises(TrashError, match="was not deleted"):
            purge(base, older_than_days=1)
        assert odd.exists()


class TestOriginalsFolder:
    """EVS-WO-004 T1: what is discarded stays in .emupipeline-original, next to the file."""

    def test_goes_next_to_the_file(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "images" / "arcade" / "sf2.png")
        held = Trash(base, "r1").discard(src, step="s", reason="x")
        folder = base / "images" / "arcade" / ".emupipeline-original"
        assert held == folder / "r1" / "files" / "sf2.png"
        assert held.read_bytes() == b"original contents"
        (entry,) = _manifest(folder / "r1")
        assert entry["source"] == str(src)

    def test_es_de_skips_the_folder(self, tmp_path: Path) -> None:
        """ES-DE ≥ 3.1.0 does not load a subfolder with noload.txt (D16, WO-004 F2)."""
        base = tmp_path / "base"
        t = Trash(base, "r1")
        t.discard(_file(base / "a.zip"), step="s", reason="x")
        t.discard(_file(base / "b.zip"), step="s", reason="x")
        marker = base / ".emupipeline-original" / "noload.txt"
        assert marker.is_file() and marker.read_bytes() == b""

    def test_file_anywhere_stays_in_its_own_folder(self, tmp_path: Path) -> None:
        """In the home, on an external disk, outside the base_dir: always next to it (same disk)."""
        base = tmp_path / "base"
        base.mkdir()
        for src in (_file(Path.home() / "Emulation" / "v.mp4"), _file(tmp_path / "hd" / "g.iso")):
            held = Trash(base, "r1").discard(src, step="s", reason="x")
            assert held == src.parent / ".emupipeline-original" / "r1" / "files" / src.name

    def test_purge_removes_the_folder_when_empty(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        Trash(base, "r2").discard(_file(base / "b"), step="s", reason="x")
        TestListAndPurge()._age(base, "r1", "2020-01-01T00:00:00")
        purge(base, older_than_days=30)
        folder = base / ".emupipeline-original"
        assert sorted(p.name for p in folder.iterdir()) == ["noload.txt", "r2"]
        TestListAndPurge()._age(base, "r2", "2020-01-01T00:00:00")
        purge(base, older_than_days=30)
        assert not folder.exists()

    def test_purge_works_when_the_marker_was_deleted(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "a"), step="s", reason="x")
        (base / ".emupipeline-original" / "noload.txt").unlink()  # the user deleted it
        TestListAndPurge()._age(base, "r1", "2020-01-01T00:00:00")
        assert [r.run_id for r in purge(base, older_than_days=1)] == ["r1"]
        assert not (base / ".emupipeline-original").exists()

    @pytest.mark.parametrize("old", [".emupipeline-trash", "trash"])
    def test_old_trash_folders_still_work(self, tmp_path: Path, old: str) -> None:
        """Runs of the old trash can still be listed, restored, and deleted."""
        base = tmp_path / "base"
        src = _file(base / "a.png")
        run_dir, held = _legacy_run(base, src, tmp_path / old / "r0")
        (info,) = list_runs(base)
        assert info.files == 1
        assert restore(base, "r0").restored == [str(src)]
        held.parent.mkdir(parents=True, exist_ok=True)
        src.replace(held)
        assert [r.run_id for r in purge(base, older_than_days=1)] == ["r0"]
        assert not run_dir.exists()

    def test_old_run_restores_into_a_deleted_folder(self, tmp_path: Path) -> None:
        """The old trash was outside the folder: the source folder can be missing now."""
        import shutil

        base = tmp_path / "base"
        src = _file(base / "x" / "y" / "a.png")
        _legacy_run(base, src, base / ".emupipeline-trash" / "r0")
        shutil.rmtree(base / "x")
        assert restore(base, "r0").restored == [str(src)]
        assert src.read_bytes() == b"original contents"

    def test_restore_reports_a_disconnected_old_trash(self, tmp_path: Path) -> None:
        import shutil

        base = tmp_path / "base"
        Trash(base, "r0").discard(_file(base / "a"), step="s", reason="x")
        hd_run, _ = _legacy_run(
            base, _file(tmp_path / "hd" / "b"), tmp_path / "hd" / "trash" / "r0"
        )
        shutil.rmtree(tmp_path / "hd")  # disk not connected
        res = restore(base, "r0")
        assert res.missing_dirs == [str(hd_run)]
        assert res.restored == [str(base / "a")]


def _legacy_run(base: Path, src: Path, run_dir: Path) -> tuple[Path, Path]:
    """A run in the format of the old trash (outside the folder of the file)."""
    from emupipeline.core import state

    held = run_dir / "files" / src.name
    held.parent.mkdir(parents=True)
    src.replace(held)
    entry = {"source": str(src), "trash_path": str(held), "step": "s", "reason": "x",
             "sha256": file_sha256(held), "size": held.stat().st_size,
             "time": "2020-01-01T00:00:00", "mode": "trash"}  # fmt: skip
    (run_dir / "manifest.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    with state.connect(base) as conn:
        conn.execute(
            "INSERT INTO trash_dirs (run_id, trash_dir, created) VALUES (?, ?, ?)",
            ("r0", str(run_dir), "2020-01-01T00:00:00"),
        )
    return run_dir, held


class TestRunLock:
    """Failure report, item 4: restore and delete also wait for the other run."""

    def _kept(self, tmp_path: Path) -> Path:
        src = _file(tmp_path / "a.png", b"x" * 10)
        Trash(tmp_path, "20200101-000000-abcdef").discard(src, step="s", reason="x")
        return src

    def test_restore_and_purge_are_refused_while_a_run_holds_the_lock(self, tmp_path: Path) -> None:
        from emupipeline.core import runlock

        src = self._kept(tmp_path)
        with runlock.hold(tmp_path, "a run of steps"):
            with pytest.raises(runlock.RunInProgress):
                restore(tmp_path, "20200101-000000-abcdef")
            with pytest.raises(runlock.RunInProgress):
                purge(tmp_path, older_than_days=0)
        assert not src.exists()  # nothing changed

    def test_dry_run_does_not_need_the_lock(self, tmp_path: Path) -> None:
        from emupipeline.core import runlock

        self._kept(tmp_path)
        with runlock.hold(tmp_path, "a run of steps"):
            assert restore(tmp_path, "20200101-000000-abcdef", dry_run=True).restored
            assert purge(tmp_path, older_than_days=0, dry_run=True)

    def test_released_after_use(self, tmp_path: Path) -> None:
        from emupipeline.core import runlock

        src = self._kept(tmp_path)
        restore(tmp_path, "20200101-000000-abcdef")
        assert src.exists()
        with runlock.hold(tmp_path, "after"):
            pass

    def test_cli_says_who_holds_it(self, config_factory, tmp_project: Path, capsys) -> None:
        from emupipeline.core import runlock
        from emupipeline.trash.cli import main

        config_factory()
        self._kept(tmp_project)
        with runlock.hold(tmp_project, "a run of steps"):
            assert main(["restore", "20200101-000000-abcdef"]) == 2
        assert "a different run is changing the files" in capsys.readouterr().err


class TestLockDetails:
    """Who holds the lock, and the dry_run that is passed (mutation)."""

    def test_the_lock_says_what_is_being_done(self, tmp_path: Path) -> None:
        from emupipeline.core import runlock

        _file(tmp_path / "a.png")
        Trash(tmp_path, "20200101-000000-abcdef").discard(tmp_path / "a.png", step="s", reason="x")
        seen: list[str] = []
        real = runlock.hold

        def spy(base: Path, what: str):
            seen.append(what)
            return real(base, what)

        with patch.object(trash_mod.runlock, "hold", spy):
            restore(tmp_path, "20200101-000000-abcdef")
            purge(tmp_path, older_than_days=0)
        assert seen == ["restore of 20200101-000000-abcdef", "deletion of kept files"]

    def test_real_restore_and_purge_are_not_dry_runs(self, tmp_path: Path) -> None:
        src = _file(tmp_path / "a.png")
        Trash(tmp_path, "20200101-000000-abcdef").discard(src, step="s", reason="x")
        with patch.object(trash_mod, "_restore", wraps=trash_mod._restore) as inner:
            restore(tmp_path, "20200101-000000-abcdef")
        assert inner.call_args.kwargs["dry_run"] is False
        Trash(tmp_path, "20200102-000000-abcdef").discard(src, step="s", reason="x")
        with patch.object(trash_mod, "_purge", wraps=trash_mod._purge) as inner:
            purge(tmp_path, older_than_days=0)
        assert inner.call_args.kwargs["dry_run"] is False


class TestRecordedOrNotMoved:
    """Audit: an original moved without a line in the manifest is not seen by list/restore/purge."""

    def test_non_utf8_name_is_recorded_and_restored(self, tmp_path: Path) -> None:
        import os

        base = tmp_path / "base"
        src = _file(base / "lib" / os.fsdecode(b"Pok\xe9mon.png"), b"original")
        Trash(base, "r1").discard(src, step="s", reason="x")
        (info,) = list_runs(base)
        assert info.files == 1
        assert restore(base, "r1").restored == [str(src)]
        assert src.read_bytes() == b"original"

    def test_non_utf8_name_is_escaped_only_on_its_own_line(self, tmp_path: Path) -> None:
        import os

        base = tmp_path / "base"
        t = Trash(base, "r1")
        t.discard(_file(base / os.fsdecode(b"Caf\xe9.png")), step="s", reason="by hand, déjà")
        t.discard(_file(base / "b.png"), step="s", reason="by hand, déjà")
        bad, good = (
            (base / ".emupipeline-original" / "r1" / "manifest.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        )
        assert "\\udce9" in bad and "\\u00e0" in bad  # all in ASCII: it comes back the same in json
        assert "by hand, déjà" in good  # the rest is still readable

    def test_manifest_failure_puts_the_file_back(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        with (
            patch.object(Trash, "_write_manifest", side_effect=OSError(errno.ENOSPC, "full")),
            pytest.raises(TrashError, match="cannot record it"),
        ):
            Trash(base, "r1").discard(src, step="s", reason="x")
        assert src.read_bytes() == b"original contents"
        held = base / ".emupipeline-original" / "r1" / "files"
        assert not held.exists() or not any(held.iterdir())

    def test_state_failure_moves_nothing(self, tmp_path: Path) -> None:
        import sqlite3

        base = tmp_path / "base"
        src = _file(base / "a.png")
        boom = sqlite3.OperationalError("database is locked")
        with patch.object(Trash, "_register", side_effect=boom), pytest.raises(sqlite3.Error):
            Trash(base, "r1").discard(src, step="s", reason="x")
        assert src.read_bytes() == b"original contents"

    def test_in_place_write_of_a_non_utf8_name_keeps_both(self, tmp_path: Path) -> None:
        import os

        from emupipeline.core.transaction import atomic_write

        base = tmp_path / "base"
        src = _file(base / "images" / os.fsdecode(b"Caf\xe9.png"), b"ORIGINAL")
        t = Trash(base, "r1")
        with atomic_write(
            src, discard_existing=lambda old: t.discard(old, step="s", reason="r")
        ) as tmp:
            tmp.write_bytes(b"NEW")
        assert src.read_bytes() == b"NEW"
        assert restore(base, "r1", replace_existing=True).restored == [str(src)]
        assert src.read_bytes() == b"ORIGINAL"

    def test_a_torn_last_line_does_not_swallow_the_next_entry(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        t.discard(_file(base / "a.png", b"a"), step="s", reason="x")
        manifest = base / ".emupipeline-original" / "r1" / "manifest.jsonl"
        with manifest.open("a", encoding="utf-8") as fh:
            fh.write('{"source": "/x/y.png", "trash_pa')  # stop in the middle of the write
        b = t.discard(_file(base / "b.png", b"b"), step="s", reason="x")
        assert b is not None
        (info,) = list_runs(base)
        assert (info.files, info.damaged_lines) == (2, 1)


class TestDamagedManifest:
    """One damaged line does not stop list/restore/purge of all the runs."""

    def _two_runs(self, tmp_path: Path) -> tuple[Path, Path]:
        base = tmp_path / "base"
        for i, lib in enumerate(("a", "b")):
            Trash(base, f"run{i}").discard(
                _file(tmp_path / lib / "x.png", b"c" + bytes([i])), step="s", reason="r"
            )
        return base, tmp_path / "b" / ".emupipeline-original" / "run1" / "manifest.jsonl"

    def test_torn_line_is_skipped_and_counted(self, tmp_path: Path) -> None:
        base, manifest = self._two_runs(tmp_path)
        with manifest.open("a", encoding="utf-8") as fh:
            fh.write('{"source": "/x/y.png", "trash_pa')
        runs = {r.run_id: r for r in list_runs(base)}
        assert (runs["run1"].files, runs["run1"].damaged_lines) == (1, 1)
        assert (runs["run0"].files, runs["run0"].damaged_lines) == (1, 0)
        assert restore(base, "run0").restored == [str(tmp_path / "a" / "x.png")]
        res = restore(base, "run1")
        assert res.restored == [str(tmp_path / "b" / "x.png")]
        assert res.damaged_lines == 1
        assert [r.run_id for r in purge(base, older_than_days=0)] == ["run1", "run0"]

    @pytest.mark.parametrize(
        "line",
        [
            '["list"]',
            '{"trash_path": "/x"}',
            '{"source": 3, "trash_path": "/x"}',
            '{"source": "/x", "trash_path": 7}',
            '{"source": "/x", "trash_path": "/y", "size": "large"}',
            '{"source": "/x", "trash_path": "/y", "sha256": 5}',
            "\xff\xfe",
        ],
    )
    def test_entries_with_a_bad_shape_are_skipped(self, tmp_path: Path, line: str) -> None:
        base, manifest = self._two_runs(tmp_path)
        with manifest.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        runs = {r.run_id: r for r in list_runs(base)}
        assert (runs["run1"].files, runs["run1"].damaged_lines) == (1, 1)
        assert restore(base, "run1").restored == [str(tmp_path / "b" / "x.png")]

    def test_entry_without_size_and_sha_is_still_good(self, tmp_path: Path) -> None:
        base, manifest = self._two_runs(tmp_path)
        (entry,) = _manifest(manifest.parent)
        del entry["size"], entry["sha256"]
        manifest.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        runs = {r.run_id: r for r in list_runs(base)}
        assert (runs["run1"].files, runs["run1"].damaged_lines) == (1, 0)

    def test_blank_lines_are_not_damage(self, tmp_path: Path) -> None:
        base, manifest = self._two_runs(tmp_path)
        with manifest.open("a", encoding="utf-8") as fh:
            fh.write("\n   \n")
        runs = {r.run_id: r for r in list_runs(base)}
        assert (runs["run1"].files, runs["run1"].damaged_lines) == (1, 0)

    def test_damage_adds_up_over_the_folders_of_a_run(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        for lib in ("a", "b"):
            t.discard(_file(tmp_path / lib / "x.png", lib.encode()), step="s", reason="r")
            manifest = tmp_path / lib / ".emupipeline-original" / "r1" / "manifest.jsonl"
            with manifest.open("a", encoding="utf-8") as fh:
                fh.write("{broken\n")
        (info,) = list_runs(base)
        assert (info.files, info.damaged_lines) == (2, 2)

    def test_invalid_utf8_bytes_are_one_damaged_line(self, tmp_path: Path) -> None:
        base, manifest = self._two_runs(tmp_path)
        with manifest.open("ab") as fh:
            fh.write(b'{"source": "\xff"}\n')
        runs = {r.run_id: r for r in list_runs(base)}
        assert (runs["run1"].files, runs["run1"].damaged_lines) == (1, 1)

    def test_cli_list_reports_damaged_lines(
        self, config_factory, tmp_project: Path, capsys
    ) -> None:
        from emupipeline.trash.cli import main

        config_factory()
        Trash(tmp_project, "r1").discard(_file(tmp_project / "a.png"), step="s", reason="x")
        manifest = tmp_project / ".emupipeline-original" / "r1" / "manifest.jsonl"
        with manifest.open("a", encoding="utf-8") as fh:
            fh.write("{broken\n{other\n")
        assert main(["list"]) == 0
        assert "2 damaged line(s) of the record" in capsys.readouterr().out
        assert main(["restore", "r1"]) == 0
        assert "2 damaged line(s) of the record" in capsys.readouterr().out


class TestRestoreFailures:
    """A failure in the middle does not lose what already came back."""

    def test_os_error_on_one_file_is_reported_and_the_rest_comes_back(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        bad = _file(base / "a.png", b"a")
        good = _file(base / "b.png", b"b")
        t.discard(bad, step="s", reason="x")
        t.discard(good, step="s", reason="x")
        real_replace = Path.replace

        def replace(self: Path, target: Path) -> Path:
            if Path(target) == bad:
                raise PermissionError(errno.EACCES, "Permission denied", str(target))
            return real_replace(self, target)

        with patch.object(Path, "replace", replace):
            res = restore(base, "r1")
        assert res.restored == [str(good)]
        assert res.failed == [
            {"source": str(bad), "reason": f"[Errno 13] Permission denied: '{bad}'"}
        ]
        assert good.read_bytes() == b"b"
        assert restore(base, "r1").restored == [str(bad)]  # the kept one is still there

    def test_trash_error_on_one_file_is_reported(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        bad = _file(base / "a.png", b"a")
        good = _file(base / "b.png", b"b")
        t.discard(bad, step="s", reason="x")
        t.discard(good, step="s", reason="x")
        bad.mkdir()  # in the place of the file there is now a folder: it cannot be kept
        res = restore(base, "r1", replace_existing=True)
        assert res.restored == [str(good)]
        assert res.failed == [{"source": str(bad), "reason": f"Not a file: {bad}"}]
        assert res.replaced == []

    def test_cli_prints_failures_and_exits_1(
        self, config_factory, tmp_project: Path, capsys
    ) -> None:
        from emupipeline.trash.cli import main

        config_factory()
        src = _file(tmp_project / "a.png")
        Trash(tmp_project, "r1").discard(src, step="s", reason="x")
        src.mkdir()
        assert main(["restore", "r1", "--replace-existing"]) == 1
        out = capsys.readouterr().out
        assert f"✗ Cannot restore: {src} — Not a file: {src}" in out


class TestLineBeforeMove:
    """The line of the manifest comes before the move: a kill between them does not lose the
    original."""

    def test_kill_after_the_line_leaves_the_original_findable(self, tmp_path: Path) -> None:
        """Before: the line came after the move; a kill between them left the original lost."""
        base = tmp_path / "base"
        src = _file(base / "a.png")
        t = Trash(base, "r1")

        class Killed(BaseException):
            pass

        with patch.object(Trash, "_move", side_effect=Killed), pytest.raises(Killed):
            t.discard(src, step="s", reason="x")
        (entry,) = _manifest(base / ".emupipeline-original" / "r1")
        assert entry["source"] == str(src) and entry["trash_path"]
        # The file stayed in its place: restore tells that it is already there; nothing breaks.
        assert restore(base, "r1").already == [str(src)]

    def test_line_is_written_before_the_move(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        seen: list[bool] = []
        real = Trash._write_manifest

        def spy(self: Trash, run_dir: Path, entry: dict) -> None:
            seen.append(src.exists())
            real(self, run_dir, entry)

        with patch.object(Trash, "_write_manifest", spy):
            Trash(base, "r1").discard(src, step="s", reason="x")
        assert seen == [True]

    def test_move_error_cancels_the_line(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        t = Trash(base, "r1")
        with (
            patch("pathlib.Path.replace", side_effect=OSError(errno.EACCES, "denied")),
            pytest.raises(TrashError),
        ):
            t.discard(src, step="s", reason="x")
        run_dir = base / ".emupipeline-original" / "r1"
        entry, cancel = _manifest(run_dir)
        assert cancel == {"cancelled": entry["trash_path"]}
        assert trash_mod._read_manifest(run_dir) == ([], 0)
        (info,) = list_runs(base)
        assert (info.files, info.damaged_lines) == (0, 0)
        assert restore(base, "r1").already == []

    def test_a_cancelled_try_does_not_hide_the_next_discard_of_the_same_file(
        self, tmp_path: Path
    ) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png", b"original")
        t = Trash(base, "r1")
        with (
            patch.object(Trash, "_move", side_effect=TrashError("failed")),
            pytest.raises(TrashError),
        ):
            t.discard(src, step="s", reason="x")
        t.discard(src, step="s", reason="x")
        res = restore(base, "r1")
        assert (res.restored, res.superseded) == ([str(src)], [])
        assert src.read_bytes() == b"original"

    def test_cancel_only_drops_its_own_entry(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        t.discard(_file(base / "a.png", b"a"), step="s", reason="x")
        with (
            patch.object(Trash, "_move", side_effect=TrashError("failed")),
            pytest.raises(TrashError),
        ):
            t.discard(_file(base / "b.png", b"b"), step="s", reason="x")
        entries, damaged = trash_mod._read_manifest(base / ".emupipeline-original" / "r1")
        assert [Path(e["source"]).name for e in entries] == ["a.png"] and damaged == 0

    def test_failed_cancel_keeps_the_move_error(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        t = Trash(base, "r1")
        calls: list[dict] = []
        real = Trash._write_manifest

        def first_only(self: Trash, run_dir: Path, entry: dict) -> None:
            calls.append(entry)
            if len(calls) > 1:
                raise OSError(errno.ENOSPC, "full")
            real(self, run_dir, entry)

        with (
            patch.object(Trash, "_write_manifest", first_only),
            patch.object(Trash, "_move", side_effect=TrashError("move failed")),
            pytest.raises(TrashError, match="move failed"),
        ):
            t.discard(src, step="s", reason="x")
        assert len(calls) == 2 and src.exists()
        assert t.summary.files == 0

    @pytest.mark.parametrize(
        "line", ['{"cancelled": 5}', '{"cancelled": "/x", "source": "/y"}', '{"cancelled": null}']
    )
    def test_odd_cancel_lines_are_damage(self, tmp_path: Path, line: str) -> None:
        run_dir = tmp_path / "r1"
        run_dir.mkdir()
        (run_dir / "manifest.jsonl").write_text(line + "\n", encoding="utf-8")
        assert trash_mod._read_manifest(run_dir) == ([], 1)


class TestManifestBytes:
    """What _write_manifest writes and _read_manifest reads, byte by byte (mutants survived)."""

    def _raw(self, base: Path) -> bytes:
        return (base / ".emupipeline-original" / "r1" / "manifest.jsonl").read_bytes()

    def test_non_utf8_line_is_exactly_the_ascii_json(self, tmp_path: Path) -> None:
        import os

        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / os.fsdecode(b"Caf\xe9.png")), step="s", reason="à")
        raw = self._raw(base)
        (entry,) = _manifest(base / ".emupipeline-original" / "r1")
        assert raw == (json.dumps(entry) + "\n").encode("ascii")

    def test_utf8_line_is_exactly_the_readable_json(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        Trash(base, "r1").discard(_file(base / "Café.png"), step="s", reason="à")
        (entry,) = _manifest(base / ".emupipeline-original" / "r1")
        assert self._raw(base) == (json.dumps(entry, ensure_ascii=False) + "\n").encode()

    def test_a_line_without_newline_gets_exactly_one(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        t.discard(_file(base / "a.png", b"a"), step="s", reason="x")
        manifest = base / ".emupipeline-original" / "r1" / "manifest.jsonl"
        first = manifest.read_bytes()
        manifest.write_bytes(first + b"{cut")
        t.discard(_file(base / "b.png", b"b"), step="s", reason="x")
        raw = manifest.read_bytes()
        assert raw.startswith(first + b"{cut\n{")
        assert raw.count(b"\n") == 3 and raw.endswith(b"}\n")

    def test_whole_lines_get_no_blank_line_between(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        t = Trash(base, "r1")
        t.discard(_file(base / "a.png", b"a"), step="s", reason="x")
        t.discard(_file(base / "b.png", b"b"), step="s", reason="x")
        raw = self._raw(base)
        assert b"\n\n" not in raw and not raw.startswith(b"\n") and raw.count(b"\n") == 2

    def _read(self, tmp_path: Path, data: bytes) -> tuple[list[dict], int]:
        run_dir = tmp_path / "r1"
        run_dir.mkdir(exist_ok=True)
        (run_dir / "manifest.jsonl").write_bytes(data)
        return trash_mod._read_manifest(run_dir)

    def test_clean_manifest_has_no_damage(self, tmp_path: Path) -> None:
        good = b'{"source": "/a", "trash_path": "/b"}\n'
        assert self._read(tmp_path, good) == ([{"source": "/a", "trash_path": "/b"}], 0)

    def test_reading_goes_on_after_a_blank_line(self, tmp_path: Path) -> None:
        data = b'\n{"source": "/a", "trash_path": "/b"}\n'
        assert self._read(tmp_path, data) == ([{"source": "/a", "trash_path": "/b"}], 0)

    @pytest.mark.parametrize("bad", [b"{broken", b"\xff\xfe", b'["list"]', b'""'])
    def test_reading_goes_on_after_a_damaged_line(self, tmp_path: Path, bad: bytes) -> None:
        data = bad + b'\n{"source": "/a", "trash_path": "/b"}\n' + bad + b"\n"
        assert self._read(tmp_path, data) == ([{"source": "/a", "trash_path": "/b"}], 2)


class TestReplacedByOtherName:
    """kof97.avi became kof97.mp4: restore removes the .mp4 that the run wrote (WO-001 T2)."""

    def _run(self, tmp_path: Path) -> tuple[Path, Path, Path]:
        base = tmp_path / "base"
        avi = _file(base / "videos" / "kof97.avi", b"avi original")
        mp4 = _file(base / "videos" / "kof97.mp4", b"mp4 new!")
        Trash(base, "r1").discard(avi, step="optimize", reason="x", replaced_by=mp4)
        return base, avi, mp4

    def test_manifest_records_the_output(self, tmp_path: Path) -> None:
        base, _avi, mp4 = self._run(tmp_path)
        (entry,) = _manifest(base / "videos" / ".emupipeline-original" / "r1")
        st = mp4.stat()
        assert entry["replaced_by"] == {
            "path": str(mp4),
            "size": st.st_size,
            "mtime_ns": st.st_mtime_ns,
        }

    def test_without_output_the_field_is_absent(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        src = _file(base / "a.png")
        Trash(base, "r1").discard(src, step="s", reason="x")
        (entry,) = _manifest(base / ".emupipeline-original" / "r1")
        assert "replaced_by" not in entry

    def test_output_is_put_aside_and_the_original_comes_back(self, tmp_path: Path) -> None:
        """Before: kof97.avi came back and kof97.mp4 stayed next to it (optimize skipped the two)."""
        base, avi, mp4 = self._run(tmp_path)
        res = restore(base, "r1")
        assert avi.read_bytes() == b"avi original"
        assert not mp4.exists()
        assert res.restored == [str(avi)]
        assert res.removed_outputs == [str(mp4)]
        assert res.changed_outputs == []
        # The output went to the kept files of a run restore-…: it can also be restored.
        (swap,) = [r for r in list_runs(base) if r.run_id.startswith("restore-r1-")]
        assert swap.files == 1
        assert restore(base, swap.run_id).restored == [str(mp4)]
        assert mp4.read_bytes() == b"mp4 new!"

    def test_dry_run_shows_it_and_touches_nothing(self, tmp_path: Path) -> None:
        base, avi, mp4 = self._run(tmp_path)
        res = restore(base, "r1", dry_run=True)
        assert res.restored == [str(avi)]
        assert res.removed_outputs == [str(mp4)]
        assert not avi.exists() and mp4.read_bytes() == b"mp4 new!"
        assert [r.run_id for r in list_runs(base)] == ["r1"]

    @pytest.mark.parametrize("change", ["content", "size_same_mtime", "same_size_mtime"])
    def test_output_changed_afterwards_is_a_conflict(self, tmp_path: Path, change: str) -> None:
        import os

        base, avi, mp4 = self._run(tmp_path)
        if change == "content":
            mp4.write_bytes(b"edited by the user")
        elif change == "size_same_mtime":  # different size, same date
            st = mp4.stat()
            mp4.write_bytes(b"edited by the user")
            os.utime(mp4, ns=(st.st_atime_ns, st.st_mtime_ns))
        else:  # same size, different date: a different file
            st = mp4.stat()
            os.utime(mp4, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        before = mp4.read_bytes()
        res = restore(base, "r1")
        assert res.changed_outputs == [{"source": str(avi), "output": str(mp4)}]
        assert res.restored == [] and res.removed_outputs == []
        assert not avi.exists() and mp4.read_bytes() == before  # nothing deleted
        assert [r.run_id for r in list_runs(base)] == ["r1"]

    def test_changed_output_with_replace_existing_is_put_aside(self, tmp_path: Path) -> None:
        base, avi, mp4 = self._run(tmp_path)
        mp4.write_bytes(b"edited by the user")
        res = restore(base, "r1", replace_existing=True)
        assert res.removed_outputs == [str(mp4)] and res.restored == [str(avi)]
        assert not mp4.exists()
        (swap,) = [r for r in list_runs(base) if r.run_id.startswith("restore-r1-")]
        assert swap.files == 1

    def test_output_already_gone(self, tmp_path: Path) -> None:
        base, avi, mp4 = self._run(tmp_path)
        mp4.unlink()
        res = restore(base, "r1")
        assert res.restored == [str(avi)] and res.removed_outputs == []
        assert res.changed_outputs == []

    def test_output_is_kept_when_the_original_cannot_come_back(self, tmp_path: Path) -> None:
        base, avi, mp4 = self._run(tmp_path)
        _file(avi, b"the user put a different avi")
        res = restore(base, "r1")
        assert res.conflicts == [str(avi)] and res.removed_outputs == []
        assert mp4.read_bytes() == b"mp4 new!"

    def test_occupied_original_with_replace_existing_puts_both_aside(self, tmp_path: Path) -> None:
        base, avi, mp4 = self._run(tmp_path)
        _file(avi, b"the user put a different avi")
        res = restore(base, "r1", replace_existing=True)
        assert res.removed_outputs == [str(mp4)] and res.replaced == [str(avi)]
        assert avi.read_bytes() == b"avi original" and not mp4.exists()
        (swap,) = [r for r in list_runs(base) if r.run_id.startswith("restore-r1-")]
        assert swap.files == 2

    def test_output_with_the_same_path_is_the_runs_own_output(self, tmp_path: Path) -> None:
        """replaced_by equal to the file itself, still the written one: it goes out, the original
        comes back."""
        base = tmp_path / "base"
        src = _file(base / "a.png", b"old")
        Trash(base, "r1").discard(src, step="s", reason="x", replaced_by=src)
        _file(src, b"new")
        manifest = base / ".emupipeline-original" / "r1" / "manifest.jsonl"
        (entry,) = _manifest(manifest.parent)
        st = src.lstat()
        entry["replaced_by"].update(size=st.st_size, mtime_ns=st.st_mtime_ns)
        manifest.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        res = restore(base, "r1")
        assert res.conflicts == [] and res.removed_outputs == [str(src)]
        assert res.restored == [str(src)] and src.read_bytes() == b"old"

    def test_output_is_kept_when_the_original_is_corrupt(self, tmp_path: Path) -> None:
        base, avi, mp4 = self._run(tmp_path)
        held = base / "videos" / ".emupipeline-original" / "r1" / "files" / "kof97.avi"
        held.write_bytes(b"tampered")
        res = restore(base, "r1")
        assert res.corrupt == [str(avi)] and res.removed_outputs == []
        assert mp4.read_bytes() == b"mp4 new!"

    def test_output_is_kept_when_the_original_was_deleted_for_good(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        avi = _file(base / "kof97.avi", b"avi")
        mp4 = _file(base / "kof97.mp4", b"mp4")
        _gone(base, "r1", avi, replaced_by=mp4)
        res = restore(base, "r1")
        assert res.permanent == [str(avi)] and res.removed_outputs == []
        assert mp4.exists()

    def test_previous_output_with_the_same_name_comes_back_too(self, tmp_path: Path) -> None:
        """There was a kof97.mp4: it was kept before; the two originals come back, without a
        conflict."""
        base = tmp_path / "base"
        avi = _file(base / "kof97.avi", b"avi")
        mp4 = _file(base / "kof97.mp4", b"old mp4")
        t = Trash(base, "r1")
        t.discard(mp4, step="optimize", reason="x")
        _file(mp4, b"mp4 new!")
        t.discard(avi, step="optimize", reason="x", replaced_by=mp4)
        planned = restore(base, "r1", dry_run=True)
        assert sorted(planned.restored) == sorted([str(avi), str(mp4)])
        assert planned.conflicts == []
        res = restore(base, "r1")
        assert res.conflicts == [] and res.removed_outputs == [str(mp4)]
        assert avi.read_bytes() == b"avi" and mp4.read_bytes() == b"old mp4"

    def test_output_of_an_intermediate_version_is_removed(self, tmp_path: Path) -> None:
        """Preset in place (sf2.png) and then WebP in the same run: only the original PNG comes
        back."""
        base = tmp_path / "base"
        png = _file(base / "sf2.png", b"original")
        t = Trash(base, "r1")
        t.discard(png, step="presets", reason="x")
        _file(png, b"after the preset")
        webp = _file(base / "sf2.webp", b"webp")
        t.discard(png, step="convert", reason="x", replaced_by=webp)
        res = restore(base, "r1")
        assert png.read_bytes() == b"original" and not webp.exists()
        assert res.superseded == [str(png)] and res.removed_outputs == [str(webp)]

    def test_same_name_replacement_is_unchanged(self, tmp_path: Path) -> None:
        """png → png in place: without replaced_by; a conflict until --replace-existing, as before."""
        base = tmp_path / "base"
        src = _file(base / "a.png", b"old")
        Trash(base, "r1").discard(src, step="s", reason="x")
        src.write_bytes(b"new")
        res = restore(base, "r1")
        assert res.conflicts == [str(src)] and res.removed_outputs == []
        res = restore(base, "r1", replace_existing=True)
        assert src.read_bytes() == b"old" and res.removed_outputs == []

    @pytest.mark.parametrize(
        "bad",
        [
            "kof97.mp4",
            {"path": 1, "size": 1, "mtime_ns": 1},
            {"path": "x", "size": "1", "mtime_ns": 1},
            {"path": "x", "size": 1, "mtime_ns": None},
            {"path": "x", "size": 1},
        ],
    )
    def test_malformed_record_behaves_like_an_old_manifest(self, tmp_path: Path, bad) -> None:
        base = tmp_path / "base"
        avi = _file(base / "kof97.avi", b"avi")
        mp4 = _file(base / "kof97.mp4", b"mp4")
        held = Trash(base, "r1").discard(avi, step="s", reason="x")
        manifest = base / ".emupipeline-original" / "r1" / "manifest.jsonl"
        (entry,) = _manifest(manifest.parent)
        if isinstance(bad, dict) and bad.get("path") == "x":
            bad = {**bad, "path": str(mp4)}
        entry["replaced_by"] = bad
        manifest.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        assert held is not None
        res = restore(base, "r1")
        assert res.restored == [str(avi)] and res.removed_outputs == []
        assert mp4.exists() and res.damaged_lines == 0

    def test_failure_to_put_the_output_aside_keeps_the_original_held(self, tmp_path: Path) -> None:
        base, avi, mp4 = self._run(tmp_path)
        with patch.object(Trash, "discard", side_effect=TrashError("the disk is full")):
            res = restore(base, "r1")
        assert res.failed == [{"source": str(mp4), "reason": "the disk is full"}]
        assert res.restored == [] and not avi.exists() and mp4.exists()

    def test_cli_says_the_output_was_removed(self, config_factory, tmp_project, capsys) -> None:
        from emupipeline.trash.cli import main

        config_factory()
        avi = _file(tmp_project / "kof97.avi", b"avi")
        mp4 = _file(tmp_project / "kof97.mp4", b"mp4")
        Trash(tmp_project, "r1").discard(avi, step="s", reason="x", replaced_by=mp4)
        assert main(["restore", "r1", "--dry-run"]) == 0
        assert f"Would remove the output of the run: {mp4}" in capsys.readouterr().out
        mp4.write_bytes(b"changed")
        assert main(["restore", "r1"]) == 1
        out = capsys.readouterr().out
        assert f"{mp4} changed after the run" in out and "--replace-existing" in out
        assert main(["restore", "r1", "--replace-existing"]) == 0
        assert f"Output of the run moved to the kept files: {mp4}" in capsys.readouterr().out

    def test_unreadable_original_is_reported_once_and_not_retried(self, tmp_path: Path) -> None:
        """Error at the check of the original: it goes to `failed`; the intermediate one does not
        replace it."""
        base = tmp_path / "base"
        src = _file(base / "a.png", b"original")
        t = Trash(base, "r1")
        t.discard(src, step="s", reason="x")
        _file(src, b"half")
        t.discard(src, step="s", reason="x")
        with patch.object(trash_mod, "file_sha256", side_effect=OSError("unreadable")):
            res = restore(base, "r1")
        assert res.failed == [{"source": str(src), "reason": "unreadable"}]
        assert res.restored == [] and res.superseded == [str(src)] and not src.exists()


def _rewrite(trash: Trash, path: Path, data: bytes, *, record: bool = True) -> None:
    """Writes `path` again in place as `replace_in_place`: the previous one goes to the kept files
    (with the identity of the new output, if `record`) and the new one takes its place."""
    tmp = _file(path.with_name(f".tmp-{path.name}"), data)
    extra = {"written": tmp} if record else {}
    trash.discard(path, step="s", reason="x", **extra)
    tmp.replace(path)


class TestSameNameRewrite:
    """mslug.mp4 written again in place: restore removes the output of the run and returns the
    original."""

    def _run(self, tmp_path: Path) -> tuple[Path, Path]:
        base = tmp_path / "base"
        mp4 = _file(base / "videos" / "mslug.mp4", b"mp4 original")
        _rewrite(Trash(base, "r1"), mp4, b"mp4 encoded again")
        return base, mp4

    def test_manifest_records_the_new_output_under_the_same_path(self, tmp_path: Path) -> None:
        base, mp4 = self._run(tmp_path)
        (entry,) = _manifest(base / "videos" / ".emupipeline-original" / "r1")
        st = mp4.stat()
        assert entry["replaced_by"] == {
            "path": str(mp4),
            "size": st.st_size,
            "mtime_ns": st.st_mtime_ns,
        }

    def test_written_and_replaced_by_together_are_refused(self, tmp_path: Path) -> None:
        src = _file(tmp_path / "a.png")
        other = _file(tmp_path / "a.webp")
        with pytest.raises(ValueError, match=r"^discard: use replaced_by or written, not the two$"):
            Trash(tmp_path, "r1").discard(
                src, step="s", reason="x", replaced_by=other, written=other
            )
        assert src.exists()

    def test_untouched_output_is_put_aside_and_the_original_comes_back(
        self, tmp_path: Path
    ) -> None:
        """Before: "It exists already, not overwritten", also for the output of the run itself."""
        base, mp4 = self._run(tmp_path)
        res = restore(base, "r1")
        assert res.conflicts == [] and res.restored == [str(mp4)]
        assert res.removed_outputs == [str(mp4)]
        assert mp4.read_bytes() == b"mp4 original"
        (swap,) = [r for r in list_runs(base) if r.run_id.startswith("restore-r1-")]
        assert swap.files == 1

    def test_dry_run_shows_the_same_and_touches_nothing(self, tmp_path: Path) -> None:
        base, mp4 = self._run(tmp_path)
        res = restore(base, "r1", dry_run=True)
        assert res.conflicts == [] and res.restored == [str(mp4)]
        assert res.removed_outputs == [str(mp4)]
        assert mp4.read_bytes() == b"mp4 encoded again"
        assert [r.run_id for r in list_runs(base)] == ["r1"]

    def test_output_edited_by_the_user_is_a_conflict(self, tmp_path: Path) -> None:
        base, mp4 = self._run(tmp_path)
        mp4.write_bytes(b"edited by the user")
        res = restore(base, "r1")
        assert res.changed_outputs == [{"source": str(mp4), "output": str(mp4)}]
        assert res.restored == [] and res.removed_outputs == []
        assert mp4.read_bytes() == b"edited by the user"
        res = restore(base, "r1", replace_existing=True)
        assert mp4.read_bytes() == b"mp4 original" and res.restored == [str(mp4)]

    def test_output_is_kept_when_the_original_is_corrupt(self, tmp_path: Path) -> None:
        base, mp4 = self._run(tmp_path)
        held = base / "videos" / ".emupipeline-original" / "r1" / "files" / "mslug.mp4"
        held.write_bytes(b"tampered")
        res = restore(base, "r1")
        assert res.corrupt == [str(mp4)] and res.removed_outputs == []
        assert mp4.read_bytes() == b"mp4 encoded again"

    def test_two_rewrites_compare_with_the_last(self, tmp_path: Path) -> None:
        """Preset and then upscale on the same PNG: it compares with the last write."""
        base = tmp_path / "base"
        png = _file(base / "a.png", b"original")
        t = Trash(base, "r1")
        _rewrite(t, png, b"preset")
        _rewrite(t, png, b"preset e upscale")
        res = restore(base, "r1")
        assert png.read_bytes() == b"original" and res.conflicts == []
        assert res.superseded == [str(png)] and res.removed_outputs == [str(png)]


class TestChainInOneRun:
    """a.png → a.webp (convert) and a.webp written again in place (upscale) in the same run."""

    def _run(self, tmp_path: Path, *, record: bool) -> tuple[Path, Path, Path]:
        base = tmp_path / "base"
        png = _file(base / "img" / "a.png", b"png original")
        webp = _file(base / "img" / "a.webp", b"webp v1")
        t = Trash(base, "r1")
        t.discard(png, step="convert", reason="x", replaced_by=webp)
        _rewrite(t, webp, b"webp v2 enlarged", record=record)
        return base, png, webp

    def _only_the_png(self, base: Path, png: Path) -> None:
        names = sorted(p.name for p in png.parent.iterdir())
        assert names == [".emupipeline-original", "a.png"]
        assert png.read_bytes() == b"png original"

    @pytest.mark.parametrize("record", [True, False])
    @pytest.mark.parametrize("replace", [True, False])
    def test_restore_leaves_only_the_original(
        self, tmp_path: Path, record: bool, replace: bool
    ) -> None:
        """Before: without --replace-existing nothing came back; with it, a.png and a.webp v1 came
        back."""
        base, png, webp = self._run(tmp_path, record=record)
        res = restore(base, "r1", replace_existing=replace)
        self._only_the_png(base, png)
        assert res.restored == [str(png)] and res.removed_outputs == [str(webp)]
        assert res.superseded == [str(webp)] and res.conflicts == []
        assert res.changed_outputs == []
        (swap,) = [r for r in list_runs(base) if r.run_id.startswith("restore-r1-")]
        assert swap.files == 1  # the a.webp v2 is kept, not deleted

    @pytest.mark.parametrize("record", [True, False])
    def test_dry_run_matches(self, tmp_path: Path, record: bool) -> None:
        base, png, webp = self._run(tmp_path, record=record)
        planned = restore(base, "r1", dry_run=True)
        assert not png.exists() and webp.read_bytes() == b"webp v2 enlarged"
        res = restore(base, "r1")
        assert planned == res

    def test_user_edit_after_the_run_blocks(self, tmp_path: Path) -> None:
        base, png, webp = self._run(tmp_path, record=True)
        webp.write_bytes(b"edited by the user")
        res = restore(base, "r1")
        assert res.changed_outputs == [{"source": str(png), "output": str(webp)}]
        assert res.restored == [] and res.removed_outputs == []
        assert not png.exists() and webp.read_bytes() == b"edited by the user"

    def test_intermediate_renamed_again_follows_the_chain(self, tmp_path: Path) -> None:
        """a.png → a.webp → a.avif: the a.avif goes out; the intermediate a.webp also does not come
        back."""
        base, png, webp = self._run(tmp_path, record=True)
        avif = _file(png.with_suffix(".avif"), b"avif")
        Trash(base, "r1").discard(webp, step="s", reason="x", replaced_by=avif)
        res = restore(base, "r1")
        self._only_the_png(base, png)
        assert res.removed_outputs == [str(avif)]

    def test_user_file_replaced_by_the_output_still_comes_back(self, tmp_path: Path) -> None:
        """There was an a.webp of the user, kept before the convert: it comes back too."""
        base = tmp_path / "base"
        png = _file(base / "a.png", b"png")
        webp = _file(base / "a.webp", b"webp of the user")
        t = Trash(base, "r1")
        _rewrite(t, webp, b"webp converted")
        t.discard(png, step="convert", reason="x", replaced_by=webp)
        res = restore(base, "r1")
        assert res.conflicts == [] and sorted(res.restored) == sorted([str(png), str(webp)])
        assert png.read_bytes() == b"png" and webp.read_bytes() == b"webp of the user"


class TestIntermediateRenamedAway:
    """r1: a.png → a.webp (convert) and a.webp → a.png (upscale with PNG output).

    The a.webp was not an output of r1 after the upscale replaced it with a.png: what has the name
    a.webp later is of something else (r2 or the user) and does not go out of its place.
    """

    def _r1(self, tmp_path: Path) -> tuple[Path, Path, Path]:
        base = tmp_path / "base"
        png = _file(base / "img" / "a.png", b"png original")
        webp = _file(base / "img" / "a.webp", b"webp do convert")
        t = Trash(base, "r1")
        t.discard(png, step="convert", reason="x", replaced_by=webp)
        _file(png, b"png enlarged")
        t.discard(webp, step="upscale", reason="x", replaced_by=png)
        return base, png, webp

    def test_later_run_output_with_the_intermediate_name_stays(self, tmp_path: Path) -> None:
        """Before: the a.webp of r2 went to the kept files `restore-…` without --replace-existing."""
        base, png, webp = self._r1(tmp_path)
        _file(webp, b"webp of r2")
        Trash(base, "r2").discard(png, step="convert", reason="x", replaced_by=webp)
        res = restore(base, "r1")
        assert webp.read_bytes() == b"webp of r2"
        assert res.removed_outputs == [] and res.changed_outputs == []
        assert res.restored == [str(png)] and png.read_bytes() == b"png original"
        assert res.superseded == [str(webp)]
        assert [r.run_id for r in list_runs(base) if r.run_id.startswith("restore-")] == []

    def test_user_file_with_the_intermediate_name_stays(self, tmp_path: Path) -> None:
        """The user deleted the enlarged a.png and put an a.webp of their own."""
        base, png, webp = self._r1(tmp_path)
        png.unlink()
        _file(webp, b"of the user")
        res = restore(base, "r1")
        assert webp.read_bytes() == b"of the user"
        assert res.removed_outputs == [] and res.changed_outputs == []
        assert res.restored == [str(png)] and png.read_bytes() == b"png original"


class TestOutputsAsideKeepsGoing:
    """An output that stays does not prevent the removal of the next ones of the same run."""

    def _run(self, tmp_path: Path) -> tuple[Path, list[tuple[Path, Path]]]:
        base = tmp_path / "base"
        trash = Trash(base, "r1")
        pairs = []
        for name in ("a", "b"):
            avi = _file(base / "videos" / f"{name}.avi", f"avi {name}".encode())
            mp4 = _file(base / "videos" / f"{name}.mp4", f"mp4 {name}".encode())
            trash.discard(avi, step="optimize", reason="x", replaced_by=mp4)
            pairs.append((avi, mp4))
        return base, pairs

    def _second_comes_back(self, base: Path, pairs: list[tuple[Path, Path]], **kw: Any) -> None:
        (avi_b, mp4_b) = pairs[1]
        res = restore(base, "r1", **kw)
        assert str(mp4_b) in res.removed_outputs and not mp4_b.exists()
        assert avi_b.read_bytes() == b"avi b"

    def test_first_original_blocked_by_an_existing_file(self, tmp_path: Path) -> None:
        base, pairs = self._run(tmp_path)
        _file(pairs[0][0], b"different avi in its place")
        self._second_comes_back(base, pairs)
        assert pairs[0][1].exists()  # the output of the first one stays

    def test_first_output_already_gone(self, tmp_path: Path) -> None:
        base, pairs = self._run(tmp_path)
        pairs[0][1].unlink()
        self._second_comes_back(base, pairs)

    def test_first_output_changed(self, tmp_path: Path) -> None:
        base, pairs = self._run(tmp_path)
        pairs[0][1].write_bytes(b"edited by the user")
        self._second_comes_back(base, pairs)

    def test_first_output_fails_to_move(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import emupipeline.core.trash as t

        base, pairs = self._run(tmp_path)
        real = t.Trash.discard
        first = pairs[0][1]

        def flaky(self: Any, path: Path, *a: Any, **k: Any) -> Any:
            if Path(path) == first:
                raise OSError("the disk is full")
            return real(self, path, *a, **k)

        monkeypatch.setattr(t.Trash, "discard", flaky)
        self._second_comes_back(base, pairs)

    def test_a_run_without_manifest_has_no_damage(self, tmp_path: Path) -> None:
        from emupipeline.core.trash import _read_manifest

        assert _read_manifest(tmp_path) == ([], 0)


class TestOutputsAsideAfterABadOriginal:
    def test_a_damaged_first_original_does_not_stop_the_second(self, tmp_path: Path) -> None:
        """The original of the first one was changed in the folder of kept files: it stays; the
        second comes back."""
        base = tmp_path / "base"
        trash = Trash(base, "r1")
        pairs = []
        for name in ("a", "b"):
            avi = _file(base / "videos" / f"{name}.avi", f"avi {name}".encode())
            mp4 = _file(base / "videos" / f"{name}.mp4", f"mp4 {name}".encode())
            trash.discard(avi, step="optimize", reason="x", replaced_by=mp4)
            pairs.append((avi, mp4))
        held = next((base / "videos" / ".emupipeline-original" / "r1").rglob("a.avi"))
        held.write_bytes(b"damaged")
        res = restore(base, "r1")
        assert str(pairs[1][1]) in res.removed_outputs and not pairs[1][1].exists()
        assert pairs[1][0].read_bytes() == b"avi b"
        assert pairs[0][1].exists()
