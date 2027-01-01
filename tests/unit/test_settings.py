"""core/settings.py: a configuração mora num banco SQLite, com histórico (EVS-WO-006)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING, Any

import pytest

from emupipeline.core import settings

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "conf" / "settings.db"
    monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(path))
    return path


def _valid(tmp_path: Path, **paths: Any) -> dict[str, Any]:
    base = tmp_path / "base"
    return {
        "global": {"base_dir": str(base)},
        "paths": {
            "dat_file": str(base / "dats" / "a.dat"),
            "input_roms": str(base / "roms"),
            "output_roms": str(base / "out" / "roms"),
            "images": str(base / "media"),
            "output_xml": str(base / "out" / "gamelist.xml"),
            "output_dats": str(base / "out" / "dats"),
            "output_reports": str(base / "out" / "reports"),
            "output_logs": str(base / "out" / "logs"),
            **paths,
        },
    }


class TestWhere:
    def test_env_wins(self, db: Path) -> None:
        assert settings.settings_path() == db

    def test_default_is_the_user_config_folder(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.delenv("EMUPIPELINE_SETTINGS", raising=False)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        assert settings.settings_path() == tmp_path / "xdg" / "emupipeline" / "settings.db"


class TestSaveAndRead:
    def test_empty_until_the_first_save(self, db: Path) -> None:
        assert settings.current() is None
        assert not db.exists()  # perguntar não cria o banco

    def test_save_validates_and_versions(self, db: Path, tmp_path: Path) -> None:
        first = settings.save(_valid(tmp_path), source="painel")
        second = settings.save(_valid(tmp_path, images=str(tmp_path / "outra")), source="cli")
        assert second.id == first.id + 1
        now = settings.current()
        assert now is not None and now.id == second.id
        assert now.data["paths"]["images"] == str(tmp_path / "outra")
        assert now.data["schema_version"] == settings.schema_version()
        assert [r.source for r in settings.history()] == ["cli", "painel"]

    def test_invalid_is_refused_with_the_field(self, db: Path, tmp_path: Path) -> None:
        data = _valid(tmp_path)
        data["videos"] = {"crf": 99}
        with pytest.raises(settings.InvalidSettings) as info:
            settings.save(data, source="painel")
        assert [e.field for e in info.value.errors] == ["videos.crf"]
        assert settings.current() is None  # nada gravado

    def test_unsafe_path_is_refused_with_the_field(self, db: Path, tmp_path: Path) -> None:
        with pytest.raises(settings.InvalidSettings) as info:
            settings.save(_valid(tmp_path, images="/"), source="painel")
        assert [e.field for e in info.value.errors] == ["paths.images"]

    def test_someone_else_saved_first(self, db: Path, tmp_path: Path) -> None:
        """O painel manda a versão que leu; se outra gravação veio antes, recusa."""
        first = settings.save(_valid(tmp_path), source="painel")
        settings.save(_valid(tmp_path), source="cli")
        with pytest.raises(settings.Conflict):
            settings.save(_valid(tmp_path), source="painel", expected=first.id)

    def test_restore_is_a_new_version(self, db: Path, tmp_path: Path) -> None:
        first = settings.save(_valid(tmp_path), source="painel")
        settings.save(_valid(tmp_path, images=str(tmp_path / "x")), source="painel")
        back = settings.restore(first.id)
        assert back.id == first.id + 2
        assert back.data["paths"]["images"] == first.data["paths"]["images"]
        assert back.source == f"restaurada da versão {first.id}"

    def test_unknown_version(self, db: Path) -> None:
        with pytest.raises(KeyError, match="7"):
            settings.restore(7)


class TestImportExport:
    def test_export_then_import_on_another_machine(
        self, db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        settings.save(_valid(tmp_path), source="painel")
        dump = tmp_path / "backup.json"
        settings.export_json(dump)
        assert json.loads(dump.read_text(encoding="utf-8"))["paths"]["images"]
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "outra" / "settings.db"))
        rev = settings.import_file(dump)
        assert rev.source == f"importada de {dump}"
        assert rev.data["paths"] == json.loads(dump.read_text(encoding="utf-8"))["paths"]

    def test_old_yaml_is_imported_and_migrated(self, db: Path, tmp_path: Path) -> None:
        import yaml

        old = _valid(tmp_path)
        old["schema_version"] = 4
        old["paths"]["output_imgs"] = old["paths"].pop("images")
        src = tmp_path / "config.yaml"
        src.write_text(yaml.dump(old), encoding="utf-8")
        before = src.read_bytes()
        rev = settings.import_file(src)
        assert rev.data["paths"]["images"] == old["paths"]["output_imgs"]
        assert rev.notes and "paths.output_imgs → paths.images" in " ".join(rev.notes)
        assert src.read_bytes() == before  # o arquivo antigo fica intocado


class TestDatabase:
    def test_newer_database_is_refused(self, db: Path) -> None:
        db.parent.mkdir(parents=True)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("PRAGMA user_version = 99")
        with pytest.raises(settings.SettingsError, match="mais nova"):
            settings.current()


class TestWriteFailures:
    """Falha ao abrir a transação não vira "cannot rollback" e esconde a causa."""

    def test_a_file_that_is_not_a_database_shows_the_real_error(
        self, db: Path, tmp_path: Path
    ) -> None:
        db.parent.mkdir(parents=True)
        db.write_bytes(b"isto nao e um banco sqlite" * 100)
        with pytest.raises(sqlite3.DatabaseError, match="not a database"):
            settings.save(_valid(tmp_path), source="cli")

    def test_an_error_inside_the_transaction_rolls_back(self, db: Path, tmp_path: Path) -> None:
        settings.save(_valid(tmp_path), source="cli")
        with pytest.raises(settings.Conflict):
            settings.save(_valid(tmp_path), source="cli", expected=0)
        with closing(sqlite3.connect(db)) as conn:
            assert conn.execute("SELECT count(*) FROM revision").fetchone()[0] == 1


class TestDetails:
    """O que a mutação mostrou que faltava provar (mutation_gate.sh)."""

    def test_default_without_xdg_is_home_dot_config(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.delenv("EMUPIPELINE_SETTINGS", raising=False)
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        monkeypatch.setenv("HOME", str(tmp_path))
        assert settings.settings_path() == tmp_path / ".config" / "emupipeline" / "settings.db"

    def test_saved_at_is_utc_and_source_is_kept(self, db: Path, tmp_path: Path) -> None:
        rev = settings.save(_valid(tmp_path), source="painel")
        assert rev.saved_at.endswith("+00:00") and rev.source == "painel"

    def test_database_without_versions(self, db: Path) -> None:
        """Arquivo que existe mas sem tabela (ou com a tabela vazia): nada configurado."""
        db.parent.mkdir(parents=True)
        sqlite3.connect(db).close()
        assert (settings.current(), settings.history()) == (None, [])
        with pytest.raises(KeyError):
            settings.get(1)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "CREATE TABLE revision (id INTEGER PRIMARY KEY AUTOINCREMENT, saved_at TEXT,"
                " source TEXT, data TEXT, notes TEXT)"
            )
        assert (settings.current(), settings.history()) == (None, [])

    def test_history_shows_the_last_50(self, db: Path, tmp_path: Path) -> None:
        for _ in range(51):
            settings.save(_valid(tmp_path), source="cli")
        revs = settings.history()
        assert len(revs) == 50 and revs[0].id == 51

    def test_data_without_version_is_the_current_format(self, db: Path, tmp_path: Path) -> None:
        """Sem schema_version, o painel e o terminal falam do formato atual: nada a migrar."""
        rev = settings.save(_valid(tmp_path), source="painel")
        assert rev.notes == ()
        assert set(rev.data) == {"global", "paths", "schema_version"}

    def test_refusal_says_where(self, db: Path, tmp_path: Path) -> None:
        data = _valid(tmp_path)
        data["videos"] = {"crf": 99}
        with pytest.raises(settings.InvalidSettings) as info:
            settings.save(data, source="painel")
        assert info.value.origin == "configuração"
        bad = tmp_path / "ruim.json"
        bad.write_text(json.dumps({**data, "schema_version": 5}), encoding="utf-8")
        with pytest.raises(settings.InvalidSettings) as info:
            settings.import_file(bad)
        assert info.value.origin == "ruim.json"

    def test_conflict_says_which_versions(self, db: Path, tmp_path: Path) -> None:
        settings.save(_valid(tmp_path), source="painel")
        settings.save(_valid(tmp_path), source="cli")
        with pytest.raises(settings.Conflict, match=r"versão 2\) depois que você leu a versão 1"):
            settings.save(_valid(tmp_path), source="painel", expected=1)

    def test_database_is_readable_text(self, db: Path, tmp_path: Path) -> None:
        """Quem abre o banco com o sqlite3 lê acentos e setas, não \\u00e3."""
        old = _valid(tmp_path, images=str(tmp_path / "mídia"))
        old["schema_version"] = 4
        old["paths"]["output_imgs"] = old["paths"].pop("images")
        src = tmp_path / "config.yaml"
        import yaml

        src.write_text(yaml.dump(old, allow_unicode=True), encoding="utf-8")
        settings.import_file(src)
        with closing(sqlite3.connect(db)) as conn, conn:
            data, notes = conn.execute("SELECT data, notes FROM revision").fetchone()
        assert "mídia" in data and "→" in notes

    def test_path_objects_are_saved_as_text(self, db: Path, tmp_path: Path) -> None:
        data = _valid(tmp_path)
        data["paths"]["images"] = tmp_path / "media"  # Path, não str
        rev = settings.save(data, source="cli")
        assert rev.data["paths"]["images"] == str(tmp_path / "media")

    def test_export_without_anything(self, db: Path, tmp_path: Path) -> None:
        with pytest.raises(settings.SettingsError, match="^nada para exportar"):
            settings.export_json(tmp_path / "x.json")
