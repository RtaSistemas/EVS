"""Testes de core/paths.py e da validação de caminhos no config (WO-001 T1)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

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
        cfg = config_factory({"paths": {"videos": str(outside)}})
        assert cfg.get("paths", "videos") == outside.resolve()

    @pytest.mark.parametrize("bad", ["/", "~"])
    def test_input_root_or_home_refused(self, config_factory, bad: str) -> None:
        with pytest.raises(SystemExit, match="paths.videos"):
            config_factory({"paths": {"videos": bad}})


class TestCompareOutputOverlap:
    """compare.output_dir é apagada e recriada: nunca sobre uma pasta de dados do usuário."""

    @staticmethod
    def _errors(config_factory, overrides: dict) -> list[tuple[str, str]]:
        from emupipeline.core.config_schema import ConfigError

        compare = {"copy_common": True, **overrides.get("compare", {})}
        with pytest.raises(ConfigError) as info:
            config_factory({**overrides, "compare": compare})
        return [(e.field, e.message) for e in info.value.errors]

    def test_without_copying_the_folder_is_not_checked(
        self, config_factory, tmp_project: Path
    ) -> None:
        """
        copy_common desligado: o step não apaga nem cria a pasta, então ela não conflita.

        Antes: output_dir (sempre preenchido) contra paths.output_roms=<base>/output
        recusava o config inteiro, e todo comando saía com 2 (até trash restore).
        """
        cfg = config_factory(
            {
                "paths": {"output_roms": str(tmp_project / "output")},
                "compare": {"copy_common": False},
            }
        )
        assert cfg.get("compare", "copy_common") is False

    def test_copying_into_the_library_is_still_refused(
        self, config_factory, tmp_project: Path
    ) -> None:
        errors = self._errors(
            config_factory, {"paths": {"output_roms": str(tmp_project / "output")}}
        )
        assert [m.split(" (")[0] for _, m in errors] == ["fica dentro de paths.output_roms"]

    @pytest.mark.parametrize(
        ("out", "key", "how"),
        [
            ("output/images", "paths.images", "é a mesma pasta que"),
            ("output", "paths.images", "contém"),
            ("output/images/sub", "paths.images", "fica dentro de"),
            ("output/roms", "paths.output_roms", "é a mesma pasta que"),
            ("source/roms/x", "paths.input_roms", "fica dentro de"),
            ("source/videos", "paths.videos", "é a mesma pasta que"),
            ("source/images", "paths.images_inbox", "é a mesma pasta que"),
            ("ports", "ports.source_dir", "é a mesma pasta que"),
        ],
    )
    def test_library_folders_are_refused(
        self, config_factory, tmp_project: Path, out: str, key: str, how: str
    ) -> None:
        errors = self._errors(config_factory, {"compare": {"output_dir": out}})
        fields = {f for f, _ in errors}
        assert fields == {"compare.output_dir"}
        assert any(key in m and m.startswith(how) for _, m in errors), errors

    def test_compare_sources_and_compress_output_are_refused(
        self, config_factory, tmp_project: Path
    ) -> None:
        a, b, c = (tmp_project / n for n in ("a", "b", "c"))
        errors = self._errors(
            config_factory,
            {
                "compare": {"source_a": str(a), "source_b": str(b), "output_dir": "."},
            },
        )
        assert errors[0][0] == "compare.output_dir"
        errors = self._errors(
            config_factory,
            {"compare": {"source_a": str(a), "source_b": str(b / "x"), "output_dir": "b"}},
        )
        assert [m.split(" (")[0] for _, m in errors] == ["contém compare.source_b"]
        errors = self._errors(
            config_factory,
            {
                "compare": {"source_a": str(a / "in"), "output_dir": "a"},
                "compress": {"output_dir": str(c)},
            },
        )
        assert [m.split(" (")[0] for _, m in errors] == ["contém compare.source_a"]
        errors = self._errors(
            config_factory, {"compare": {"output_dir": "c/x"}, "compress": {"output_dir": "c"}}
        )
        assert [m.split(" (")[0] for _, m in errors] == ["fica dentro de compress.output_dir"]

    def test_every_conflict_is_one_field_error(self, config_factory, tmp_project: Path) -> None:
        errors = self._errors(
            config_factory,
            {"compare": {"source_a": str(tmp_project / "output" / "a"), "output_dir": "output"}},
        )
        keys = sorted(m.split(" (")[0] for _, m in errors)
        assert keys == [
            "contém compare.source_a",
            "contém paths.images",
            "contém paths.output_roms",
            "contém ports.output_dir",
        ]

    def test_message_names_the_folder(self, config_factory, tmp_project: Path) -> None:
        (field, msg), *_ = self._errors(config_factory, {"compare": {"output_dir": "output/roms"}})
        roms = (tmp_project / "output" / "roms").resolve()
        assert msg == (
            f"é a mesma pasta que paths.output_roms ({roms}); o step apaga e recria esta pasta"
        )

    def test_sibling_folders_load(self, config_factory, tmp_project: Path) -> None:
        cfg = config_factory(
            {
                "compare": {
                    "source_a": str(tmp_project / "output" / "images"),
                    "source_b": str(tmp_project / "source" / "images"),
                    "output_dir": "output/images_common",
                },
                "compress": {"output_dir": "output/chd"},
            }
        )
        assert cfg.get("compare", "output_dir") == "output/images_common"


class TestMasterDatOutsideOutputDats:
    """O DAT mestre não mora na pasta que o step 1 regrava (paths.output_dats)."""

    @pytest.mark.parametrize("where", ["output/dats/mestre.dat", "output/dats/sub/mestre.dat"])
    def test_master_dat_inside_output_dats_is_refused(
        self, config_factory, tmp_project: Path, where: str
    ) -> None:
        from emupipeline.core.config_schema import ConfigError

        with pytest.raises(ConfigError) as info:
            config_factory({"paths": {"dat_file": where}})
        out = (tmp_project / "output" / "dats").resolve()
        assert [(e.field, e.message) for e in info.value.errors] == [
            (
                "paths.dat_file",
                f"fica dentro de paths.output_dats ({out}); o step 1 regrava essa pasta",
            )
        ]

    def test_master_dat_beside_output_dats_loads(self, config_factory, tmp_project: Path) -> None:
        cfg = config_factory({"paths": {"dat_file": "output/dats.dat"}})
        assert Path(cfg.get("paths", "dat_file")).name == "dats.dat"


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
            {"paths": {"images_inbox": ""}},
            {"upscale": {"models_dir": "  "}},
            {"paths": {"images": ""}},
        ],
    )
    def test_empty_path_is_refused(self, config_factory, override: dict) -> None:
        with pytest.raises(SystemExit, match="caminho vazio"):
            config_factory(override)

    def test_null_means_the_default(self, config_factory) -> None:
        cfg = config_factory({"paths": {"images_inbox": None}})
        assert cfg.schema.paths.images_inbox is None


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


class TestWalkEverything:
    """walk_files(include_hidden=, include_links=): conferir uma pasta inteira (pacote)."""

    def _tree(self, root: Path, outside: Path) -> None:
        for rel in ("a.png", "sub/.oculto.png", ".h/c.png"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(b"x")
        outside.mkdir()
        (outside / "f").write_bytes(b"y")
        (root / "to_file").symlink_to(outside / "f")
        (root / "to_dir").symlink_to(outside, target_is_directory=True)
        (root / "broken").symlink_to(outside / "nao_existe")
        (root / ".h" / "hidden_link").symlink_to(outside / "f")

    def _walk(self, root: Path, **kw: bool) -> list[str]:
        from emupipeline.core.paths import walk_files

        return [p.relative_to(root).as_posix() for p in walk_files(root, **kw)]

    def test_default_skips_hidden_and_yields_only_links_to_files(self, tmp_path: Path) -> None:
        self._tree(tmp_path / "r", tmp_path / "out")
        assert self._walk(tmp_path / "r") == ["a.png", "to_file"]

    def test_include_hidden(self, tmp_path: Path) -> None:
        self._tree(tmp_path / "r", tmp_path / "out")
        assert self._walk(tmp_path / "r", include_hidden=True) == [
            "a.png",
            "to_file",
            ".h/c.png",
            ".h/hidden_link",
            "sub/.oculto.png",
        ]

    def test_include_links_yields_every_link_without_following(self, tmp_path: Path) -> None:
        self._tree(tmp_path / "r", tmp_path / "out")
        assert self._walk(tmp_path / "r", include_links=True) == [
            "a.png",
            "broken",
            "to_dir",
            "to_file",
        ]

    def test_both(self, tmp_path: Path) -> None:
        self._tree(tmp_path / "r", tmp_path / "out")
        assert self._walk(tmp_path / "r", include_hidden=True, include_links=True) == [
            "a.png",
            "broken",
            "to_dir",
            "to_file",
            ".h/c.png",
            ".h/hidden_link",
            "sub/.oculto.png",
        ]

    def test_a_linked_folder_at_the_depth_limit_is_still_listed(self, tmp_path: Path) -> None:
        self._tree(tmp_path / "r", tmp_path / "out")
        assert self._walk(tmp_path / "r", recursive=False, include_links=True) == [
            "a.png",
            "broken",
            "to_dir",
            "to_file",
        ]

    def test_a_hidden_linked_folder_needs_include_hidden(self, tmp_path: Path) -> None:
        root = tmp_path / "r"
        root.mkdir()
        (root / ".d").symlink_to(tmp_path, target_is_directory=True)
        assert self._walk(root, include_links=True) == []
        assert self._walk(root, include_links=True, include_hidden=True) == [".d"]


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


class TestWalkSkipped:
    """walk_files(on_skip=): quem varre pode dizer que pastas ficaram de fora."""

    def _skipped(self, root: Path, **kw: Any) -> list[str]:
        from emupipeline.core.paths import walk_files

        out: list[Path] = []
        list(walk_files(root, on_skip=out.append, **kw))
        return [p.relative_to(root).as_posix() for p in out]

    def test_hidden_and_linked_folders(self, tmp_path: Path) -> None:
        root = tmp_path / "r"
        (root / "a" / ".h" / "x").mkdir(parents=True)
        (tmp_path / "fora").mkdir()
        (root / "link").symlink_to(tmp_path / "fora", target_is_directory=True)
        assert self._skipped(root) == ["link", "a/.h"]
        assert self._skipped(root, include_hidden=True) == ["link"]

    def test_folders_below_the_depth(self, tmp_path: Path) -> None:
        (tmp_path / "a" / "b" / "c").mkdir(parents=True)
        assert self._skipped(tmp_path, max_depth=1) == ["a/b"]
        assert self._skipped(tmp_path, recursive=False) == ["a"]
        assert self._skipped(tmp_path) == []


class TestWalkUnreadable:
    def test_a_folder_that_cannot_be_read_is_told(self, tmp_path: Path, monkeypatch: Any) -> None:
        """Antes: uma pasta sem permissão sumia da varredura, sem aviso."""
        import os

        from emupipeline.core.paths import walk_files

        (tmp_path / "ok").mkdir()
        (tmp_path / "ok" / "a").write_bytes(b"x")
        (tmp_path / "trancada").mkdir()
        real = os.scandir

        def scandir(path: Any) -> Any:
            if Path(path).name == "trancada":
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)

        monkeypatch.setattr(os, "scandir", scandir)
        skipped: list[Path] = []
        assert [p.name for p in walk_files(tmp_path, on_skip=skipped.append)] == ["a"]
        assert skipped == [tmp_path / "trancada"]
        assert [p.name for p in walk_files(tmp_path)] == ["a"]  # sem on_skip: segue
