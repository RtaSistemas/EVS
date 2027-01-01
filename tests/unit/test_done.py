"""core/done.py: what each step already made (EVS-WO-005 T2)."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from emupipeline.core import done, state


def _file(path: Path, data: bytes = b"picture") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class TestSettingsKey:
    def test_order_does_not_matter(self) -> None:
        assert done.settings_key({"a": 1, "b": "x"}) == done.settings_key({"b": "x", "a": 1})

    def test_any_value_changes_the_key(self) -> None:
        base = done.settings_key({"model": "x4plus", "scale": 2})
        assert done.settings_key({"model": "x4plus", "scale": 3}) != base
        assert done.settings_key({"model": "anime", "scale": 2}) != base

    def test_paths_are_accepted_and_count(self) -> None:
        a = done.settings_key({"models_dir": Path("/m/a")})
        assert a != done.settings_key({"models_dir": Path("/m/b")})

    def test_is_short_and_hex(self) -> None:
        key = done.settings_key({"a": 1})
        assert len(key) == 16 and int(key, 16) >= 0


class TestRegistry:
    def test_mark_then_done(self, tmp_path: Path) -> None:
        out = _file(tmp_path / "lib" / "sf2.webp")
        assert not done.is_done(tmp_path, "upscale_images", out, "k1")
        done.mark_done(tmp_path, "upscale_images", out, "k1")
        assert done.is_done(tmp_path, "upscale_images", out, "k1")

    def test_other_step_settings_or_content_is_not_done(self, tmp_path: Path) -> None:
        out = _file(tmp_path / "lib" / "sf2.webp")
        done.mark_done(tmp_path, "upscale_images", out, "k1")
        assert not done.is_done(tmp_path, "image_presets", out, "k1")
        assert not done.is_done(tmp_path, "upscale_images", out, "k2")
        out.write_bytes(b"edited by the user")
        assert not done.is_done(tmp_path, "upscale_images", out, "k1")

    def test_moved_file_is_still_done(self, tmp_path: Path) -> None:
        """The key is the contents, not the path."""
        out = _file(tmp_path / "lib" / "sf2.webp")
        done.mark_done(tmp_path, "upscale_images", out, "k1")
        moved = tmp_path / "lib" / "other" / "sf2.webp"
        moved.parent.mkdir()
        out.replace(moved)
        assert done.is_done(tmp_path, "upscale_images", moved, "k1")

    def test_reading_never_creates_the_database(self, tmp_path: Path) -> None:
        """Simulate and audit write nothing: a question does not make the state.db."""
        out = _file(tmp_path / "lib" / "a.png")
        assert not done.is_done(tmp_path, "s", out, "k")
        assert not state.state_path(tmp_path).exists()

    def test_missing_file_is_not_done(self, tmp_path: Path) -> None:
        out = _file(tmp_path / "a.png")
        done.mark_done(tmp_path, "s", out, "k")
        out.unlink()
        assert not done.is_done(tmp_path, "s", out, "k")

    @pytest.mark.parametrize("step", ["", " "])
    def test_step_is_required(self, tmp_path: Path, step: str) -> None:
        with pytest.raises(ValueError) as info:
            done.mark_done(tmp_path, step, _file(tmp_path / "a"), "k")
        assert str(info.value) == "empty step: give the step that made the file"


class TestReadingChangesNothing:
    """Simulate and audit ask `is_done`: this must not migrate or lock the others."""

    def _old_database(self, base: Path, version: int) -> Path:
        import sqlite3

        path = state.state_path(base)
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(f"PRAGMA user_version = {version}")
        return path

    def test_an_older_database_is_not_migrated(self, tmp_path: Path) -> None:
        import sqlite3

        path = self._old_database(tmp_path, 2)
        out = _file(tmp_path / "lib" / "a.png")
        assert not done.is_done(tmp_path, "s", out, "k")
        with closing(sqlite3.connect(path)) as conn, conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
            tables = conn.execute("SELECT name FROM sqlite_master").fetchall()
        assert tables == []

    def test_a_newer_database_is_refused(self, tmp_path: Path) -> None:
        self._old_database(tmp_path, state.SCHEMA_VERSION + 1)
        with pytest.raises(state.StateError):
            done.is_done(tmp_path, "s", _file(tmp_path / "a.png"), "k")

    def test_the_hash_is_computed_outside_the_database_lock(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The hash of a video of 4 GB in the lock stopped all the other threads."""
        out = _file(tmp_path / "a.png")
        done.mark_done(tmp_path, "s", out, "k")
        real = done.file_sha256
        locked: list[bool] = []

        def spy(path: Path) -> str:
            locked.append(state._lock.locked())
            return real(path)

        monkeypatch.setattr(done, "file_sha256", spy)
        assert done.is_done(tmp_path, "s", out, "k")
        done.mark_done(tmp_path, "s", out, "k2")
        assert locked == [False, False]


