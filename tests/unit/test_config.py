"""
Unit tests for load_config/get_config and config_schema.

Priority P0.
Coverage target: 85%
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
import yaml


def _as_file(cfg: object) -> Path:
    """The current version of the database in a config.yaml (for the migration tests)."""
    from emupipeline.core import settings

    path = cfg.base_dir / "config.yaml"  # type: ignore[attr-defined]  # — AppConfig
    path.write_text(yaml.dump(settings.current().data), encoding="utf-8")
    return path


class TestConfigLoader:
    def test_loads_valid_config(self, config_factory, tmp_project):
        cfg = config_factory()
        assert cfg.get("global", "threads") == 2

    def test_base_dir_is_path(self, config_factory, tmp_project):
        cfg = config_factory()
        assert isinstance(cfg.base_dir, Path)
        assert cfg.base_dir == tmp_project

    def test_origin_is_the_settings_database(self, config_factory):
        from emupipeline.core import settings

        cfg = config_factory()
        assert cfg.revision == settings.current().id
        assert cfg.origin == f"{settings.settings_path()} (version {cfg.revision})"

    def test_paths_are_absolute(self, config_factory):
        cfg = config_factory()
        dat = cfg.get("paths", "dat_file")
        assert Path(str(dat)).is_absolute()

    def test_env_variables_in_paths_are_expanded_first(self, config_factory, tmp_path, monkeypatch):
        """`$ROMS/x.dat` with ROMS=/mnt/roms is /mnt/roms/x.dat, not <base>/mnt/roms/x.dat."""
        roms = tmp_path / "card" / "roms"
        monkeypatch.setenv("EMU_TEST_ROMS", str(roms))
        cfg = config_factory({"paths": {"dat_file": "$EMU_TEST_ROMS/x.dat", "input_roms": "rel"}})
        assert Path(str(cfg.get("paths", "dat_file"))) == roms / "x.dat"
        assert Path(str(cfg.get("paths", "input_roms"))) == Path(cfg.base_dir) / "rel"

    def test_get_section_returns_object(self, config_factory):
        cfg = config_factory()
        videos = cfg.get("videos")
        assert videos is not None
        assert hasattr(videos, "crf")

    def test_get_default_for_missing_key(self, config_factory):
        cfg = config_factory()
        val = cfg.get("global", "nonexistent_key", "default_value")
        assert val == "default_value"

    def test_get_config_returns_process_config(self, config_factory):
        cfg1 = config_factory()
        import emupipeline.core.config as m

        assert m.get_config() is cfg1

    def test_old_cfg_name_warns(self, config_factory):
        cfg1 = config_factory()
        import emupipeline.core.config as m

        with pytest.warns(DeprecationWarning, match="get_config"):
            assert m.cfg is cfg1

    def test_unknown_attribute_raises(self):
        import emupipeline.core.config as m

        with pytest.raises(AttributeError):
            _ = m.nao_existe

    def test_reset_loads_again_lazily(self, config_factory):
        cfg1 = config_factory()
        import emupipeline.core.config as m

        m.reset_config()
        cfg2 = m.get_config()  # read the database again
        assert cfg2 is not cfg1
        assert cfg2.get("global", "threads") == 2

    def test_reload_replaces_but_keeps_old_object_intact(self, config_factory, tmp_project):
        from emupipeline.core import settings

        cfg1 = config_factory({"global": {"threads": 3}})
        import emupipeline.core.config as m

        data = settings.current().data
        data["global"]["threads"] = 5
        settings.save(data, source="panel")
        cfg2 = m.reload_config()
        assert cfg2.get("global", "threads") == 5
        assert cfg1.get("global", "threads") == 3  # a user who had the old one sees no change
        assert m.get_config() is cfg2

    def test_app_config_pickles(self, config_factory):
        import pickle  # noqa: S403 — it only checks the transfer between processes

        cfg = config_factory()
        clone = pickle.loads(pickle.dumps(cfg))  # noqa: S301 — data made here
        assert clone.get("global", "threads") == 2
        assert (clone.origin, clone.revision) == (cfg.origin, cfg.revision)


class TestLegacyFile:
    """The old config.yaml is imported one time and then ignored (EVS-WO-006)."""

    @staticmethod
    def _empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        db = tmp_path / "empty" / "settings.db"
        monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(db))
        return db

    def _yaml(self, config_factory, where: Path) -> Path:
        path = _as_file(config_factory({"global": {"threads": 3}}))
        where.mkdir(parents=True, exist_ok=True)
        target = where / "config.yaml"
        target.write_bytes(path.read_bytes())
        return target

    def test_cwd_config_is_not_imported_by_itself(self, config_factory, tmp_path, monkeypatch):
        """
        A config.yaml in the current folder (example: a downloaded pack of ROMs) does not become the
        configuration without a request: it could point tools.<id>.path to any program. Only
        `emupipeline config import` (or EMUPIPELINE_CONFIG) imports.
        """
        import emupipeline.core.config as m
        from emupipeline.core import settings

        legacy = self._yaml(config_factory, tmp_path / "proj")
        self._empty(tmp_path, monkeypatch)
        monkeypatch.delenv("EMUPIPELINE_CONFIG", raising=False)
        monkeypatch.chdir(legacy.parent)
        with pytest.raises(m.NotConfigured, match="config import config.yaml"):
            m.load_config()
        assert settings.current() is None

    def test_env_variable_points_to_the_old_file(self, config_factory, tmp_path, monkeypatch):
        import emupipeline.core.config as m

        legacy = self._yaml(config_factory, tmp_path / "alt")
        self._empty(tmp_path, monkeypatch)
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(legacy))
        assert m.load_config().get("global", "threads") == 3

    def test_env_variable_to_a_missing_file(self, tmp_path, monkeypatch):
        import emupipeline.core.config as m

        self._empty(tmp_path, monkeypatch)
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(tmp_path / "nonexistent.yaml"))
        with pytest.raises(FileNotFoundError, match="EMUPIPELINE_CONFIG"):
            m.load_config()

    def test_stale_variable_does_not_block_a_configured_database(
        self, config_factory, tmp_path, monkeypatch
    ):
        """Old EMUPIPELINE_CONFIG, for a file that went away: the database is used, without an
        error."""
        import emupipeline.core.config as m

        config_factory({"global": {"threads": 3}})
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(tmp_path / "gone.yaml"))
        assert m.load_config().get("global", "threads") == 3

    def test_nothing_configured(self, tmp_path, monkeypatch):
        import emupipeline.core.config as m

        empty = self._empty(tmp_path, monkeypatch)
        monkeypatch.chdir(tmp_path)
        with pytest.raises(m.NotConfigured, match="Settings"):
            m.load_config()
        assert not empty.exists()

    def test_ignored_file_is_a_warning_in_the_log(self, config_factory, tmp_path, monkeypatch):
        import emupipeline.core.config as m

        legacy = self._yaml(config_factory, tmp_path / "proj")
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(legacy))
        m.reset_config()
        warned: list[str] = []
        import logging

        monkeypatch.setattr(
            logging.Logger, "warning", lambda self, msg, *a, **k: warned.append(msg)
        )
        m.get_config()
        assert len(warned) == 1 and "ignored" in warned[0]


class TestSchemaVersion:
    def _write(self, config_factory, version: object) -> Path:
        path = _as_file(config_factory())
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if version is None:
            raw.pop("schema_version", None)
        else:
            raw["schema_version"] = version
        path.write_text(yaml.dump(raw), encoding="utf-8")
        return path

    def test_missing_version_is_migrated_in_memory(self, config_factory):
        import emupipeline.core.config as m

        path = self._write(config_factory, None)
        before = path.read_text(encoding="utf-8")
        loaded = m.load_config(path)
        assert loaded.notes and "version 0" in loaded.notes[0]
        assert path.read_text(encoding="utf-8") == before  # the file does not change

    def test_current_version_has_no_notes(self, config_factory):
        import emupipeline.core.config as m

        path = self._write(config_factory, m.SCHEMA_VERSION)
        assert m.load_config(path).notes == ()

    def test_newer_version_refused(self, config_factory):
        import emupipeline.core.config as m

        path = self._write(config_factory, m.SCHEMA_VERSION + 1)
        with pytest.raises(SystemExit, match="newer version"):
            m.load_config(path)

    @pytest.mark.parametrize("bad", [-1, "one"])
    def test_invalid_version_refused(self, config_factory, bad: object):
        import emupipeline.core.config as m

        path = self._write(config_factory, bad)
        with pytest.raises(SystemExit, match="schema_version is not valid"):
            m.load_config(path)

    def test_refusal_names_the_field(self, config_factory):
        import emupipeline.core.config as m

        path = self._write(config_factory, m.SCHEMA_VERSION + 1)
        with pytest.raises(m.ConfigError) as info:
            m.load_config(path)
        assert [e.field for e in info.value.errors] == ["schema_version"]


class TestConfigSchemaValidation:
    def test_invalid_crf_type_raises(self, config_factory, tmp_project, monkeypatch):
        """crf must be an integer — a string must fail at the start."""
        import emupipeline.core.config as m

        config = {
            "global": {"base_dir": str(tmp_project), "threads": 2},
            "paths": {
                "dat_file": str(tmp_project / "dats" / "test.dat"),
                "input_roms": str(tmp_project / "source" / "roms"),
                "input_imgs": str(tmp_project / "source" / "images"),
                "output_roms": str(tmp_project / "output" / "roms"),
                "output_imgs": str(tmp_project / "output" / "images"),
                "output_xml": str(tmp_project / "output" / "gamelist.xml"),
                "output_dats": str(tmp_project / "output" / "dats"),
                "output_reports": str(tmp_project / "output" / "reports"),
                "output_logs": str(tmp_project / "output" / "logs"),
            },
            "videos": {"crf": "twenty_eight"},  # INCORRECT
        }
        cfg_path = tmp_project / "bad_config.yaml"
        cfg_path.write_text(yaml.dump(config), encoding="utf-8")

        with pytest.raises(SystemExit, match="crf"):
            m.load_config(cfg_path)

    def test_invalid_fuzzy_threshold_raises(self, tmp_project, monkeypatch):
        import emupipeline.core.config as m

        config = {
            "global": {"base_dir": str(tmp_project), "threads": 2},
            "paths": {
                "dat_file": str(tmp_project / "dats" / "test.dat"),
                "input_roms": str(tmp_project / "source" / "roms"),
                "input_imgs": str(tmp_project / "source" / "images"),
                "output_roms": str(tmp_project / "output" / "roms"),
                "output_imgs": str(tmp_project / "output" / "images"),
                "output_xml": str(tmp_project / "output" / "gamelist.xml"),
                "output_dats": str(tmp_project / "output" / "dats"),
                "output_reports": str(tmp_project / "output" / "reports"),
                "output_logs": str(tmp_project / "output" / "logs"),
            },
            "images": {"fuzzy_threshold": 1.5},  # INCORRECT: > 1.0
        }
        cfg_path = tmp_project / "bad_config2.yaml"
        cfg_path.write_text(yaml.dump(config), encoding="utf-8")

        with pytest.raises(SystemExit, match="fuzzy_threshold"):
            m.load_config(cfg_path)


class TestToolsSection:
    """Path of a program in one place only: tools.<id>.path (EVS-WO-003 T3)."""

    def _v1(self, config_factory, **sections) -> Path:
        path = _as_file(config_factory())
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        raw["schema_version"] = 1
        raw.pop("tools", None)
        for section, values in sections.items():
            raw.setdefault(section, {}).update(values)
        path.write_text(yaml.dump(raw), encoding="utf-8")
        return path

    def test_old_binary_keys_move_to_tools(self, config_factory):
        import emupipeline.core.config as m

        path = self._v1(
            config_factory,
            compress={"chdman_bin": "/opt/mame/chdman", "dolphin_bin": "DolphinTool"},
            paths={"bin_waifu2x": "/opt/w/waifu2x-ncnn-vulkan"},
        )
        loaded = m.load_config(path)
        tools = loaded.schema.tools
        assert tools["chdman"].path == "/opt/mame/chdman"
        # 1→2 moves to tools.waifu2x; 2→3 removes it (the upscaler is now upscayl).
        assert "waifu2x" not in tools
        assert any("tools.waifu2x removed" in n for n in loaded.notes)
        assert "dolphin-tool" not in tools  # default value: nothing to move
        assert any("compress.chdman_bin → tools.chdman.path" in n for n in loaded.notes)
        assert not hasattr(loaded.schema.compress, "chdman_bin")

    def test_old_bare_name_is_kept_as_a_name(self, config_factory):
        import emupipeline.core.config as m

        path = self._v1(config_factory, compress={"chdman_bin": "chdman-mame"})
        assert m.load_config(path).schema.tools["chdman"].path == "chdman-mame"

    def test_old_and_new_key_together_refused(self, config_factory):
        import emupipeline.core.config as m

        path = self._v1(config_factory, compress={"chdman_bin": "/a/chdman"})
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        raw["tools"] = {"chdman": {"path": "/b/chdman"}}
        path.write_text(yaml.dump(raw), encoding="utf-8")
        with pytest.raises(SystemExit, match=r"compress\.chdman_bin.*tools\.chdman\.path"):
            m.load_config(path)

    def test_unknown_tool_refused(self, config_factory):
        with pytest.raises(SystemExit, match="ffmpgg"):
            config_factory({"tools": {"ffmpgg": {"path": "/x"}}})

    def test_old_key_in_current_schema_refused(self, config_factory):
        with pytest.raises(SystemExit, match="chdman_bin"):
            config_factory({"compress": {"chdman_bin": "/a/chdman"}})


class TestUpscaleSchema3:
    """One upscaler only: `upscale.model` in the place of `upscale.engine` (EVS-WO-003 T6)."""

    def _v2(self, config_factory, upscale: dict, tools: dict | None = None) -> Path:
        path = _as_file(config_factory())
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        raw["schema_version"] = 2
        raw["upscale"] = upscale
        if tools is not None:
            raw["tools"] = tools
        path.write_text(yaml.dump(raw), encoding="utf-8")
        return path

    @pytest.mark.parametrize(
        ("engine", "scale", "model"),
        [
            ("waifu2x", 2, "realesrgan-x4plus-anime"),
            ("realesrgan", 2, "realesr-animevideov3-x2"),  # the model that it used
            ("realesrgan", 4, "realesr-animevideov3-x4"),
            (None, 2, "realesrgan-x4plus"),
        ],
    )
    def test_engine_becomes_model(self, config_factory, engine, scale, model):
        import emupipeline.core.config as m

        path = self._v2(config_factory, {"engine": engine, "scale": scale})
        loaded = m.load_config(path)
        assert loaded.schema.upscale.model == model
        assert not hasattr(loaded.schema.upscale, "engine")

    def test_workers_become_threads_and_dead_keys_go(self, config_factory):
        import emupipeline.core.config as m

        path = self._v2(
            config_factory,
            {"engine": "waifu2x", "workers": 3, "noise": "0.5", "recursive": True},
            tools={"waifu2x": {"path": "/opt/w/waifu2x-ncnn-vulkan"}},
        )
        loaded = m.load_config(path)
        assert loaded.schema.upscale.threads == "1:3:1"
        assert "waifu2x" not in loaded.schema.tools
        notes = " ".join(loaded.notes)
        assert "upscale.engine" in notes and "tools.waifu2x" in notes

    def test_old_upscale_keys_in_schema_3_refused(self, config_factory):
        with pytest.raises(SystemExit, match="engine"):
            config_factory({"upscale": {"engine": "waifu2x"}})

    @pytest.mark.parametrize(
        ("key", "value"),
        [("scale", 5), ("tile", 16), ("gpu_id", "0;rm"), ("threads", "1:x:2"), ("model", "../x")],
    )
    def test_invalid_values_refused(self, config_factory, key, value):
        with pytest.raises(SystemExit, match=key):
            config_factory({"upscale": {key: value}})


class TestUpscaleSchema4:
    """Sharpness of the upscale only with a preset: upscale.post_preset (EVS-WO-003 T10)."""

    def _v3(self, config_factory, upscale: dict) -> Path:
        path = _as_file(config_factory())
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        raw["schema_version"] = 3
        raw["upscale"] = upscale
        path.write_text(yaml.dump(raw), encoding="utf-8")
        return path

    @pytest.mark.parametrize(
        ("old", "preset", "custom"),
        [
            ({"post_process": True}, "sharpen_upscaled", None),
            ({"post_process": True, "unsharp": "0x1.0+1.0+0.02"}, "sharpen_upscaled", None),
            ({"post_process": False, "unsharp": "0x2+1"}, None, None),
            (
                {"post_process": True, "unsharp": "0x1.5+0.7+0.01"},
                "upscale_unsharp",
                "0x1.5+0.7+0.01",
            ),
        ],
    )
    def test_unsharp_becomes_a_preset(self, config_factory, old, preset, custom):
        import emupipeline.core.config as m
        from emupipeline.core.presets import parse

        loaded = m.load_config(self._v3(config_factory, old))
        assert loaded.schema.upscale.post_preset == preset
        if custom:
            spec = loaded.schema.imaging.presets["upscale_unsharp"]
            assert parse(spec).args() == ["-unsharp", custom]

    def test_old_keys_refused_in_schema_4(self, config_factory):
        with pytest.raises(SystemExit, match="post_process"):
            config_factory({"upscale": {"post_process": True}})


class TestOneFolderPerMedia:
    """Schema 5: one folder for each type of media (EVS-WO-005 T1)."""

    def _v4(self, config_factory, tmp_path: Path, **sections) -> Path:
        path = _as_file(config_factory())
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        raw["schema_version"] = 4
        for key in ("images", "images_inbox", "videos"):
            raw["paths"].pop(key, None)
        raw["paths"].update(
            {
                "input_imgs": str(tmp_path / "inbox"),
                "output_imgs": str(tmp_path / "media"),
                "videos_dir": str(tmp_path / "videos"),
                "upscale_input": str(tmp_path / "media" / "psp"),
                "upscale_output": str(tmp_path / "media_up"),
            }
        )
        for section, values in sections.items():
            raw.setdefault(section, {}).update(values)
        path.write_text(yaml.dump(raw), encoding="utf-8")
        return path

    def test_paths_are_merged(self, config_factory, tmp_path):
        import emupipeline.core.config as m

        loaded = m.load_config(self._v4(config_factory, tmp_path))
        p = loaded.schema.paths
        assert (p.images, p.images_inbox, p.videos) == (
            tmp_path / "media", tmp_path / "inbox", tmp_path / "videos"
        )  # fmt: skip
        notes = " ".join(loaded.notes)
        for old in ("paths.output_imgs → paths.images", "paths.input_imgs → paths.images_inbox",
                    "paths.videos_dir → paths.videos", "paths.upscale_input",
                    "paths.upscale_output"):  # fmt: skip
            assert old in notes, old

    def test_same_inbox_and_library_means_no_inbox(self, config_factory, tmp_path):
        import emupipeline.core.config as m

        path = self._v4(config_factory, tmp_path)
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        raw["paths"]["input_imgs"] = raw["paths"]["output_imgs"]
        path.write_text(yaml.dump(raw), encoding="utf-8")
        assert m.load_config(path).schema.paths.images_inbox is None

    def test_output_folders_and_delete_flags_are_dropped(self, config_factory, tmp_path):
        import emupipeline.core.config as m

        path = self._v4(
            config_factory,
            tmp_path,
            imaging={
                "apply": {"preset": "nitidez_suave", "folder": "/a", "output_dir": "/b",
                          "replace_source": True},
                "normalize": {"folder": "/c", "output_dir": "/d"},
                "triage": {"folder": "/e"},
            },
            webp={"delete_original": False},
            videos={"delete_original": False},
        )  # fmt: skip
        loaded = m.load_config(path)
        notes = " ".join(loaded.notes)
        for old in ("imaging.apply.output_dir", "imaging.normalize.output_dir",
                    "imaging.triage.folder", "webp.delete_original",
                    "videos.delete_original"):  # fmt: skip
            assert old in notes, old

    @pytest.mark.parametrize(
        ("section", "values", "message"),
        [
            (
                "paths",
                {"output_imgs": "/x"},
                ("paths.output_imgs does not exist now; use paths.images"),
            ),
            ("paths", {"upscale_input": "/x"}, "paths.upscale_input does not exist now"),
            (
                "imaging",
                {"apply": {"output_dir": "/x"}},
                "imaging.apply.output_dir does not exist now",
            ),
            ("videos", {"delete_original": True}, "videos.delete_original does not exist now"),
        ],
    )
    def test_old_key_in_a_v5_config_is_refused(self, config_factory, section, values, message):
        with pytest.raises(SystemExit, match=message):
            config_factory({section: values})


class TestDescriptions:
    """The Settings screen explains each field from the schema itself (EVS-WO-006 T4)."""

    def test_no_internal_reference_reaches_the_screen(self) -> None:
        """ "(EVS-WO-005)" and "(D12)" are ours; they tell nothing to a user of the program."""
        import json
        import re

        from emupipeline.core.config_schema import ConfigSchema

        text = json.dumps(ConfigSchema.model_json_schema(by_alias=True), ensure_ascii=False)
        assert re.findall(r"EVS-WO-\d+|\(D\d+\)", text) == []

    def test_every_field_has_a_readable_name(self) -> None:
        """`crf`, `smart_skip`: the screen shows a name; the key is next to it."""
        from emupipeline.core.config_labels import LABELS, labelled_schema

        def fields(spec: dict[str, Any], prefix: str = "") -> dict[str, str | None]:
            found: dict[str, str | None] = {}
            for key, prop in spec.get("properties", {}).items():
                ref = prop.get("$ref")
                if ref:
                    found |= fields(schema["$defs"][ref.rsplit("/", 1)[1]], f"{prefix}{key}.")
                else:
                    found[prefix + key] = prop.get("label")
            return found

        schema = labelled_schema()
        shown = fields(schema)
        assert [k for k, label in shown.items() if not label] == []
        assert sorted(LABELS) == sorted(shown)  # none is missing, and none is left over

    def test_every_setting_does_something(self) -> None:
        """`ports.rename_plus_folders` was on the screen and no step read it."""
        import re

        import emupipeline
        from emupipeline.core.config_labels import LABELS

        root = Path(emupipeline.__file__).parent
        schema_only = {"config_schema.py", "config_labels.py", "config.py"}
        code = "\n".join(
            p.read_text(encoding="utf-8")
            for p in root.rglob("*.py")
            if p.name not in schema_only or p.parent.name != "core"
        )
        words = set(re.findall(r"\w+", code))
        assert [key for key in LABELS if key.rsplit(".", 1)[-1] not in words] == []

    def test_threads_follow_the_machine(self) -> None:
        from unittest.mock import patch

        from emupipeline.core.config_schema import GlobalConfig

        for cores, threads in ((1, 1), (6, 6), (16, 8), (None, 4)):
            with patch("os.cpu_count", return_value=cores):
                assert GlobalConfig().threads == threads

    def test_every_field_and_section_has_a_description(self) -> None:
        from emupipeline.core.config_schema import ConfigSchema

        schema = ConfigSchema.model_json_schema(by_alias=True)
        missing = []
        for name, model in [("(root)", schema), *schema["$defs"].items()]:
            if not model.get("description") and name != "(root)":
                missing.append(name)
            for prop, spec in model.get("properties", {}).items():
                if not spec.get("description"):
                    missing.append(f"{name}.{prop}")
        assert missing == []


class TestRefusalInPlainWords:
    """The refusal is shown on the screen and in the terminal in plain words (EVS-WO-006 T4)."""

    @pytest.mark.parametrize(
        ("section", "values", "field", "message"),
        [
            ("videos", {"crf": 99}, "videos.crf", "51 or less"),
            ("videos", {"crf": -1}, "videos.crf", "0 or more"),
            ("videos", {"crf": "alto"}, "videos.crf", "integer"),
            ("images", {"fuzzy_threshold": "x"}, "images.fuzzy_threshold", "number"),
            ("videos", {"codec": "vp9"}, "videos.codec", "libx265, libx264"),
            ("scan", {"deep": True}, "scan.deep", "unknown key"),
            ("videos", {"smart_skip": "maybe"}, "videos.smart_skip", "true or false"),
        ],
    )
    def test_message(self, config_factory, section, values, field, message) -> None:
        import emupipeline.core.config as m

        with pytest.raises(m.ConfigError) as info:
            config_factory({section: values})
        (error,) = info.value.errors
        assert error.field == field
        assert message in error.message

    @pytest.mark.parametrize("paths", [None, {}, {"images": "/srv/photos"}])
    def test_only_what_the_user_needs_has_to_be_filled(self, tmp_path, paths) -> None:
        """A user who only wants to enlarge covers does not fill in the DAT, ROMs, and output
        folders."""
        import emupipeline.core.config as m

        raw = {"schema_version": m.SCHEMA_VERSION, "global": {"base_dir": str(tmp_path)}}
        if paths is not None:
            raw["paths"] = paths
        schema, saved, _ = m.parse(raw, "test")
        assert schema.paths.images == Path((paths or {}).get("images", tmp_path / "media"))
        assert schema.paths.input_roms == tmp_path / "roms"
        assert schema.paths.dat_file == tmp_path / "dats" / "arcade.dat"
        assert schema.paths.output_xml == tmp_path / "output" / "gamelist.xml"
        assert schema.paths.output_logs == tmp_path / "output" / "logs"
        assert schema.paths.videos is None  # an optional one is still off
        assert saved.get("paths") == paths  # only what the person wrote is kept


class TestBreakerStepOverrides:
    """safety.breaker.steps: only known step ids, only the keys of the breaker, in the limits."""

    @pytest.mark.parametrize(
        ("steps", "field", "message"),
        [
            ({"does_not_exist": {"min_errors": 2}}, "safety.breaker.steps", "does_not_exist"),
            (
                {"optimize_videos": {"max_consecutive": 2}},
                "safety.breaker.steps.optimize_videos.max_consecutive",
                "unknown key",
            ),
            (
                {"optimize_videos": {"max_consecutive_errors": "many"}},
                "safety.breaker.steps.optimize_videos.max_consecutive_errors",
                "integer",
            ),
            (
                {"optimize_videos": {"max_consecutive_errors": 0}},
                "safety.breaker.steps.optimize_videos.max_consecutive_errors",
                "1 or more",
            ),
            (
                {"optimize_videos": {"min_errors": 0}},
                "safety.breaker.steps.optimize_videos.min_errors",
                "1 or more",
            ),
            (
                {"optimize_videos": {"max_error_ratio": 0}},
                "safety.breaker.steps.optimize_videos.max_error_ratio",
                "more than 0",
            ),
            (
                {"optimize_videos": {"max_error_ratio": 1.5}},
                "safety.breaker.steps.optimize_videos.max_error_ratio",
                "1.0 or less",
            ),
            (
                {"optimize_videos": {"enabled": "maybe"}},
                "safety.breaker.steps.optimize_videos.enabled",
                "true or false",
            ),
            ({"optimize_videos": 5}, "safety.breaker.steps.optimize_videos", "dictionary"),
        ],
    )
    def test_refused_field_by_field(self, config_factory, steps, field, message) -> None:
        import emupipeline.core.config as m

        with pytest.raises(m.ConfigError) as info:
            config_factory({"safety": {"breaker": {"steps": steps}}})
        (error,) = info.value.errors
        assert error.field == field
        assert message in error.message

    def test_unknown_step_lists_the_known_ones(self, config_factory) -> None:
        import emupipeline.core.config as m

        with pytest.raises(m.ConfigError) as info:
            config_factory({"safety": {"breaker": {"steps": {"x": {}}}}})
        assert "optimize_videos" in info.value.errors[0].message

    def test_ids_come_from_the_registry(self, config_factory, monkeypatch) -> None:
        from emupipeline.core import registry

        monkeypatch.setitem(registry._REGISTRY, "plugin_step", object)  # type: ignore[arg-type]  # — a plugin
        cfg = config_factory({"safety": {"breaker": {"steps": {"plugin_step": {"min_errors": 4}}}}})
        assert cfg.schema.safety.breaker.steps["plugin_step"].min_errors == 4

    def test_partial_override_keeps_the_rest_unset(self, config_factory) -> None:
        cfg = config_factory(
            {"safety": {"breaker": {"steps": {"optimize_videos": {"max_error_ratio": 0.5}}}}}
        )
        override = cfg.schema.safety.breaker.steps["optimize_videos"]
        assert override.max_error_ratio == 0.5
        assert override.max_consecutive_errors is None and override.enabled is None


@pytest.fixture
def client_with_dead_key(config_factory):
    """/api/settings of a database with a last version that has a key that the schema does not know."""
    import json
    import sqlite3

    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from emupipeline.core import settings
    from emupipeline.web.server import create_app

    config_factory()
    data = settings.current().data
    data["videos"] = {"crff": 23}
    with closing(sqlite3.connect(settings.settings_path())) as conn, conn:
        conn.execute(
            "INSERT INTO revision (saved_at, source, data, notes) VALUES ('x', 'test', ?, '[]')",
            (json.dumps(data),),
        )
    with TestClient(create_app()) as c:
        return c.get("/api/settings").json()


class TestUnknownKeys:
    """A key with a typing error is refused in each section (failure report, item 1)."""

    @pytest.mark.parametrize(
        ("section", "key", "hint"),
        [
            ("videos", "crff", "crf"),
            ("videos", "codecc", "codec"),
            ("roms", "blaklist", "blacklist"),
            ("webp", "qualitty", "quality"),
            ("upscale", "modell", "model"),
            ("safety", "breaked", "breaker"),
            ("images", "mod", "mode"),
        ],
    )
    def test_typo_is_refused_with_a_suggestion(
        self, config_factory, section: str, key: str, hint: str
    ) -> None:
        import emupipeline.core.config as m

        with pytest.raises(m.ConfigError) as info:
            config_factory({section: {key: 1}})
        (error,) = info.value.errors
        assert error.field == f"{section}.{key}"
        assert error.message == f"unknown key; is it {section}.{hint}?"

    def test_unknown_section(self, config_factory) -> None:
        import emupipeline.core.config as m

        with pytest.raises(m.ConfigError) as info:
            config_factory({"vidoes": {"crf": 20}})
        (error,) = info.value.errors
        assert error.field == "vidoes" and "videos" in error.message

    def test_nested_typo(self, config_factory) -> None:
        import emupipeline.core.config as m

        with pytest.raises(m.ConfigError) as info:
            config_factory({"safety": {"breaker": {"enabld": True}}})
        (error,) = info.value.errors
        assert error.field == "safety.breaker.enabld"
        assert error.message.endswith("safety.breaker.enabled?")

    def test_nothing_close_has_no_suggestion(self, config_factory) -> None:
        import emupipeline.core.config as m

        with pytest.raises(m.ConfigError) as info:
            config_factory({"videos": {"zzzzzz": 1}})
        assert info.value.errors[0].message == "unknown key"

    def test_free_maps_keep_accepting_any_key(self, config_factory) -> None:
        cfg = config_factory(
            {
                "catalog": {"system_aliases": {"PS1 games": "psx"}},
                "ports": {"windows_environment": {"ANY": "1"}},
                "safety": {
                    "breaker": {"steps": {"optimize_videos": {"max_consecutive_errors": 5}}}
                },
            }
        )
        assert cfg.schema.catalog.system_aliases == {"PS1 games": "psx"}

    def test_old_saved_version_with_a_dead_key_is_reported_not_lost(self, client_with_dead_key):
        data = client_with_dead_key
        assert data["error"] and data["error"][0]["field"] == "videos.crff"
        assert data["values"]["videos"]["crff"] == 23  # what is saved is still visible


class TestPickerKinds:
    """The screen selects a file or a folder as the schema tells (folder selector, WO-006 T4)."""

    def _fields(self) -> dict[str, dict]:
        from emupipeline.core.config_schema import ConfigSchema

        schema = ConfigSchema.model_json_schema(by_alias=True)
        found = {}
        for section, spec in schema["properties"].items():
            ref = spec.get("$ref")
            model = schema["$defs"][ref.split("/")[-1]] if ref else spec
            for key, prop in model.get("properties", {}).items():
                inner = next((p for p in prop.get("anyOf", []) if p.get("type") != "null"), prop)
                found[f"{section}.{key}"] = {
                    **inner,
                    **{k: v for k, v in prop.items() if k == "kind"},
                }
        return found

    def test_files_are_marked_as_files(self) -> None:
        fields = self._fields()
        files = {
            k for k, v in fields.items() if v.get("format") == "path" and v.get("kind") == "file"
        }
        assert files == {
            "paths.dat_file",
            "paths.catver_ini",
            "paths.catalog_db",
            "paths.output_xml",
        }

    def test_every_other_path_is_a_folder(self) -> None:
        fields = self._fields()
        folders = {
            k for k, v in fields.items() if v.get("format") == "path" and v.get("kind") != "file"
        }
        assert folders == {
            "global.base_dir", "paths.input_roms", "paths.output_roms", "paths.images",
            "paths.images_inbox", "paths.videos", "paths.output_dats", "paths.output_reports",
            "paths.output_logs", "paths.dats_dir", "upscale.models_dir", "ports.source_dir", "ports.output_dir",
            "compare.source_a", "compare.source_b", "compress.output_dir",
        }  # fmt: skip


class TestParseRobustness:
    """An input with an incorrect format becomes a ConfigError field by field, never a traceback."""

    @pytest.mark.parametrize(
        "raw",
        [
            {"schema_version": 5, "global": 5},
            {"schema_version": 5, "paths": [1, 2]},
            {"schema_version": 5, "paths": "x"},
            {"schema_version": 3, "upscale": {"unsharp": "abc"}},
            {"schema_version": 3, "upscale": {"unsharp": "5"}},
        ],
    )
    def test_wrong_types_are_refused_field_by_field(self, raw):
        from emupipeline.core.config import parse
        from emupipeline.core.config_schema import ConfigError

        with pytest.raises(ConfigError):
            parse(raw, "test")

    def test_base_dir_with_a_variable_is_expanded_before_relative_paths(
        self, tmp_path, monkeypatch
    ):
        from emupipeline.core.config import parse

        base = tmp_path / "base"
        monkeypatch.setenv("EMUBASE_TEST", str(base))
        monkeypatch.chdir(tmp_path)
        raw = {
            "schema_version": 5,
            "global": {"base_dir": "$EMUBASE_TEST"},
            "paths": {
                "dat_file": "dats/a.dat",
                "input_roms": "roms",
                "output_roms": "out/roms",
                "images": "media",
                "output_xml": "out/gamelist.xml",
                "output_dats": "out/dats",
                "output_reports": "out/reports",
                "output_logs": "out/logs",
            },
        }
        schema, _data, _notes = parse(raw, "test")
        assert Path(schema.paths.images) == base.resolve() / "media"


class TestFilterRegions:
    """roms.filter_regions became arguments of igir: "USA,--output,/" passed."""

    @pytest.mark.parametrize(
        "bad",
        [
            "USA,--threads,1,clean,--output,/",
            "USA,-x",
            "U",  # 1 letter
            "WORLDS",  # 6 letters
            "US1",
            "USA EUR",
            "",
            " , ",
        ],
    )
    def test_refused(self, config_factory, bad: str) -> None:
        import emupipeline.core.config as m

        with pytest.raises(m.ConfigError) as info:
            config_factory({"roms": {"filter_regions": bad}})
        (error,) = info.value.errors
        assert error.field == "roms.filter_regions"
        assert error.message == (
            "regions with a comma between them, each with 2 to 5 letters (example: "
            "WORLD,USA,EUR,JPN)"
        )

    @pytest.mark.parametrize(
        ("given", "kept"),
        [
            ("WORLD,USA", "WORLD,USA"),
            ("WORLD, usa,", "WORLD,USA"),
            (" bra ,Eur ", "BRA,EUR"),
            ("EU", "EU"),
            ("WORLD,BRA,USA,EUR,JPN", "WORLD,BRA,USA,EUR,JPN"),
            ("ASIAX", "ASIAX"),
            ("USA,,EUR", "USA,EUR"),
        ],
    )
    def test_accepted_and_normalized(self, config_factory, given: str, kept: str) -> None:
        cfg = config_factory({"roms": {"filter_regions": given}})
        assert cfg.get("roms", "filter_regions") == kept

    def test_default_is_valid(self) -> None:
        from emupipeline.core.config_schema import RomsConfig

        assert RomsConfig().filter_regions == "WORLD,USA"


class TestSubfoldersMigration:
    """v5 → v6: roms.organize_subfolders on did nothing; now it would make folders."""

    @pytest.mark.parametrize(("old", "told"), [(True, True), (False, False), (None, False)])
    def test_it_starts_off(self, old, told):
        from emupipeline.core.config import _migrate_5_to_6

        raw = {"schema_version": 5, "roms": {} if old is None else {"organize_subfolders": old}}
        note = _migrate_5_to_6(raw)
        assert raw == {"schema_version": 6, "roms": {}}
        assert ("roms.organize_subfolders is now off" in note) is told

    def test_without_the_section(self):
        from emupipeline.core.config import _migrate_5_to_6

        assert _migrate_5_to_6({"schema_version": 5}) == ""

    def test_default_is_off(self, config_factory):
        assert config_factory().schema.roms.organize_subfolders is False


class TestSchema8:
    """v7 → v8 (D36): a user with an organized library keeps the same division."""

    @pytest.mark.parametrize(
        ("images", "mode"),
        [(None, "subfolders"), ({}, "subfolders"), ({"organization_mode": "flat"}, "flat")],
    )
    def test_the_layout_does_not_change_alone(self, tmp_path, images, mode) -> None:
        import emupipeline.core.config as m

        raw = {"schema_version": 7, "global": {"base_dir": str(tmp_path)}}
        if images is not None:
            raw["images"] = images
        schema, saved, _ = m.parse(raw, "test")
        assert schema.images.organization_mode == mode
        assert saved["images"]["organization_mode"] == mode

    def test_a_setting_that_did_nothing_is_gone(self, tmp_path) -> None:
        import emupipeline.core.config as m

        old = {"schema_version": 7, "ports": {"rename_plus_folders": True, "windows_runner": "w"}}
        _, saved, _ = m.parse(old | {"global": {"base_dir": str(tmp_path)}}, "test")
        assert saved["ports"] == {"windows_runner": "w"}

    def test_new_configuration_follows_es_de(self, tmp_path) -> None:
        import emupipeline.core.config as m

        raw = {"schema_version": m.SCHEMA_VERSION, "global": {"base_dir": str(tmp_path)}}
        schema, _, _ = m.parse(raw, "test")
        assert schema.images.organization_mode == "es-de"
        assert schema.images.media_folder == "arcade/covers"

    @pytest.mark.parametrize("bad", ["../outside", "/abs", "a/../b", "", " ", "a//b", ".hidden/x"])
    def test_media_folder_stays_inside_the_pictures(self, tmp_path, bad) -> None:
        import emupipeline.core.config as m

        with pytest.raises(m.ConfigError) as info:
            m.parse({"schema_version": m.SCHEMA_VERSION, "images": {"media_folder": bad}}, "t")
        assert [e.field for e in info.value.errors] == ["images.media_folder"]


class TestTriageLimitsInSchema9:
    """v8 → v9: the sharpness is measured in a different way; an old limit is not valid now."""

    @pytest.mark.parametrize(
        ("limits", "told"),
        [
            ({"blur_sharpness": 0.01, "blank_stddev": 0.03}, "blur_sharpness"),
            ({"blur_sharpness": 0.005, "pixel_art_min_sharpness": 0.05}, ""),
            ({"pixel_art_min_sharpness": 0.1}, "pixel_art_min_sharpness"),
        ],
    )
    def test_old_limits_leave(self, tmp_path, limits, told):
        import emupipeline.core.config as m

        raw = {"schema_version": 8, "global": {"base_dir": str(tmp_path)},
               "imaging": {"triage": limits}}  # fmt: skip
        schema, migrated, notes = m.parse(raw, "t")
        assert schema.imaging.triage.blur_detail == 0.45
        left = {k: v for k, v in limits.items() if k == "blank_stddev"}
        assert migrated["imaging"]["triage"] == left
        said = " ".join(notes)
        assert ("blur_detail" in said) is bool(told) and told in said

    def test_a_config_without_the_section(self, tmp_path):
        import emupipeline.core.config as m

        raw = {"schema_version": 8, "global": {"base_dir": str(tmp_path)}}
        assert m.parse(raw, "t")[1]["schema_version"] == 10


class TestEnglishPresetNamesInSchema10:
    """v9 → v10 (D41): the presets have English names, and the configuration follows."""

    @staticmethod
    def _old() -> dict[str, Any]:
        return {
            "schema_version": 9,
            "imaging": {
                "apply": {"preset": "capa_desbotada"},
                "normalize": {"profiles": {"covers": "normalizar_capa", "marquees": "logo"}},
            },
            "upscale": {"post_preset": "nitidez_upscale"},
        }

    def test_each_use_gets_the_new_name(self) -> None:
        from emupipeline.core.config import _migrate_9_to_10

        raw = self._old()
        note = _migrate_9_to_10(raw)
        assert raw == {
            "schema_version": 10,
            "imaging": {
                "apply": {"preset": "faded_cover"},
                "normalize": {"profiles": {"covers": "normalize_cover", "marquees": "logo"}},
            },
            "upscale": {"post_preset": "sharpen_upscaled"},
        }
        assert note == (
            "presets have new names: capa_desbotada → faded_cover, "
            "nitidez_upscale → sharpen_upscaled, normalizar_capa → normalize_cover"
        )

    def test_a_preset_of_the_user_with_an_old_name_stays(self) -> None:
        from emupipeline.core.config import _migrate_9_to_10

        raw = self._old()
        raw["imaging"]["presets"] = {"capa_desbotada": ["strip"]}
        _migrate_9_to_10(raw)
        assert raw["imaging"]["apply"]["preset"] == "capa_desbotada"
        assert raw["upscale"]["post_preset"] == "sharpen_upscaled"

    def test_nothing_to_change(self) -> None:
        from emupipeline.core.config import _migrate_9_to_10

        raw: dict[str, Any] = {"upscale": {"post_preset": None}}
        assert _migrate_9_to_10(raw) == "" and raw["upscale"] == {"post_preset": None}

    def test_each_new_name_is_a_preset_of_the_program(self) -> None:
        from emupipeline.core.presets import BUILTIN, RENAMED

        assert set(RENAMED.values()) <= set(BUILTIN) and not set(RENAMED) & set(BUILTIN)


class TestRemovedInSchema7:
    """v6 → v7 (D34): what went out of the program goes out of the config, and the note tells the
    change."""

    @staticmethod
    def _migrate(raw):
        from emupipeline.core.config import _migrate_6_to_7

        note = _migrate_6_to_7(raw)
        assert raw.pop("schema_version") == 7
        return raw, note

    def test_permanent_deletion_is_off_and_told(self):
        raw, note = self._migrate({"safety": {"delete_mode": "permanent", "breaker": {}}})
        assert raw == {"safety": {"breaker": {}}}
        assert "safety.delete_mode" in note and "emupipeline trash purge" in note

    def test_the_old_default_says_nothing(self):
        raw, note = self._migrate({"safety": {"delete_mode": "trash"}})
        assert raw == {"safety": {}} and note == ""

    @pytest.mark.parametrize("on", [True, False])
    def test_the_copy_of_compare(self, on):
        raw, note = self._migrate(
            {"compare": {"source_a": "/a", "copy_common": on, "output_dir": "common"}}
        )
        assert raw == {"compare": {"source_a": "/a"}}
        assert ("the folder common stays as it is" in note) is on

    def test_the_breaker_of_the_kpi_step(self):
        steps = {"kpi_report": {"enabled": False}, "dat_split": {"enabled": False}}
        raw, _ = self._migrate({"safety": {"breaker": {"steps": steps}}})
        assert raw["safety"]["breaker"]["steps"] == {"dat_split": {"enabled": False}}

    @pytest.mark.parametrize(("device", "told"), [("deck", True), ("tv", False)])
    def test_the_device(self, device, told):
        raw, note = self._migrate(
            {
                "imaging": {
                    "normalize": {"device": device, "profiles": {"covers": "normalizar_capa"}},
                    "apply": {"preset": f"normalizar_tela_{device}"},
                },
                "upscale": {"post_preset": "normalizar_capa_tv"},
            }
        )
        assert raw["imaging"]["normalize"] == {"profiles": {"covers": "normalizar_capa"}}
        assert raw["imaging"]["apply"] == {"preset": "normalizar_tela"}
        assert raw["upscale"] == {"post_preset": "normalizar_capa"}
        assert ("1920x1080" in note) is told

    def test_your_own_variant_goes_on_being_used(self):
        presets = {"cover_tv": ["strip"], "cover_deck": ["srgb"], "logo": ["strip"]}
        raw, _ = self._migrate(
            {
                "imaging": {
                    "presets": presets,
                    "normalize": {
                        "device": "tv", "profiles": {"covers": "cover", "marquees": "logo"},
                    },
                }
            }
        )  # fmt: skip
        assert raw["imaging"]["normalize"]["profiles"] == {"covers": "cover_tv", "marquees": "logo"}

    def test_nothing_to_change(self):
        assert self._migrate({}) == ({}, "")

    @pytest.mark.parametrize(
        ("values", "message"),
        [
            ({"safety": {"delete_mode": "permanent"}}, "safety.delete_mode does not exist now"),
            ({"compare": {"copy_common": True}}, "compare.copy_common does not exist now"),
            ({"imaging": {"normalize": {"device": "tv"}}}, "device does not exist now"),
        ],
    )
    def test_a_new_config_with_them_is_refused_with_the_reason(
        self, config_factory, values, message
    ):
        with pytest.raises(SystemExit, match=message):
            config_factory(values)
