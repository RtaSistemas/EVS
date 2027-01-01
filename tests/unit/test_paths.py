"""Tests of core/paths.py and of the validation of paths in the config (WO-001 T1)."""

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
        for bad in (tmp_path, tmp_path.parent, Path("/tmp/elsewhere-x")):  # noqa: S108 — path used only as text; it is never made
            with pytest.raises(UnsafePathError):
                ensure_within(tmp_path, bad)

    def test_symlink_to_outside_is_refused(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        base.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (base / "out").symlink_to(outside)
        with pytest.raises(UnsafePathError, match="not in the base folder"):
            ensure_within(base, base / "out")


# ---------------------------------------------------------------------------
# Validation at the load of the config
# ---------------------------------------------------------------------------


@pytest.fixture
def sentinel(tmp_project: Path) -> Path:
    """File next to the base_dir that no refused case can change."""
    s = tmp_project.parent / "SENTINEL.txt"
    s.write_text("do not delete me", encoding="utf-8")
    return s


class TestConfigValidation:
    def test_input_outside_base_is_allowed(self, config_factory, tmp_path_factory) -> None:
        """Videos or ROMs outside the base_dir are still valid (E18)."""
        outside = tmp_path_factory.mktemp("external-disk")
        cfg = config_factory({"paths": {"videos": str(outside)}})
        assert cfg.get("paths", "videos") == outside.resolve()

    @pytest.mark.parametrize("bad", ["/", "~"])
    def test_input_root_or_home_refused(self, config_factory, bad: str) -> None:
        with pytest.raises(SystemExit, match="paths.videos"):
            config_factory({"paths": {"videos": bad}})


class TestMasterDatOutsideOutputDats:
    """The master DAT is not in the folder that the step dat_split writes again (paths.output_dats)."""

    @pytest.mark.parametrize("where", ["output/dats/master.dat", "output/dats/sub/master.dat"])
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
                f"is in paths.output_dats ({out}); “Split DAT” writes that folder again",
            )
        ]

    def test_master_dat_beside_output_dats_loads(self, config_factory, tmp_project: Path) -> None:
        cfg = config_factory({"paths": {"dat_file": "output/dats.dat"}})
        assert Path(cfg.get("paths", "dat_file")).name == "dats.dat"


