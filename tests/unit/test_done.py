"""core/done.py: o que cada step já produziu (EVS-WO-005 T2)."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from emupipeline.core import done, state


def _file(path: Path, data: bytes = b"imagem") -> Path:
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
        out.write_bytes(b"editada pelo usuario")
        assert not done.is_done(tmp_path, "upscale_images", out, "k1")

    def test_moved_file_is_still_done(self, tmp_path: Path) -> None:
        """A chave é o conteúdo, não o caminho."""
        out = _file(tmp_path / "lib" / "sf2.webp")
        done.mark_done(tmp_path, "upscale_images", out, "k1")
        moved = tmp_path / "lib" / "outra" / "sf2.webp"
        moved.parent.mkdir()
        out.replace(moved)
        assert done.is_done(tmp_path, "upscale_images", moved, "k1")

    def test_reading_never_creates_the_database(self, tmp_path: Path) -> None:
        """Simular e auditar não gravam nada: perguntar não cria o state.db."""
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
        assert str(info.value) == "step vazio: diga qual step produziu o arquivo"


class TestReadingChangesNothing:
    """Simular e auditar perguntam `is_done`: isso não pode migrar nem travar os outros."""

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
        """Hashear um vídeo de 4 GB dentro da trava parava todas as outras threads."""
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
