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
        assert tools["waifu2x"].path == "/opt/w/waifu2x-ncnn-vulkan"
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
