"""`emupipeline config …`: see, change, import, and export the configuration (EVS-WO-006)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from emupipeline.config.cli import main
from emupipeline.core import settings

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


class TestShowAndGet:
    def test_show_json_is_the_current_version(self, config_factory: Any, capsys: Any) -> None:
        config_factory({"global": {"threads": 3}})
        code, out, _ = _run(capsys, "show", "--json")
        assert code == 0
        assert json.loads(out)["global"]["threads"] == 3

    def test_show_names_the_database_and_version(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        code, out, _ = _run(capsys, "show")
        rev = settings.current()
        assert code == 0 and rev is not None
        assert str(settings.settings_path()) in out and f"version {rev.id}" in out

    def test_get_one_key(self, config_factory: Any, capsys: Any) -> None:
        config_factory({"videos": {"crf": 23}})
        assert _run(capsys, "get", "videos.crf")[:2] == (0, "23\n")

    def test_get_default_value_not_written(self, config_factory: Any, capsys: Any) -> None:
        """A key that nobody saved shows the valid value (the default of the schema)."""
        config_factory()
        code, out, _ = _run(capsys, "get", "scan.recursive")
        assert (code, out) == (0, "true\n")

    def test_get_unknown_key(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        code, _, err = _run(capsys, "get", "videos.does_not_exist")
        assert code == 2 and "videos.does_not_exist" in err

    def test_nothing_configured(self, tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "empty.db"))
        code, _, err = _run(capsys, "show")
        assert code == 2 and "config import" in err


class TestBrokenDatabase:
    def test_a_file_that_is_not_a_database_exits_2_with_a_message(
        self, tmp_path: Path, monkeypatch: Any, capsys: Any
    ) -> None:
        bad = tmp_path / "settings.db"
        bad.write_bytes(b"this is not a sqlite database" * 100)
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(bad))
        for argv in (("show",), ("set", "videos.crf=23")):
            code, _, err = _run(capsys, *argv)
            assert code == 2
            assert str(bad) in err and "not a database" in err


class TestSet:
    def test_set_saves_a_new_version(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        before = settings.current()
        code, out, _ = _run(capsys, "set", "videos.crf=20", "scan.max_depth=1")
        now = settings.current()
        assert code == 0 and before is not None and now is not None
        assert now.id == before.id + 1 and now.source == "cli"
        assert (now.data["videos"]["crf"], now.data["scan"]["max_depth"]) == (20, 1)
        assert f"version {now.id}" in out

    def test_text_value_stays_text(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        _run(capsys, "set", "videos.preset=slow")
        now = settings.current()
        assert now is not None and now.data["videos"]["preset"] == "slow"

    def test_invalid_value_is_refused_field_by_field(
        self, config_factory: Any, capsys: Any
    ) -> None:
        config_factory()
        before = settings.current()
        code, _, err = _run(capsys, "set", "videos.crf=99")
        assert code == 2 and "videos.crf" in err
        assert settings.current() == before  # nothing saved

    def test_typo_in_the_key_is_refused_with_a_suggestion(
        self, config_factory: Any, capsys: Any
    ) -> None:
        config_factory()
        before = settings.current()
        code, _, err = _run(capsys, "set", "videos.crff=23")
        assert code == 2 and "is it videos.crf?" in err
        assert settings.current() == before

    def test_the_first_set_starts_the_configuration(
        self, tmp_path: Any, monkeypatch: Any, capsys: Any
    ) -> None:
        """New computer, only the terminal: before, "nothing configured", and there was no way to
        start."""
        from emupipeline.core import settings

        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "new" / "settings.db"))
        assert main(["set", f"global.base_dir={tmp_path}"]) == 0
        rev = settings.current()
        assert rev is not None and rev.data["global"]["base_dir"] == str(tmp_path)

    def test_unset_goes_back_to_the_default(self, config_factory: Any, capsys: Any) -> None:
        config_factory({"videos": {"crf": 20}})
        assert _run(capsys, "unset", "videos.crf")[0] == 0
        now = settings.current()
        assert now is not None and "crf" not in now.data["videos"]

    def test_pair_without_equals(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        code, _, err = _run(capsys, "set", "videos.crf")
        assert code == 2 and "key=value" in err


class TestHistory:
    def test_history_and_restore(self, config_factory: Any, capsys: Any) -> None:
        config_factory({"videos": {"crf": 20}})
        first = settings.current()
        _run(capsys, "set", "videos.crf=30")
        code, out, _ = _run(capsys, "history")
        assert code == 0 and "cli" in out and "test" in out
        assert first is not None
        assert _run(capsys, "restore", str(first.id))[0] == 0
        now = settings.current()
        assert now is not None and now.data["videos"]["crf"] == 20

    def test_restore_unknown(self, config_factory: Any, capsys: Any) -> None:
        config_factory()
        code, _, err = _run(capsys, "restore", "999")
        assert code == 2 and "999" in err


class TestImportExport:
    def test_export_then_import(self, config_factory: Any, capsys: Any, tmp_path: Path) -> None:
        config_factory({"videos": {"crf": 21}})
        dump = tmp_path / "backup.json"
        assert _run(capsys, "export", str(dump))[0] == 0
        _run(capsys, "set", "videos.crf=30")
        code, out, _ = _run(capsys, "import", str(dump))
        now = settings.current()
        assert code == 0 and now is not None and now.data["videos"]["crf"] == 21
        assert f"version {now.id}" in out

    def test_export_to_a_non_utf8_name_is_printed_escaped(
        self, config_factory: Any, tmp_path: Path, strict_stdio: Any
    ) -> None:
        import os

        config_factory()
        dump = tmp_path / os.fsdecode(b"c\xf3py.json")
        with strict_stdio() as read:
            assert main(["export", str(dump)]) == 0
            assert main(["export", str(dump)]) == 2
        out, err = read()
        assert "c\\xf3py.json" in out and "c\\xf3py.json" in err
        assert dump.exists()

    def test_export_does_not_overwrite(
        self, config_factory: Any, capsys: Any, tmp_path: Path
    ) -> None:
        config_factory()
        dump = tmp_path / "backup.json"
        dump.write_text("meu", encoding="utf-8")
        code, _, err = _run(capsys, "export", str(dump))
        assert code == 2 and "exists" in err
        assert dump.read_text(encoding="utf-8") == "meu"

    def test_import_invalid_file(self, config_factory: Any, capsys: Any, tmp_path: Path) -> None:
        config_factory()
        bad = tmp_path / "bad.json"
        bad.write_text(json.dumps({"schema_version": 5, "videos": {"crf": 99}}), encoding="utf-8")
        code, _, err = _run(capsys, "import", str(bad))
        assert code == 2 and "videos.crf" in err
