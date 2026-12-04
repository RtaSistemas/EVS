"""
Testes unitários para load_config/get_config e config_schema.

Prioridade P0.
Meta de cobertura: 85%
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml


class TestConfigLoader:
    def test_loads_valid_config(self, config_factory, tmp_project):
        cfg = config_factory()
        assert cfg.get("global", "threads") == 2

    def test_base_dir_is_path(self, config_factory, tmp_project):
        cfg = config_factory()
        assert isinstance(cfg.base_dir, Path)
        assert cfg.base_dir == tmp_project

    def test_path_points_to_loaded_file(self, config_factory, tmp_project):
        cfg = config_factory()
        assert cfg.path.is_absolute()
        assert cfg.path.name == "config.yaml"
        assert cfg.path.is_file()

    def test_paths_are_absolute(self, config_factory):
        cfg = config_factory()
        dat = cfg.get("paths", "dat_file")
        assert Path(str(dat)).is_absolute()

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
        cfg2 = m.get_config()  # relê via EMUPIPELINE_CONFIG
        assert cfg2 is not cfg1
        assert cfg2.get("global", "threads") == 2

    def test_reload_replaces_but_keeps_old_object_intact(self, config_factory, tmp_project):
        cfg1 = config_factory({"global": {"threads": 3}})
        import emupipeline.core.config as m

        path = cfg1.path
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        raw["global"]["threads"] = 5
        path.write_text(yaml.dump(raw), encoding="utf-8")
        cfg2 = m.reload_config()
        assert cfg2.get("global", "threads") == 5
        assert cfg1.get("global", "threads") == 3  # quem já tinha o antigo não muda
        assert m.get_config() is cfg2

    def test_app_config_pickles(self, config_factory):
        import pickle  # noqa: S403 — só confere que atravessa processos

        cfg = config_factory()
        clone = pickle.loads(pickle.dumps(cfg))  # noqa: S301 — dado gerado aqui mesmo
        assert clone.get("global", "threads") == 2
        assert clone.path == cfg.path

    def test_cwd_config_found(self, tmp_project, monkeypatch, config_factory):
        cfg = config_factory()
        import emupipeline.core.config as m

        monkeypatch.delenv("EMUPIPELINE_CONFIG")
        monkeypatch.chdir(cfg.path.parent)
        assert m.find_config_path() == Path.cwd() / "config.yaml"

    def test_no_config_anywhere(self, tmp_path, monkeypatch):
        import emupipeline.core.config as m

        monkeypatch.delenv("EMUPIPELINE_CONFIG", raising=False)
        monkeypatch.chdir(tmp_path)
        with pytest.raises(FileNotFoundError, match="EMUPIPELINE_CONFIG"):
            m.find_config_path()


class TestSchemaVersion:
    def _write(self, config_factory, version: object) -> Path:
        cfg = config_factory()
        raw = yaml.safe_load(cfg.path.read_text(encoding="utf-8"))
        if version is None:
            raw.pop("schema_version", None)
        else:
            raw["schema_version"] = version
        cfg.path.write_text(yaml.dump(raw), encoding="utf-8")
        return cfg.path

    def test_missing_version_is_migrated_in_memory(self, config_factory):
        import emupipeline.core.config as m

        path = self._write(config_factory, None)
        before = path.read_text(encoding="utf-8")
        loaded = m.load_config(path)
        assert loaded.notes and "versão 0" in loaded.notes[0]
        assert path.read_text(encoding="utf-8") == before  # o arquivo não muda

    def test_current_version_has_no_notes(self, config_factory):
        import emupipeline.core.config as m

        path = self._write(config_factory, m.SCHEMA_VERSION)
        assert m.load_config(path).notes == ()

    def test_newer_version_refused(self, config_factory):
        import emupipeline.core.config as m

        path = self._write(config_factory, m.SCHEMA_VERSION + 1)
        with pytest.raises(SystemExit, match="versão mais nova"):
            m.load_config(path)

    @pytest.mark.parametrize("bad", [-1, "um"])
    def test_invalid_version_refused(self, config_factory, bad: object):
        import emupipeline.core.config as m

        path = self._write(config_factory, bad)
        with pytest.raises(SystemExit, match="schema_version inválida"):
            m.load_config(path)

    def test_process_config_keeps_migration_notes(self, config_factory):
        import emupipeline.core.config as m

        path = self._write(config_factory, None)
        m.reset_config()
        assert path == m.get_config().path
        assert m.get_config().notes


class TestConfigLookup:
    def test_env_variable_config_path(self, tmp_project, monkeypatch):
        config_data = {
            "global": {"base_dir": str(tmp_project), "threads": 3},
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
        }
        cfg_path = tmp_project / "alt_config.yaml"
        cfg_path.write_text(yaml.dump(config_data), encoding="utf-8")
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(cfg_path))

        import emupipeline.core.config as m

        cfg = m.load_config()
        assert cfg.get("global", "threads") == 3

    def test_missing_config_raises(self, monkeypatch, tmp_path):
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(tmp_path / "nonexistent.yaml"))
        import emupipeline.core.config as m

        with pytest.raises(FileNotFoundError):
            m.load_config()


class TestConfigSchemaValidation:
    def test_invalid_crf_type_raises(self, config_factory, tmp_project, monkeypatch):
        """crf deve ser inteiro — string deve falhar na inicialização."""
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
            "videos": {"crf": "twenty_eight"},  # INVÁLIDO
        }
        cfg_path = tmp_project / "bad_config.yaml"
        cfg_path.write_text(yaml.dump(config), encoding="utf-8")
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(cfg_path))

        with pytest.raises(SystemExit):
            m.load_config()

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
            "images": {"fuzzy_threshold": 1.5},  # INVÁLIDO: > 1.0
        }
        cfg_path = tmp_project / "bad_config2.yaml"
        cfg_path.write_text(yaml.dump(config), encoding="utf-8")
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(cfg_path))

        with pytest.raises(SystemExit):
            m.load_config()


class TestToolsSection:
    """Caminho de programa num lugar só: tools.<id>.path (EVS-WO-003 T3)."""

    def _v1(self, config_factory, **sections) -> Path:
        cfg = config_factory()
        raw = yaml.safe_load(cfg.path.read_text(encoding="utf-8"))
        raw["schema_version"] = 1
        raw.pop("tools", None)
        for section, values in sections.items():
            raw.setdefault(section, {}).update(values)
        cfg.path.write_text(yaml.dump(raw), encoding="utf-8")
        return cfg.path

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
        # 1→2 move para tools.waifu2x; 2→3 remove (o upscaler agora é o upscayl).
        assert "waifu2x" not in tools
        assert any("tools.waifu2x removido" in n for n in loaded.notes)
        assert "dolphin-tool" not in tools  # valor padrão: nada a mover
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
    """Um upscaler só: `upscale.model` no lugar de `upscale.engine` (EVS-WO-003 T6)."""

    def _v2(self, config_factory, upscale: dict, tools: dict | None = None) -> Path:
        cfg = config_factory()
        raw = yaml.safe_load(cfg.path.read_text(encoding="utf-8"))
        raw["schema_version"] = 2
        raw["upscale"] = upscale
        if tools is not None:
            raw["tools"] = tools
        cfg.path.write_text(yaml.dump(raw), encoding="utf-8")
        return cfg.path

    @pytest.mark.parametrize(
        ("engine", "scale", "model"),
        [
            ("waifu2x", 2, "realesrgan-x4plus-anime"),
            ("realesrgan", 2, "realesr-animevideov3-x2"),  # o modelo que ele usava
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
    """Nitidez do upscale só por preset: upscale.post_preset (EVS-WO-003 T10)."""

    def _v3(self, config_factory, upscale: dict) -> Path:
        cfg = config_factory()
        raw = yaml.safe_load(cfg.path.read_text(encoding="utf-8"))
        raw["schema_version"] = 3
        raw["upscale"] = upscale
        cfg.path.write_text(yaml.dump(raw), encoding="utf-8")
        return cfg.path

    @pytest.mark.parametrize(
        ("old", "preset", "custom"),
        [
            ({"post_process": True}, "nitidez_upscale", None),
            ({"post_process": True, "unsharp": "0x1.0+1.0+0.02"}, "nitidez_upscale", None),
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
    """Schema 5: uma pasta por mídia (EVS-WO-005 T1)."""

    def _v4(self, config_factory, tmp_path: Path, **sections) -> Path:
        cfg = config_factory()
        raw = yaml.safe_load(cfg.path.read_text(encoding="utf-8"))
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
        cfg.path.write_text(yaml.dump(raw), encoding="utf-8")
        return cfg.path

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
                "normalize": {"device": "tv", "folder": "/c", "output_dir": "/d"},
                "triage": {"folder": "/e"},
            },
            webp={"delete_original": False},
            videos={"delete_original": False},
        )  # fmt: skip
        loaded = m.load_config(path)
        assert loaded.schema.imaging.normalize.device == "tv"
        notes = " ".join(loaded.notes)
        for old in ("imaging.apply.output_dir", "imaging.normalize.output_dir",
                    "imaging.triage.folder", "webp.delete_original",
                    "videos.delete_original"):  # fmt: skip
            assert old in notes, old

    @pytest.mark.parametrize(
        ("section", "values", "message"),
        [
            ("paths", {"output_imgs": "/x"}, "paths.output_imgs não existe mais; use paths.images"),
            ("paths", {"upscale_input": "/x"}, "paths.upscale_input não existe mais"),
            (
                "imaging",
                {"apply": {"output_dir": "/x"}},
                "imaging.apply.output_dir não existe mais",
            ),
            ("videos", {"delete_original": True}, "videos.delete_original não existe mais"),
        ],
    )
    def test_old_key_in_a_v5_config_is_refused(self, config_factory, section, values, message):
        with pytest.raises(SystemExit, match=message):
            config_factory({section: values})
