"""Testes de core/paths.py e da validação de caminhos no config (WO-001 T1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from emupipeline.core.paths import (
    UnsafePathError,
    ensure_not_root,
    ensure_within,
    resolve_user_path,
)


class TestResolveUserPath:
    def test_relative_joins_base(self, tmp_path: Path) -> None:
        assert resolve_user_path(tmp_path, "out/x") == (tmp_path / "out" / "x").resolve()

    def test_tilde_expands(self, tmp_path: Path) -> None:
        assert resolve_user_path(tmp_path, "~") == Path.home().resolve()

    def test_symlink_is_resolved(self, tmp_path: Path) -> None:
        real = tmp_path / "real"
        real.mkdir()
        (tmp_path / "link").symlink_to(real)
        assert resolve_user_path(tmp_path, "link") == real.resolve()


class TestGuards:
    def test_root_and_home_are_refused(self) -> None:
        with pytest.raises(UnsafePathError):
            ensure_not_root(Path("/"))
        with pytest.raises(UnsafePathError):
            ensure_not_root(Path.home())

    def test_within(self, tmp_path: Path) -> None:
        inner = tmp_path / "a" / "b"
        assert ensure_within(tmp_path, inner) == inner.resolve()
        for bad in (tmp_path, tmp_path.parent, Path("/tmp/elsewhere-x")):  # noqa: S108 — caminho usado só como texto; nunca é criado
            with pytest.raises(UnsafePathError):
                ensure_within(tmp_path, bad)

    def test_symlink_to_outside_is_refused(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        base.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (base / "out").symlink_to(outside)
        with pytest.raises(UnsafePathError, match="fora da pasta base"):
            ensure_within(base, base / "out")


# ---------------------------------------------------------------------------
# Validação ao carregar o config
# ---------------------------------------------------------------------------


@pytest.fixture
def sentinel(tmp_project: Path) -> Path:
    """Arquivo ao lado do base_dir que nenhum caso recusado pode tocar."""
    s = tmp_project.parent / "SENTINELA.txt"
    s.write_text("não me apague", encoding="utf-8")
    return s


class TestConfigValidation:
    @pytest.mark.parametrize("bad", [".", "..", "/", "~", "/tmp/fora-do-base", "../irmao"])  # noqa: S108 — caminho usado só como texto; nunca é criado
    def test_compare_output_dir_refused(self, config_factory, sentinel, bad: str) -> None:
        with pytest.raises(SystemExit, match="compare.output_dir"):
            config_factory({"compare": {"output_dir": bad}})
        assert sentinel.read_text(encoding="utf-8") == "não me apague"

    def test_compare_output_dir_symlink_outside_refused(
        self, config_factory, tmp_project: Path, sentinel
    ) -> None:
        outside = tmp_project.parent / "fora"
        outside.mkdir()
        (tmp_project / "link").symlink_to(outside)
        with pytest.raises(SystemExit, match="compare.output_dir"):
            config_factory({"compare": {"output_dir": "link"}})
        assert sentinel.exists()

    def test_valid_subfolder_loads(self, config_factory) -> None:
        cfg = config_factory({"compare": {"output_dir": "output/common_files"}})
        assert cfg.get("compare", "output_dir") == "output/common_files"

    def test_input_outside_base_is_allowed(self, config_factory, tmp_path_factory) -> None:
        """Vídeos ou ROMs fora do base_dir continuam válidos (E18)."""
        outside = tmp_path_factory.mktemp("hd-externo")
        cfg = config_factory({"paths": {"videos_dir": str(outside)}})
        assert cfg.get("paths", "videos_dir") == outside.resolve()

    @pytest.mark.parametrize("bad", ["/", "~"])
    def test_input_root_or_home_refused(self, config_factory, bad: str) -> None:
        with pytest.raises(SystemExit, match="paths.videos_dir"):
            config_factory({"paths": {"videos_dir": bad}})

    def test_example_config_loads(self, monkeypatch, tmp_path: Path) -> None:
        """O config.yaml.example (com videos_dir fora do base_dir) carrega."""
        from emupipeline.core import config as cfg_module

        example = Path(__file__).resolve().parents[2] / "config.yaml.example"
        monkeypatch.setenv("EMUPIPELINE_CONFIG", str(example))
        monkeypatch.setattr(cfg_module.ConfigLoader, "_instance", None)
        loader = cfg_module.ConfigLoader()
        assert loader.get("paths", "videos_dir") is not None
        monkeypatch.setattr(cfg_module.ConfigLoader, "_instance", None)