class TestAnySettings:
    """Without a key: the file is a result of this step with any settings (inheritance)."""

    def test_marked_with_any_key_is_done(self, tmp_path: Path) -> None:
        out = _file(tmp_path / "lib" / "sf2.webp")
        assert not done.is_done(tmp_path, "upscale_images", out, None)
        done.mark_done(tmp_path, "upscale_images", out, "k1")
        assert done.is_done(tmp_path, "upscale_images", out, None)

    def test_other_step_or_content_is_not_done(self, tmp_path: Path) -> None:
        out = _file(tmp_path / "lib" / "sf2.webp")
        done.mark_done(tmp_path, "image_presets", out, "k1")
        assert not done.is_done(tmp_path, "upscale_images", out, None)
        out.write_bytes(b"other")
        assert not done.is_done(tmp_path, "image_presets", out, None)


class TestInherit:
    """A different step edited the file in place: the new contents inherit the records of the old
    ones."""

    def test_new_content_inherits_every_step_and_key(self, tmp_path: Path) -> None:
        old = _file(tmp_path / "lib" / "sf2.png", b"enlarged")
        done.mark_done(tmp_path, "upscale_images", old, "k1")
        done.mark_done(tmp_path, "image_presets", old, "p1")
        new = _file(tmp_path / "lib" / ".sf2.tmp", b"with preset")
        done.inherit(tmp_path, done.file_sha256(old), new)
        assert done.is_done(tmp_path, "upscale_images", new, "k1")
        assert done.is_done(tmp_path, "image_presets", new, "p1")
        assert not done.is_done(tmp_path, "upscale_images", new, "p1")

    def test_only_the_parent_records_are_copied(self, tmp_path: Path) -> None:
        parent = _file(tmp_path / "a.png", b"pai")
        other = _file(tmp_path / "b.png", b"other")
        done.mark_done(tmp_path, "s", other, "k")
        new = _file(tmp_path / "c.png", b"filho")
        done.inherit(tmp_path, done.file_sha256(parent), new)
        assert not done.is_done(tmp_path, "s", new, None)
        assert done.is_done(tmp_path, "s", other, "k")  # the other one continues

    def test_inherit_twice_is_harmless(self, tmp_path: Path) -> None:
        parent = _file(tmp_path / "a.png", b"pai")
        done.mark_done(tmp_path, "s", parent, "k")
        new = _file(tmp_path / "c.png", b"filho")
        done.inherit(tmp_path, done.file_sha256(parent), new)
        done.inherit(tmp_path, done.file_sha256(parent), new)
        assert done.is_done(tmp_path, "s", new, "k")

    def test_without_a_database_nothing_is_created(self, tmp_path: Path) -> None:
        new = _file(tmp_path / "c.png", b"filho")
        done.inherit(tmp_path, "0" * 64, new)
        assert not state.state_path(tmp_path).exists()

    def test_tracked_digest_only_when_the_database_exists(self, tmp_path: Path) -> None:
        """Without a database, there is nothing to inherit: the file is not read (conversions
        without a record)."""
        f = _file(tmp_path / "a.png", b"pai")
        assert done.tracked_sha256(tmp_path, f) is None
        done.mark_done(tmp_path, "s", _file(tmp_path / "b.png", b"x"), "k")
        assert done.tracked_sha256(tmp_path, f) == done.file_sha256(f)

    def test_no_digest_while_nothing_was_ever_recorded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The database exists (the folder of kept files makes it), but without a record: the file
        is not read (a video of some GB in optimize)."""
        f = _file(tmp_path / "a.mkv", b"video")
        with state.connect(tmp_path):
            pass
        assert state.state_path(tmp_path).exists()
        monkeypatch.setattr(done, "file_sha256", lambda p: pytest.fail(f"leu {p}"))
        assert done.tracked_sha256(tmp_path, f) is None

    def test_an_older_database_gives_no_digest(self, tmp_path: Path) -> None:
        TestReadingChangesNothing()._old_database(tmp_path, 2)
        assert done.tracked_sha256(tmp_path, _file(tmp_path / "a.png")) is None


class TestHasRecords:
    """Do the contents have a record (of any step)? Without a hash, and without a new database."""

    def test_any_step_counts(self, tmp_path: Path) -> None:
        f = _file(tmp_path / "a.webp", b"enlarged")
        done.mark_done(tmp_path, "upscale_images", f, "k")
        assert done.has_records(tmp_path, done.file_sha256(f)) is True

    def test_other_content_has_none(self, tmp_path: Path) -> None:
        done.mark_done(tmp_path, "s", _file(tmp_path / "a.webp", b"x"), "k")
        assert done.has_records(tmp_path, "0" * 64) is False

    def test_without_a_database_nothing_is_created(self, tmp_path: Path) -> None:
        assert done.has_records(tmp_path, "0" * 64) is False
        assert not state.state_path(tmp_path).exists()

    def test_an_older_database_has_none(self, tmp_path: Path) -> None:
        TestReadingChangesNothing()._old_database(tmp_path, 2)
        assert done.has_records(tmp_path, "0" * 64) is False
