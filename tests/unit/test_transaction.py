"""
Tests for StagingTransaction and atomic_write.

They make sure that destructive operations are atomic, and that failures do not damage the
destination.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from emupipeline.core.transaction import StagingTransaction, atomic_write

if TYPE_CHECKING:
    from pathlib import Path


class TestStagingTransaction:
    def test_commit_moves_files_to_dest(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with StagingTransaction(dest) as txn:
            p = txn.stage_path("output.txt")
            p.write_text("hello")
            txn.commit()

        assert (dest / "output.txt").exists()
        assert (dest / "output.txt").read_text() == "hello"

    def test_rollback_on_exception_leaves_dest_clean(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with pytest.raises(ValueError), StagingTransaction(dest) as txn:
            p = txn.stage_path("output.txt")
            p.write_text("partial")
            raise ValueError("Simulated error")

        # The destination must not contain the partial file
        assert not (dest / "output.txt").exists()

    def test_staging_dir_cleaned_after_commit(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with StagingTransaction(dest) as txn:
            staging_dir = txn._staging
            txn.stage_path("f.txt").write_text("x")
            txn.commit()

        # The staging folder must be removed
        assert staging_dir is None or not staging_dir.exists()

    def test_staging_dir_cleaned_after_rollback(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with pytest.raises(RuntimeError), StagingTransaction(dest) as txn:
            staging_dir = txn._staging
            txn.stage_path("f.txt").write_text("x")
            raise RuntimeError("forced")

        assert staging_dir is None or not staging_dir.exists()

    def test_multiple_files_committed_atomically(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with StagingTransaction(dest) as txn:
            for i in range(5):
                txn.stage_path(f"file_{i}.txt").write_text(f"content_{i}")
            txn.commit()

        assert len(list(dest.glob("file_*.txt"))) == 5

    def test_empty_staged_file_raises_on_commit(self, tmp_path):
        dest = tmp_path / "dest"
        dest.mkdir()

        with pytest.raises(ValueError, match="empty"), StagingTransaction(dest) as txn:
            p = txn.stage_path("empty.txt")
            p.write_bytes(b"")  # empty file
            txn.commit()

    def test_missing_staged_file_skipped_silently(self, tmp_path):
        """If the staged file does not exist, commit skips it without an error."""
        dest = tmp_path / "dest"
        dest.mkdir()

        with StagingTransaction(dest) as txn:
            txn.stage_path("ghost.txt")  # it records, but does not make it
            txn.commit()

        assert not (dest / "ghost.txt").exists()

    def test_dest_dir_created_if_not_exists(self, tmp_path):
        dest = tmp_path / "new" / "nested" / "dest"

        with StagingTransaction(dest) as txn:
            txn.stage_path("f.txt").write_text("x")
            txn.commit()

        assert dest.exists()
        assert (dest / "f.txt").exists()


class TestAtomicWrite:
    def test_file_created_on_success(self, tmp_path):
        dest = tmp_path / "result.txt"

        with atomic_write(dest) as tmp:
            tmp.write_text("content")

        assert dest.exists()
        assert dest.read_text() == "content"

    def test_dest_not_created_on_exception(self, tmp_path):
        dest = tmp_path / "result.txt"

        with pytest.raises(RuntimeError), atomic_write(dest) as tmp:
            tmp.write_text("partial")
            raise RuntimeError("Error in the middle")

        assert not dest.exists()

    def test_tmp_file_cleaned_on_exception(self, tmp_path):
        dest = tmp_path / "result.txt"
        captured_tmp = []

        with pytest.raises(RuntimeError), atomic_write(dest) as tmp:
            captured_tmp.append(tmp)
            raise RuntimeError("failure")

        assert not captured_tmp[0].exists()

    def test_overwrites_existing_destination(self, tmp_path):
        dest = tmp_path / "result.txt"
        dest.write_text("old content")

        with atomic_write(dest) as tmp:
            tmp.write_text("new content")

        assert dest.read_text() == "new content"


class TestDurability:
    def test_the_new_content_is_on_disk_before_the_rename(self, tmp_path, monkeypatch):
        """Loss of power immediately after: no file of 0 bytes in the place of the game."""
        import os

        events: list[str] = []
        real_fsync = os.fsync
        real_replace = type(tmp_path).replace

        def fsync(fd: int) -> None:
            events.append("fsync")
            real_fsync(fd)

        def replace(self, target):
            events.append("replace")
            return real_replace(self, target)

        monkeypatch.setattr(os, "fsync", fsync)
        monkeypatch.setattr(type(tmp_path), "replace", replace)
        with atomic_write(tmp_path / "a.bin") as tmp:
            tmp.write_bytes(b"contents")
        assert events == ["fsync", "replace"]


class TestStalePartials:
    def _old(self, path, age: float = 7200):
        import os
        import time

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        then = time.time() - age
        os.utime(path, (then, then))
        return path

    def test_removes_only_old_leftovers_of_this_program(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, remove_stale_partials

        games = tmp_path / "games"
        stale = self._old(games / f"{PARTIAL_PREFIX}sf2-1a2b3c4d.chd")
        stale2 = self._old(games / f"{PARTIAL_PREFIX}kof.chd")
        fresh = self._old(games / f"{PARTIAL_PREFIX}mk.chd", age=10)
        game = self._old(games / "sf2.chd")
        assert remove_stale_partials(games) == 2
        assert not stale.exists() and not stale2.exists()
        assert fresh.exists() and game.exists()

    @pytest.mark.parametrize(
        "name",
        [
            "Game (Disc 1).partial.iso",
            "sf2.partial.chd",
            ".tmp_notes.txt",
            ".tmp_sf2_abc123.chd",
            "emupipeline-partial-no-period.chd",
            "x.emupipeline-partial-y.chd",
        ],
    )
    def test_user_files_with_similar_names_are_kept(self, tmp_path, name):
        """Before, `*.partial.*` and `.tmp_*` older than 1 h were deleted forever."""
        from emupipeline.core.transaction import remove_stale_partials

        kept = self._old(tmp_path / name)
        assert remove_stale_partials(tmp_path) == 0
        assert kept.exists()

    def test_subfolders_are_not_entered(self, tmp_path):
        """Only the folder that the step writes to: no scan of the full tree."""
        from emupipeline.core.transaction import PARTIAL_PREFIX, remove_stale_partials

        deep = self._old(tmp_path / "sub" / f"{PARTIAL_PREFIX}a.chd")
        kept = self._old(tmp_path / ".emupipeline-original" / "r1" / f"{PARTIAL_PREFIX}v.mkv")
        assert remove_stale_partials(tmp_path) == 0
        assert deep.exists() and kept.exists()

    def test_links_and_folders_with_the_prefix_are_kept(self, tmp_path):
        import os
        import time

        from emupipeline.core.transaction import PARTIAL_PREFIX, remove_stale_partials

        target = self._old(tmp_path / "game.iso")
        link = tmp_path / f"{PARTIAL_PREFIX}link.iso"
        link.symlink_to(target)
        then = time.time() - 7200
        os.utime(link, (then, then), follow_symlinks=False)
        folder = tmp_path / f"{PARTIAL_PREFIX}folder"
        folder.mkdir()
        os.utime(folder, (then, then))
        assert remove_stale_partials(tmp_path) == 0
        assert link.is_symlink() and target.exists() and folder.is_dir()

    def test_missing_folder_is_zero(self, tmp_path):
        from emupipeline.core.transaction import remove_stale_partials

        assert remove_stale_partials(tmp_path / "does-not-exist") == 0

    @pytest.mark.parametrize("name", ["game.partial.chd", ".tmp_game_a1_b2c3d.chd"])
    def test_previous_version_leftovers_of_a_known_dest_are_removed(self, tmp_path, name):
        """Before: only the new prefix was removed; the ones of the previous version stayed forever."""
        from emupipeline.core.transaction import remove_stale_partials

        stale = self._old(tmp_path / name)
        fresh = self._old(tmp_path / name.replace("game", "kof"), age=10)
        dests = [tmp_path / "game.chd", tmp_path / "kof.chd"]
        assert remove_stale_partials(tmp_path, legacy_dests=dests) == 1
        assert not stale.exists() and fresh.exists()

    @pytest.mark.parametrize(
        "name",
        [
            "other.partial.chd",
            "game.partial.rvz",
            "game.partial.chd.bak",
            ".tmp_game_abc123.chd",
            ".tmp_game_abc12345x.chd",
            ".tmp_game_ABCDEFGH.chd",
            ".tmp_game_abc-efgh.chd",
            ".tmp_game_abcdefgh.png",
            ".tmp_other_abcdefgh.chd",
            "x.tmp_game_abcdefgh.chd",
        ],
    )
    def test_previous_version_lookalikes_are_kept(self, tmp_path, name):
        from emupipeline.core.transaction import remove_stale_partials

        kept = self._old(tmp_path / name)
        assert remove_stale_partials(tmp_path, legacy_dests=[tmp_path / "game.chd"]) == 0
        assert kept.exists()

    def test_previous_version_leftover_of_a_dest_in_another_folder_is_kept(self, tmp_path):
        from emupipeline.core.transaction import remove_stale_partials

        kept = self._old(tmp_path / "game.partial.chd")
        dests = [tmp_path / "other" / "game.chd"]
        assert remove_stale_partials(tmp_path, legacy_dests=dests) == 0
        assert kept.exists()

    def test_atomic_write_temp_uses_the_prefix(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX

        with atomic_write(tmp_path / "cover.png") as tmp:
            assert tmp.name.startswith(PARTIAL_PREFIX)
            assert tmp.name.endswith(".png")
            assert tmp.parent == tmp_path
            tmp.write_bytes(b"x")

    def test_partial_path_is_hidden_and_keeps_the_extension(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        p = partial_path(tmp_path / "ps1" / "game.chd")
        assert p == tmp_path / "ps1" / f"{PARTIAL_PREFIX}game.chd"
        assert PARTIAL_PREFIX == ".emupipeline-partial-"


class TestFileMode:
    """A write in place does not change the permissions: before, each file became 0600 (mkstemp)."""

    @staticmethod
    def _mode(path) -> int:
        import stat

        return stat.S_IMODE(path.stat().st_mode)

    @pytest.fixture
    def umask(self):
        import os

        old = os.umask(0o022)
        yield os.umask
        os.umask(old)

    @pytest.mark.parametrize("mode", [0o644, 0o640, 0o755])
    def test_replacing_keeps_the_old_mode(self, tmp_path, umask, mode):
        dest = tmp_path / "cover.png"
        dest.write_bytes(b"old")
        dest.chmod(mode)
        with atomic_write(dest) as tmp:
            tmp.write_bytes(b"new")
        assert self._mode(dest) == mode

    def test_mode_survives_discarding_the_old_file(self, tmp_path, umask):
        dest = tmp_path / "cover.png"
        dest.write_bytes(b"old")
        dest.chmod(0o640)
        kept = tmp_path / "kept.png"
        with atomic_write(dest, discard_existing=lambda old: old.replace(kept)) as tmp:
            tmp.write_bytes(b"new")
        assert dest.read_bytes() == b"new"
        assert self._mode(dest) == 0o640

    @pytest.mark.parametrize(("mask", "expected"), [(0o022, 0o644), (0o077, 0o600), (0, 0o666)])
    def test_a_new_file_follows_the_umask(self, tmp_path, umask, mask, expected):
        umask(mask)
        dest = tmp_path / "new.png"
        with atomic_write(dest) as tmp:
            assert self._mode(tmp) == expected
            tmp.write_bytes(b"new")
        assert self._mode(dest) == expected


class TestLongNames:
    """A correct name of up to 255 bytes is also written: the temporary name fits in the limit."""

    @pytest.mark.parametrize(
        "name",
        [
            "A" * 236 + ".png",
            "A" * 251 + ".png",
            "é" * 125 + ".png",
            "Game " + "ç" * 120 + ".webp",
            "B" * 255,
            "x." + "y" * 253,
        ],
    )
    def test_atomic_write_with_a_long_name(self, tmp_path, name):
        import os

        dest = tmp_path / name
        assert len(os.fsencode(dest.name)) <= 255
        dest.write_bytes(b"old")
        with atomic_write(dest) as tmp:
            assert len(os.fsencode(tmp.name)) <= 255
            tmp.name.encode("utf-8")  # cut at the limit of a character
            tmp.write_bytes(b"new")
        assert dest.read_bytes() == b"new"
        assert sorted(p.name for p in tmp_path.iterdir()) == [name]

    def test_long_name_keeps_the_extension(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        p = partial_path(tmp_path / ("A" * 240 + ".chd"), "-1a2b3c4d")
        assert p.name.startswith(PARTIAL_PREFIX + "A")
        assert p.name.endswith("A-1a2b3c4d.chd")
        assert len(p.name.encode()) == 255

    def test_short_name_is_not_cut(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        stem = "A" * (255 - len(PARTIAL_PREFIX) - len(".chd"))
        assert partial_path(tmp_path / f"{stem}.chd").name == f"{PARTIAL_PREFIX}{stem}.chd"

    def test_non_utf8_name_is_cut_in_bytes(self, tmp_path):
        import os

        from emupipeline.core.transaction import partial_path

        name = os.fsdecode(b"\xe9" * 240 + b".png")
        p = partial_path(tmp_path / name, "-1a2b3c4d")
        assert len(os.fsencode(p.name)) == 255
        assert p.name.endswith("-1a2b3c4d.png")

    def test_extension_limit_is_32_bytes(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        ok = "." + "e" * 31
        assert partial_path(tmp_path / f"a{ok}", "-t").name == f"{PARTIAL_PREFIX}a-t{ok}"
        long = "." + "e" * 32
        assert partial_path(tmp_path / f"a{long}", "-t").name == f"{PARTIAL_PREFIX}a{long}-t"


class TestPercentInPartialNames:
    """magick expands `%d` in the name: the partial file of `50%d off.png` went to `500 off`."""

    def test_partial_name_has_no_percent(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        p = partial_path(tmp_path / "50%d off.p%ng", "-t")
        assert p.name == f"{PARTIAL_PREFIX}50_d off-t.p_ng"
        assert p.parent == tmp_path

    def test_long_extension_with_percent(self, tmp_path):
        from emupipeline.core.transaction import PARTIAL_PREFIX, partial_path

        long = "." + "%" * 32
        assert partial_path(tmp_path / f"a{long}").name == f"{PARTIAL_PREFIX}a.{'_' * 32}"

    def test_atomic_write_temp_has_no_percent(self, tmp_path):
        from emupipeline.core.transaction import atomic_write

        dest = tmp_path / "50%d off.webp"
        with atomic_write(dest) as tmp:
            assert "%" not in tmp.name
            tmp.write_bytes(b"x")
        assert dest.read_bytes() == b"x"


class TestLeftoversOfAKill:
    def test_the_next_transaction_cleans_them(self, tmp_path: Path) -> None:
        """24 kills in the middle of the step dat_split left 24 hidden folders (233 MB)."""
        for name in (".txn_ad5h_osd", ".emupipeline-txn-ad5h_osd"):
            (tmp_path / name).mkdir()
            (tmp_path / name / "capcom.dat").write_text("x")
        (tmp_path / ".txn_my_folder").mkdir()  # it is not a name of ours
        with StagingTransaction(tmp_path) as txn:
            txn.stage_path("a.dat").write_text("a")
            txn.commit()
        assert sorted(p.name for p in tmp_path.iterdir()) == [".txn_my_folder", "a.dat"]
