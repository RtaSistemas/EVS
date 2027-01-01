"""Tests of core/favorites.py and of `emupipeline favorites` (steps, sequence, and options with a
name)."""

from __future__ import annotations

import sqlite3
import sys
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from emupipeline.core import favorites, settings
from emupipeline.core.favorites import Favorite, FavoriteError, FavoriteExists

if TYPE_CHECKING:
    from pathlib import Path


def _fav(name: str = "Only pictures", *steps: str, **kw: Any) -> Favorite:
    return Favorite(name, steps or ("organize_images", "convert_webp"), **kw)


@pytest.fixture(autouse=True)
def _db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "new" / "settings.db"
    monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(path))
    return path


class TestStore:
    def test_keeps_order_and_options(self) -> None:
        fav = _fav(
            "  Night  ",
            "convert_webp",
            "organize_images",
            mode="normal",
            threads=3,
            stop_on_error=False,
            reverify=True,
        )
        saved = favorites.save(fav)
        assert saved.name == "Night"  # without the spaces at the ends
        assert saved.steps == ("convert_webp", "organize_images")
        assert favorites.get("night") == saved
        assert favorites.names() == ["Night"]
        assert saved.to_dict() == {
            "name": "Night",
            "steps": ["convert_webp", "organize_images"],
            "mode": "normal",
            "threads": 3,
            "stop_on_error": False,
            "reverify": True,
        }

    def test_defaults_are_the_safe_ones(self) -> None:
        fav = favorites.save(_fav())
        assert (fav.mode, fav.threads, fav.stop_on_error, fav.reverify) == (
            "dry-run",
            None,
            True,
            False,
        )

    def test_asking_does_not_create_the_database(self, _db: Path) -> None:
        assert favorites.all_favorites() == []
        with pytest.raises(FavoriteError, match="does not exist"):
            favorites.get("x")
        assert not _db.exists()

    def test_same_name_needs_replace(self) -> None:
        """Uppercase and a composed accent do not make a different favorite."""
        favorites.save(_fav("Éclair"))
        other = _fav("E\u0301CLAIR", "convert_webp")
        with pytest.raises(FavoriteExists, match="Éclair"):
            favorites.save(other)
        assert len(favorites.get("éclair").steps) == 2
        favorites.save(other, replace=True)
        (only,) = favorites.all_favorites()
        assert only.steps == ("convert_webp",)

    def test_listed_by_name(self) -> None:
        for name in ("b", "É", "a"):
            favorites.save(_fav(name))
        assert favorites.names() == ["a", "b", "É"]

    def test_delete(self) -> None:
        favorites.save(_fav("a"))
        favorites.save(_fav("b"))
        favorites.delete("A")
        assert favorites.names() == ["b"]
        with pytest.raises(FavoriteError, match="does not exist"):
            favorites.delete("a")

    def test_the_settings_are_not_touched(self, config_factory, _db: Path) -> None:
        """Same file, different table: no new version, and no change of the version of the database."""
        favorites.save(_fav())
        assert settings.current() is None
        config_factory()
        before = settings.current()
        favorites.save(_fav("b"))
        assert settings.current() == before and len(favorites.names()) == 2
        with sqlite3.connect(_db) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == settings.DB_VERSION

    @pytest.mark.parametrize(
        ("fav", "said"),
        [
            (_fav("   "), "name"),
            (_fav("x" * 61), "60"),
            (_fav("a\nb"), "name"),
            (Favorite("a", ()), "one step or more"),
            (_fav("a", "convert_webp", "convert_webp"), "two times"),
            (_fav("a", "does_not_exist"), "does_not_exist"),
            (_fav("a", mode="delete"), "delete"),
            (_fav("a", threads=0), "1 to 64"),
            (_fav("a", threads=65), "1 to 64"),
        ],
    )
    def test_refused_and_nothing_saved(self, fav: Favorite, said: str) -> None:
        with pytest.raises(FavoriteError, match=said):
            favorites.save(fav)
        assert favorites.all_favorites() == []

    def test_a_step_that_no_longer_exists_is_kept_and_told(self, _db: Path) -> None:
        """Favorite of a version that had a different step: it is in the list; the run tells what is
        missing."""
        favorites.save(_fav("a"))
        with sqlite3.connect(_db) as conn:
            conn.execute('UPDATE favorite SET steps = \'["old", "convert_webp"]\'')
        fav = favorites.get("a")
        assert fav.steps == ("old", "convert_webp")
        with pytest.raises(FavoriteError, match="old"):
            favorites.step_classes(fav)

    def test_step_classes_in_order(self) -> None:
        classes = favorites.step_classes(_fav("a", "convert_webp", "organize_images"))
        assert [c.meta.id for c in classes] == ["convert_webp", "organize_images"]


