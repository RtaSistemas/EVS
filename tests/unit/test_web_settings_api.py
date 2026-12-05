"""web/settings_api.py: o que a tela Configurações lê e recebe (mutação, WO-006/007)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core import settings
from emupipeline.core.config_schema import ConfigError, FieldError
from emupipeline.web import settings_api

if TYPE_CHECKING:
    import pytest


class TestRead:
    def test_empty_database(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        db = tmp_path / "vazio.db"
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(db))
        body = settings_api.read()
        assert body["settings_path"] == str(db)
        assert (body["revision"], body["values"], body["effective"], body["error"]) == (
            None,
            {},
            None,
            None,
        )
        assert "properties" in body["schema"]

    def test_current_version(self, config_factory: Any) -> None:
        config_factory()
        rev = settings.current()
        assert rev is not None
        body = settings_api.read()
        assert body["settings_path"] == str(settings.settings_path())
        assert (body["revision"], body["saved_at"], body["source"]) == (
            rev.id,
            rev.saved_at,
            "teste",
        )
        assert body["notes"] == list(rev.notes)
        assert body["values"] == rev.data and body["error"] is None

    def test_effective_is_json_with_aliases(self, config_factory: Any) -> None:
        config_factory()
        effective = settings_api.read()["effective"]
        assert "global" in effective and "global_" not in effective  # alias do schema
        assert isinstance(effective["paths"]["images"], str)  # Path vira texto
        assert effective["scan"]["recursive"] is True  # padrão que ninguém gravou

    def test_notes_of_a_migrated_version(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(tmp_path / "s.db"))
        base = tmp_path / "b"
        old = {
            "schema_version": 4,
            "global": {"base_dir": str(base)},
            "paths": {
                "dat_file": "d", "input_roms": "r", "output_roms": "o", "output_imgs": "i",
                "output_xml": "x", "output_dats": "dd", "output_reports": "rp", "output_logs": "l",
            },
        }  # fmt: skip
        settings.save(old, source="teste")
        assert settings_api.read()["notes"] == ["paths.output_imgs → paths.images"]


class TestSave:
    def _values(self, config_factory: Any) -> dict[str, Any]:
        config_factory()
        rev = settings.current()
        assert rev is not None
        return rev.data

    def test_ok_body(self, config_factory: Any) -> None:
        values = self._values(config_factory)
        status, body = settings_api.save(values, settings.current().id)
        rev = settings.current()
        assert status == 200
        assert body == {
            "revision": rev.id, "saved_at": rev.saved_at, "source": "painel", "notes": [],
        }  # fmt: skip

    def test_refusal_lists_the_fields(self, config_factory: Any) -> None:
        values = self._values(config_factory)
        values["videos"] = {"crf": 99}
        assert settings_api.save(values, None) == (
            422,
            {"errors": [{"field": "videos.crf", "value": 99, "message": "deve ser no máximo 51"}]},
        )

    def test_conflict_is_409(self, config_factory: Any) -> None:
        values = self._values(config_factory)
        status, body = settings_api.save(values, 99)
        assert status == 409 and body["detail"].startswith("a configuração mudou (versão ")

    def test_settings_error_is_500(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom(*a: Any, **k: Any) -> None:
            raise settings.SettingsError("banco mais novo")

        monkeypatch.setattr(settings_api.settings, "save", boom)
        assert settings_api.save({}, None) == (500, {"detail": "banco mais novo"})


class TestHistoryAndRevision:
    def test_history_and_revision_bodies(self, config_factory: Any) -> None:
        config_factory()
        rev = settings.current()
        assert rev is not None
        listed = settings_api.history()["revisions"]
        assert listed[0] == {
            "revision": rev.id,
            "saved_at": rev.saved_at,
            "source": "teste",
            "notes": [],
        }  # a mais nova primeiro
        assert [r["source"] for r in listed] == ["teste", "máquina de teste"]
        status, body = settings_api.revision(rev.id)
        assert status == 200
        assert body == {
            "revision": rev.id, "saved_at": rev.saved_at, "source": "teste", "notes": [],
            "values": rev.data,
        }  # fmt: skip

    def test_unknown_revision(self, config_factory: Any) -> None:
        config_factory()
        assert settings_api.revision(999) == (404, {"detail": "versão 999 não existe"})
        assert settings_api.restore(999) == (404, {"detail": "versão 999 não existe"})

    def test_restore_ok(self, config_factory: Any) -> None:
        config_factory()
        first = settings.current()
        assert first is not None
        status, body = settings_api.restore(first.id)
        assert status == 200 and body["revision"] == first.id + 1
        assert body["source"] == f"restaurada da versão {first.id}"

    def test_restore_of_a_version_that_no_longer_validates(
        self, config_factory: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(*a: Any, **k: Any) -> None:
            raise ConfigError("configuração", [FieldError("videos.crff", 1, "chave desconhecida")])

        monkeypatch.setattr(settings_api.settings, "restore", boom)
        assert settings_api.restore(1) == (
            422,
            {"errors": [{"field": "videos.crff", "value": 1, "message": "chave desconhecida"}]},
        )


class TestListDirs:
    def test_exact_body_sorted_ignoring_case_and_hiding_dotted(self, tmp_path: Path) -> None:
        for name in ("a", "B", "c", ".oculta"):
            (tmp_path / name).mkdir()
        (tmp_path / "arquivo").write_text("x", encoding="utf-8")
        assert settings_api.list_dirs(str(tmp_path)) == (
            200,
            {"path": str(tmp_path), "parent": str(tmp_path.parent), "dirs": ["a", "B", "c"]},
        )

    def test_relative_path(self) -> None:
        assert settings_api.list_dirs("roms") == (400, {"detail": "use um caminho absoluto"})

    def test_missing_folder(self, tmp_path: Path) -> None:
        gone = tmp_path / "nao"
        assert settings_api.list_dirs(str(gone)) == (
            404,
            {"detail": f"pasta não encontrada: {gone}"},
        )

    def test_no_access(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def denied(self: Path) -> Any:
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(Path, "iterdir", denied)
        assert settings_api.list_dirs(str(tmp_path)) == (
            403,
            {"detail": f"sem acesso a {tmp_path}: Permission denied"},
        )

    def test_empty_is_the_home(self) -> None:
        status, body = settings_api.list_dirs("")
        assert status == 200 and body["path"] == str(Path.home().resolve())
