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
        loader = cfg_module.load_config()
        assert loader.get("paths", "videos_dir") is not None
        assert loader.notes == ()  # o exemplo já está na versão atual do formato


class TestRefusalMessage:
    """A recusa diz qual chave, qual caminho e por quê (mutantes de T15 sobreviviam)."""

    @staticmethod
    def _refusal(call: object) -> UnsafePathError:
        with pytest.raises(UnsafePathError) as info:
            call()  # type: ignore[operator]  # — recebe um lambda
        return info.value

    def test_root(self) -> None:
        err = self._refusal(lambda: ensure_not_root(Path("/"), key="paths.x"))
        assert (err.key, err.value, err.reason) == (
            "paths.x",
            "/",
            "é a raiz do sistema de arquivos",
        )
        assert str(err) == "paths.x = '/': é a raiz do sistema de arquivos"

    def test_home(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        err = self._refusal(lambda: ensure_not_root(tmp_path, key="paths.y"))
        assert (err.key, err.value, err.reason) == ("paths.y", str(tmp_path),
                                                    "é a sua pasta home inteira")  # fmt: skip

    def test_base_itself(self, tmp_path: Path) -> None:
        err = self._refusal(lambda: ensure_within(tmp_path, tmp_path, key="paths.z"))
        assert (err.key, err.value) == ("paths.z", str(tmp_path))
        assert err.reason == f"é a própria pasta base ({tmp_path.resolve()})"

    def test_outside_base(self, tmp_path: Path) -> None:
        base, other = tmp_path / "base", tmp_path / "fora"
        base.mkdir()
        other.mkdir()
        err = self._refusal(lambda: ensure_within(base, other, key="paths.w"))
        assert (err.key, err.value) == ("paths.w", str(other))
        assert err.reason == (
            f"fica fora da pasta base ({base.resolve()}); o step apaga esta pasta"
        )

    def test_default_key_is_caminho(self, tmp_path: Path) -> None:
        assert self._refusal(lambda: ensure_not_root(Path("/"))).key == "caminho"
        assert self._refusal(lambda: ensure_within(tmp_path, tmp_path)).key == "caminho"


class TestEmptyPath:
    """Caminho vazio no config virava a pasta atual (achado no T16)."""

    @pytest.mark.parametrize(
        "override",
        [
            {"imaging": {"triage": {"folder": ""}}},
            {"imaging": {"apply": {"folder": "  "}}},
            {"paths": {"output_imgs": ""}},
        ],
    )
    def test_empty_path_is_refused(self, config_factory, override: dict) -> None:
        with pytest.raises(SystemExit, match="caminho vazio"):
            config_factory(override)

    def test_null_means_the_default(self, config_factory) -> None:
        cfg = config_factory({"imaging": {"triage": {"folder": None}}})
        assert cfg.schema.imaging.triage.folder is None


class TestWalkFiles:
    """core.paths.walk_files: o varredor único das pastas do usuário (EVS-WO-004 T0)."""

    def _tree(self, root: Path) -> None:
        for rel in ("a.png", "sub/b.png", "sub/.oculto.png", ".emupipeline-original/r1/c.png",
                    "sub/.git/d.png"):  # fmt: skip
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(b"x")

    def test_skips_hidden_names_below_the_root(self, tmp_path: Path) -> None:
        from emupipeline.core.paths import walk_files

        self._tree(tmp_path)
        assert [p.relative_to(tmp_path).as_posix() for p in walk_files(tmp_path)] == [
            "a.png",
            "sub/b.png",
        ]

    def test_root_inside_a_hidden_folder_is_walked(self, tmp_path: Path) -> None:
        """Ex.: ~/.var/app/… (Flatpak): o caminho da raiz não conta."""
        from emupipeline.core.paths import walk_files

        root = tmp_path / ".var" / "roms"
        self._tree(root)
        assert len(list(walk_files(root))) == 2

    def test_not_recursive(self, tmp_path: Path) -> None:
        from emupipeline.core.paths import walk_files

        self._tree(tmp_path)
        assert [p.name for p in walk_files(tmp_path, recursive=False)] == ["a.png"]

    def test_symlinked_folder_is_not_followed(self, tmp_path: Path) -> None:
        from emupipeline.core.paths import walk_files

        self._tree(tmp_path / "real")
        (tmp_path / "root").mkdir()
        (tmp_path / "root" / "link").symlink_to(tmp_path / "real", target_is_directory=True)
        assert list(walk_files(tmp_path / "root")) == []

    def test_missing_root_gives_nothing(self, tmp_path: Path) -> None:
        from emupipeline.core.paths import walk_files

        assert list(walk_files(tmp_path / "nao_existe")) == []


class TestSeparateOutput:
    """Saída que contém a entrada: o step ignoraria toda imagem (EVS-WO-004, achado do dono)."""

    @pytest.mark.parametrize("rel", ["", ".."])
    def test_output_containing_the_input(self, tmp_path: Path, rel: str) -> None:
        from emupipeline.core.paths import output_problem

        src = tmp_path / "media" / "covers"
        src.mkdir(parents=True)
        out = (src / rel).resolve()
        assert output_problem(src, out, key="paths.upscale_output") == (
            f"paths.upscale_output ({out}) contém a pasta de entrada ({src}): toda imagem "
            "seria tratada como saída e ignorada. Use uma pasta separada, ex.: "
            f"{src.parent / (src.name + '_saida')}"
        )

    @pytest.mark.parametrize("out", ["covers/upscaled", "outra"])
    def test_separate_or_inside_is_fine(self, tmp_path: Path, out: str) -> None:
        from emupipeline.core.paths import output_problem

        src = tmp_path / "covers"
        src.mkdir()
        assert output_problem(src, tmp_path / out, key="k") is None


class TestWalkDepth:
    """scan.max_depth (EVS-WO-005 T0): 0 = só a pasta, 1 = subpastas diretas…"""

    def _tree(self, root: Path) -> None:
        for rel in ("a.png", "psx/b.png", "psx/covers/c.png", "psx/covers/x/d.png"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(b"x")

    @pytest.mark.parametrize(
        ("depth", "names"),
        [(0, ["a.png"]), (1, ["a.png", "b.png"]), (2, ["a.png", "b.png", "c.png"]),
         (None, ["a.png", "b.png", "c.png", "d.png"])],
    )  # fmt: skip
    def test_max_depth(self, tmp_path: Path, depth: int | None, names: list[str]) -> None:
        from emupipeline.core.paths import walk_files

        self._tree(tmp_path)
        assert [p.name for p in walk_files(tmp_path, max_depth=depth)] == names

    def test_not_recursive_ignores_depth(self, tmp_path: Path) -> None:
        from emupipeline.core.paths import walk_files

        self._tree(tmp_path)
        assert [p.name for p in walk_files(tmp_path, recursive=False, max_depth=5)] == ["a.png"]