def _cli(*args: str) -> int:
    from emupipeline.favorites.cli import main

    return main(list(args))


class TestFavoritesCommand:
    def test_save_list_delete(self, capsys) -> None:
        assert _cli("list") == 0
        assert "no saved favorites" in capsys.readouterr().out
        args = (
            "save",
            "Night",
            "--steps",
            "convert_webp,organize_images",
            "--mode",
            "normal",
            "--threads",
            "2",
        )
        assert _cli(*args, "--continue-on-error", "--reverify") == 0
        out = capsys.readouterr().out
        assert 'emupipeline --favorite "Night"' in out
        assert "must be before" in out  # bad sequence: a warning, and it is saved
        fav = favorites.get("Night")
        assert fav == Favorite(
            "Night", ("convert_webp", "organize_images"), "normal", 2, False, True
        )
        assert _cli("list") == 0
        out = capsys.readouterr().out
        assert "Night" in out and "convert_webp → organize_images" in out and "Run" in out
        assert _cli("delete", "night") == 0
        assert favorites.names() == []

    def test_errors_go_to_stderr_with_code_2(self, capsys) -> None:
        assert _cli("save", "a", "--steps", "convert_webp") == 0
        assert _cli("save", "a", "--steps", "convert_webp") == 2
        assert "--replace" in capsys.readouterr().err
        assert _cli("save", "a", "--steps", "organize_images", "--replace") == 0
        assert _cli("save", "b", "--steps", "convert_webp,99") == 2
        assert "99" in capsys.readouterr().err
        assert _cli("save", "b", "--steps", "convert_webp,convert_webp") == 2
        assert _cli("delete", "b") == 2
        assert "does not exist" in capsys.readouterr().err

    def test_list_shows_a_removed_step(self, _db: Path, capsys) -> None:
        favorites.save(_fav("a"))
        with sqlite3.connect(_db) as conn:
            conn.execute("UPDATE favorite SET steps = '[\"old\"]'")
        assert _cli("list") == 0
        assert "old (does not exist now)" in capsys.readouterr().out


class TestRunFromTheTerminal:
    def _run(self, *args: str) -> tuple[Any, int]:
        from emupipeline import cli

        fake = type("R", (), {"status": "done"})()
        with (
            patch("emupipeline.core.pipeline.Pipeline") as pipe,
            patch.object(cli, "_print_result"),
            patch.object(sys, "argv", ["emupipeline", *args]),
            pytest.raises(SystemExit) as exc,
        ):
            pipe.return_value.run.return_value = fake
            cli.main()
        return pipe, exc.value.code

    def test_uses_what_was_saved(self, config_factory) -> None:
        from emupipeline.core.execution_mode import ExecutionMode

        config_factory()
        favorites.save(
            _fav("N", "convert_webp", "organize_images", mode="normal", threads=3, reverify=True)
        )
        pipe, code = self._run("--favorite", "n")
        assert code == 0
        classes, mode = pipe.call_args.args
        assert [c.meta.id for c in classes] == ["convert_webp", "organize_images"]
        assert mode == ExecutionMode.NORMAL
        kw = pipe.call_args.kwargs
        assert (kw["keep_order"], kw["threads"], kw["reverify"]) == (True, 3, True)
        assert kw["stop_on_error"] is True

    def test_the_command_line_wins(self, config_factory) -> None:
        from emupipeline.core.execution_mode import ExecutionMode

        config_factory()
        favorites.save(_fav("N", mode="normal", threads=3))
        pipe, _ = self._run("--favorite", "N", "--dry-run", "--threads", "1", "--continue-on-error")
        assert pipe.call_args.args[1] == ExecutionMode.DRY_RUN
        assert pipe.call_args.kwargs["threads"] == 1
        assert pipe.call_args.kwargs["stop_on_error"] is False

    def test_saved_as_audit_has_a_report(self, config_factory) -> None:
        from emupipeline.core.execution_mode import ExecutionMode

        config_factory()
        favorites.save(_fav("N", mode="audit"))
        pipe, _ = self._run("--favorite", "N")
        assert pipe.call_args.args[1] == ExecutionMode.AUDIT
        assert pipe.call_args.kwargs["audit"] is not None

    def test_unknown_name_lists_the_saved_ones(self, config_factory, capsys) -> None:
        config_factory()
        favorites.save(_fav("Night"))
        pipe, code = self._run("--favorite", "Dia")
        assert code == 2 and not pipe.called
        err = capsys.readouterr().err
        assert "Dia" in err and "Night" in err