class TestRefusalMessage:
    """The refusal tells the key, the path, and the reason (mutants of T15 survived)."""

    @staticmethod
    def _refusal(call: object) -> UnsafePathError:
        with pytest.raises(UnsafePathError) as info:
            call()  # type: ignore[operator]  # — it gets a lambda
        return info.value

    def test_root(self) -> None:
        err = self._refusal(lambda: ensure_not_root(Path("/"), key="paths.x"))
        assert (err.key, err.value, err.reason) == (
            "paths.x",
            "/",
            "is the root of the file system",
        )
        assert str(err) == "paths.x = '/': is the root of the file system"
        inside = self._refusal(lambda: ensure_within(Path("/srv"), Path("/"), key="paths.y"))
        assert inside.key == "paths.y"

    def test_home(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        err = self._refusal(lambda: ensure_not_root(tmp_path, key="paths.y"))
        assert (err.key, err.value, err.reason) == ("paths.y", str(tmp_path),
                                                    "is your full home folder")  # fmt: skip

    def test_base_itself(self, tmp_path: Path) -> None:
        err = self._refusal(lambda: ensure_within(tmp_path, tmp_path, key="paths.z"))
        assert (err.key, err.value) == ("paths.z", str(tmp_path))
        assert err.reason == f"is the base folder ({tmp_path.resolve()})"

    def test_outside_base(self, tmp_path: Path) -> None:
        base, other = tmp_path / "base", tmp_path / "outside"
        base.mkdir()
        other.mkdir()
        err = self._refusal(lambda: ensure_within(base, other, key="paths.w"))
        assert (err.key, err.value) == ("paths.w", str(other))
        assert err.reason == (
            f"is not in the base folder ({base.resolve()}); the step deletes this folder"
        )

    def test_default_key_is_caminho(self, tmp_path: Path) -> None:
        assert self._refusal(lambda: ensure_not_root(Path("/"))).key == "path"
        assert self._refusal(lambda: ensure_within(tmp_path, tmp_path)).key == "path"


class TestEmptyPath:
    """An empty path in the config became the current folder (found in T16)."""

    @pytest.mark.parametrize(
        "override",
        [
            {"paths": {"images_inbox": ""}},
            {"upscale": {"models_dir": "  "}},
            {"paths": {"images": ""}},
        ],
    )
    def test_empty_path_is_refused(self, config_factory, override: dict) -> None:
        with pytest.raises(SystemExit, match="empty path"):
            config_factory(override)

    def test_null_means_the_default(self, config_factory) -> None:
        cfg = config_factory({"paths": {"images_inbox": None}})
        assert cfg.schema.paths.images_inbox is None


class TestWalkFiles:
    """core.paths.walk_files: the only scanner of the folders of the user (EVS-WO-004 T0)."""

    def _tree(self, root: Path) -> None:
        for rel in ("a.png", "sub/b.png", "sub/.hidden.png", ".emupipeline-original/r1/c.png",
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
        """Example: ~/.var/app/… (Flatpak): the path of the root does not count."""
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

        assert list(walk_files(tmp_path / "does_not_exist")) == []


class TestWalkEverything:
    """walk_files(include_hidden=, include_links=): check a full folder (pack)."""

    def _tree(self, root: Path, outside: Path) -> None:
        for rel in ("a.png", "sub/.hidden.png", ".h/c.png"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(b"x")
        outside.mkdir()
        (outside / "f").write_bytes(b"y")
        (root / "to_file").symlink_to(outside / "f")
        (root / "to_dir").symlink_to(outside, target_is_directory=True)
        (root / "broken").symlink_to(outside / "does_not_exist")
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
            "sub/.hidden.png",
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
            "sub/.hidden.png",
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
    """scan.max_depth (EVS-WO-005 T0): 0 = only the folder, 1 = direct subfolders…"""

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
    """walk_files(on_skip=): the caller can tell which folders were left out."""

    def _skipped(self, root: Path, **kw: Any) -> list[str]:
        from emupipeline.core.paths import walk_files

        out: list[Path] = []
        list(walk_files(root, on_skip=out.append, **kw))
        return [p.relative_to(root).as_posix() for p in out]

    def test_hidden_and_linked_folders(self, tmp_path: Path) -> None:
        root = tmp_path / "r"
        (root / "a" / ".h" / "x").mkdir(parents=True)
        (tmp_path / "outside").mkdir()
        (root / "link").symlink_to(tmp_path / "outside", target_is_directory=True)
        assert self._skipped(root) == ["link", "a/.h"]
        assert self._skipped(root, include_hidden=True) == ["link"]

    def test_folders_below_the_depth(self, tmp_path: Path) -> None:
        (tmp_path / "a" / "b" / "c").mkdir(parents=True)
        assert self._skipped(tmp_path, max_depth=1) == ["a/b"]
        assert self._skipped(tmp_path, recursive=False) == ["a"]
        assert self._skipped(tmp_path) == []


class TestWalkUnreadable:
    def test_a_folder_that_cannot_be_read_is_told(self, tmp_path: Path, monkeypatch: Any) -> None:
        """Before: a folder without permission went out of the scan, without a warning."""
        import os

        from emupipeline.core.paths import walk_files

        (tmp_path / "ok").mkdir()
        (tmp_path / "ok" / "a").write_bytes(b"x")
        (tmp_path / "locked").mkdir()
        real = os.scandir

        def scandir(path: Any) -> Any:
            if Path(path).name == "locked":
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)

        monkeypatch.setattr(os, "scandir", scandir)
        skipped: list[Path] = []
        assert [p.name for p in walk_files(tmp_path, on_skip=skipped.append)] == ["a"]
        assert skipped == [tmp_path / "locked"]
        assert [p.name for p in walk_files(tmp_path)] == ["a"]  # without on_skip: continue
