"""web/settings_api.py: what the Settings screen reads and gets (mutation, WO-006/007)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from emupipeline.core import settings
from emupipeline.core.config_schema import ConfigError, FieldError
from emupipeline.web import settings_api


class TestRead:
    def test_empty_database(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        db = tmp_path / "empty.db"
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
            "test",
        )
        assert body["notes"] == list(rev.notes)
        assert body["values"] == rev.data and body["error"] is None

    def test_effective_is_json_with_aliases(self, config_factory: Any) -> None:
        config_factory()
        effective = settings_api.read()["effective"]
        assert "global" in effective and "global_" not in effective  # alias of the schema
        assert isinstance(effective["paths"]["images"], str)  # a Path becomes text
        assert effective["scan"]["recursive"] is True  # default that nobody saved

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
        settings.save(old, source="test")
        notes = settings_api.read()["notes"]
        assert notes[0] == "paths.output_imgs → paths.images"
        assert len(notes) == 2 and "organization_mode stays subfolders" in notes[1]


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
            "revision": rev.id, "saved_at": rev.saved_at, "source": "panel", "notes": [],
        }  # fmt: skip

    def test_refusal_lists_the_fields(self, config_factory: Any) -> None:
        values = self._values(config_factory)
        values["videos"] = {"crf": 99}
        assert settings_api.save(values, None) == (
            422,
            {"errors": [{"field": "videos.crf", "value": 99, "message": "must be 51 or less"}]},
        )

    def test_conflict_is_409(self, config_factory: Any) -> None:
        values = self._values(config_factory)
        status, body = settings_api.save(values, 99)
        assert status == 409 and body["detail"].startswith("the configuration changed (version ")

    def test_settings_error_is_500(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom(*a: Any, **k: Any) -> None:
            raise settings.SettingsError("newer database")

        monkeypatch.setattr(settings_api.settings, "save", boom)
        assert settings_api.save({}, None) == (500, {"detail": "newer database"})


class TestHistoryAndRevision:
    def test_history_and_revision_bodies(self, config_factory: Any) -> None:
        config_factory()
        rev = settings.current()
        assert rev is not None
        listed = settings_api.history()["revisions"]
        assert listed[0] == {
            "revision": rev.id,
            "saved_at": rev.saved_at,
            "source": "test",
            "notes": [],
        }  # the newest first
        assert [r["source"] for r in listed] == ["test", "test computer"]
        status, body = settings_api.revision(rev.id)
        assert status == 200
        assert body == {
            "revision": rev.id, "saved_at": rev.saved_at, "source": "test", "notes": [],
            "values": rev.data,
        }  # fmt: skip

    def test_unknown_revision(self, config_factory: Any) -> None:
        config_factory()
        assert settings_api.revision(999) == (404, {"detail": "version 999 does not exist"})
        assert settings_api.restore(999) == (404, {"detail": "version 999 does not exist"})

    def test_restore_ok(self, config_factory: Any) -> None:
        config_factory()
        first = settings.current()
        assert first is not None
        status, body = settings_api.restore(first.id)
        assert status == 200 and body["revision"] == first.id + 1
        assert body["source"] == f"restored from version {first.id}"

    def test_restore_of_a_version_that_no_longer_validates(
        self, config_factory: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(*a: Any, **k: Any) -> None:
            raise ConfigError("configuration", [FieldError("videos.crff", 1, "unknown key")])

        monkeypatch.setattr(settings_api.settings, "restore", boom)
        assert settings_api.restore(1) == (
            422,
            {"errors": [{"field": "videos.crff", "value": 1, "message": "unknown key"}]},
        )


class TestListDirs:
    def test_exact_body_sorted_ignoring_case_and_hiding_dotted(self, tmp_path: Path) -> None:
        for name in ("a", "B", "c", ".hidden"):
            (tmp_path / name).mkdir()
        (tmp_path / "file").write_text("x", encoding="utf-8")
        assert settings_api.list_dirs(str(tmp_path)) == (
            200,
            {"path": str(tmp_path), "parent": str(tmp_path.parent), "dirs": ["a", "B", "c"]},
        )

    def test_nul_byte_is_a_400_not_a_crash(self, tmp_path: Path) -> None:
        refused = (400, {"detail": "the path is not valid"})
        assert settings_api.list_dirs(f"{tmp_path}\x00x") == refused
        assert settings_api.make_dir(f"{tmp_path}\x00x", "new") == refused

    def test_relative_path(self) -> None:
        assert settings_api.list_dirs("roms") == (400, {"detail": "use an absolute path"})

    def test_a_path_too_long_is_a_400_not_a_crash(self, tmp_path: Path) -> None:
        """ENAMETOOLONG of is_dir() became a 500 (folder and file use the same selector)."""
        long = f"{tmp_path}/{'a' * 5000}"
        for status, body in (
            settings_api.list_dirs(long),
            settings_api.list_dirs(long, files=True),
            settings_api.make_dir(long, "new"),
        ):
            assert status == 400 and body["detail"].startswith("the path is not valid: ")

    def test_an_unknown_user_is_a_400_not_a_crash(self) -> None:
        """`~nobody-here` raises RuntimeError in expanduser()."""
        status, body = settings_api.list_dirs("~user-that-really-does-not-exist/x")
        assert status == 400 and body["detail"].startswith("the path is not valid: ")
        assert settings_api.make_dir("~user-that-really-does-not-exist", "x")[0] == 400

    def test_missing_folder(self, tmp_path: Path) -> None:
        gone = tmp_path / "no"
        assert settings_api.list_dirs(str(gone)) == (
            404,
            {"detail": f"cannot find the folder: {gone}"},
        )

    def test_no_access(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def denied(self: Path) -> Any:
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(Path, "iterdir", denied)
        assert settings_api.list_dirs(str(tmp_path)) == (
            403,
            {"detail": f"no access to {tmp_path}: Permission denied"},
        )

    def test_empty_is_the_home(self) -> None:
        status, body = settings_api.list_dirs("")
        assert status == 200 and body["path"] == str(Path.home().resolve())


class TestPickerFiles:
    """Select a file (DAT, catver.ini, gamelist.xml, catalog.db), not only a folder."""

    def _tree(self, root: Path) -> None:
        for name in ("folder", ".hidden"):
            (root / name).mkdir()
        for name in ("B.dat", "a.dat", ".hidden.dat"):
            (root / name).write_text("x", encoding="utf-8")

    def test_files_are_listed_only_when_asked(self, tmp_path: Path) -> None:
        self._tree(tmp_path)
        _, plain = settings_api.list_dirs(str(tmp_path))
        assert "files" not in plain and plain["dirs"] == ["folder"]
        status, body = settings_api.list_dirs(str(tmp_path), files=True)
        assert status == 200 and body["dirs"] == ["folder"]
        assert body["files"] == ["a.dat", "B.dat"]  # no hidden ones, sequence without uppercase

    def test_hidden_entries_on_request(self, tmp_path: Path) -> None:
        self._tree(tmp_path)
        _, body = settings_api.list_dirs(str(tmp_path), files=True, hidden=True)
        assert body["dirs"] == [".hidden", "folder"]
        assert body["files"] == [".hidden.dat", "a.dat", "B.dat"]
        _, only_dirs = settings_api.list_dirs(str(tmp_path), hidden=True)
        assert only_dirs["dirs"] == [".hidden", "folder"] and "files" not in only_dirs

    def test_a_file_is_not_a_dir_entry(self, tmp_path: Path) -> None:
        self._tree(tmp_path)
        _, body = settings_api.list_dirs(str(tmp_path), files=True)
        assert "b.dat" not in body["dirs"] and "folder" not in body["files"]


class TestMakeDir:
    def test_creates_the_folder(self, tmp_path: Path) -> None:
        status, body = settings_api.make_dir(str(tmp_path), "New folder")
        assert (status, body) == (200, {"path": str(tmp_path / "New folder")})
        assert (tmp_path / "New folder").is_dir()

    @pytest.mark.parametrize(
        "name", ["", "  ", ".", "..", "a/b", "a\\b", "x" * 201, "..hidden/x", "a\x00b"]
    )
    def test_bad_names(self, tmp_path: Path, name: str) -> None:
        status, body = settings_api.make_dir(str(tmp_path), name)
        assert status == 400
        assert body == {"detail": "this name is not valid: use a simple name, without slashes"}
        assert list(tmp_path.iterdir()) == []

    def test_ordinary_letters_are_fine(self, tmp_path: Path) -> None:
        assert settings_api.make_dir(str(tmp_path), "XBox 360")[0] == 200

    def test_the_name_limit_is_200_characters(self, tmp_path: Path) -> None:
        assert settings_api.make_dir(str(tmp_path), "x" * 200)[0] == 200
        assert settings_api.make_dir(str(tmp_path), "y" * 201)[0] == 400

    def test_name_is_trimmed(self, tmp_path: Path) -> None:
        assert settings_api.make_dir(str(tmp_path), "  roms  ")[1] == {
            "path": str(tmp_path / "roms")
        }

    def test_parent_must_be_absolute_and_exist(self, tmp_path: Path) -> None:
        assert settings_api.make_dir("rel", "x") == (400, {"detail": "use an absolute path"})
        gone = tmp_path / "no"
        assert settings_api.make_dir(str(gone), "x") == (
            404, {"detail": f"cannot find the folder: {gone}"}
        )  # fmt: skip

    def test_existing_name_is_409(self, tmp_path: Path) -> None:
        (tmp_path / "roms").mkdir()
        assert settings_api.make_dir(str(tmp_path), "roms") == (
            409, {"detail": f"{tmp_path / 'roms'} exists"}
        )  # fmt: skip

    def test_existing_file_with_that_name_is_409(self, tmp_path: Path) -> None:
        (tmp_path / "roms").write_text("x", encoding="utf-8")
        assert settings_api.make_dir(str(tmp_path), "roms")[0] == 409

    def test_no_permission_is_403(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def denied(self: Path, *a: Any, **k: Any) -> None:
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(Path, "mkdir", denied)
        assert settings_api.make_dir(str(tmp_path), "x") == (
            403, {"detail": f"no permission in {tmp_path}: Permission denied"}
        )  # fmt: skip

    def test_a_symlink_parent_is_resolved(self, tmp_path: Path) -> None:
        real = tmp_path / "real"
        real.mkdir()
        (tmp_path / "link").symlink_to(real)
        status, body = settings_api.make_dir(str(tmp_path / "link"), "x")
        assert status == 200 and body == {"path": str(real / "x")}


class TestShortcuts:
    def test_home_and_mounts(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        media = tmp_path / "media"
        (media / "B-card").mkdir(parents=True)
        (media / "a-disco").mkdir()
        (media / "file").write_text("x", encoding="utf-8")
        home.mkdir()
        assert settings_api.shortcuts(home, (media, tmp_path / "does-not-exist")) == [
            {"label": "Home", "path": str(home)},
            {"label": "a-disco", "path": str(media / "a-disco")},
            {"label": "B-card", "path": str(media / "B-card")},
        ]

    def test_without_mounts(self, tmp_path: Path) -> None:
        assert settings_api.shortcuts(tmp_path, ()) == [{"label": "Home", "path": str(tmp_path)}]

    def test_unreadable_mount_is_skipped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mount = tmp_path / "m"
        mount.mkdir()
        real = Path.iterdir

        def deny(self: Path) -> Any:
            if self == mount:
                raise PermissionError(13, "denied")
            return real(self)

        monkeypatch.setattr(Path, "iterdir", deny)
        assert settings_api.shortcuts(tmp_path, (mount,)) == [
            {"label": "Home", "path": str(tmp_path)}
        ]

    def test_an_unreadable_mount_does_not_hide_the_next_ones(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bad, good = tmp_path / "bad", tmp_path / "bom"
        (good / "SD").mkdir(parents=True)
        bad.mkdir()
        real = Path.iterdir

        def deny(self: Path) -> Any:
            if self == bad:
                raise PermissionError(13, "denied")
            return real(self)

        monkeypatch.setattr(Path, "iterdir", deny)
        assert settings_api.shortcuts(tmp_path, (bad, good)) == [
            {"label": "Home", "path": str(tmp_path)},
            {"label": "SD", "path": str(good / "SD")},
        ]

    def test_default_mounts_are_the_usual_ones(self) -> None:
        assert [str(m) for m in settings_api.MOUNT_ROOTS] == ["/run/media", "/mnt", "/media"]
