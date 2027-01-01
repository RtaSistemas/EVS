"""Tests for emupipeline.tools.locate and emupipeline.tools.manifest."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest

from emupipeline.tools import locate as loc
from emupipeline.tools.manifest import TOOLS, get_tool, tool_for_binary

if TYPE_CHECKING:
    from pathlib import Path


def _exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _managed(root: Path, tool: str, binaries: dict[str, str], version: str = "1.0") -> None:
    for rel in binaries.values():
        _exe(root / tool / version / rel)
    (root / tool / "current").symlink_to(version)
    data = loc.read_installed(root)
    data["tools"][tool] = {"version": version, "binaries": binaries}
    (root / "installed.json").write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    r = tmp_path / "tools"
    r.mkdir()
    monkeypatch.setenv(loc.ROOTS_ENV, str(r))
    return r


class TestManifest:
    def test_ids_are_unique_and_lookups_work(self) -> None:
        ids = [t.id for t in TOOLS]
        assert len(ids) == len(set(ids))
        assert get_tool("ffmpeg").binaries[1].name == "ffprobe"
        assert tool_for_binary("ffprobe").id == "ffmpeg"
        assert tool_for_binary("DolphinTool").id == "dolphin-tool"
        assert tool_for_binary("nope") is None
        with pytest.raises(KeyError, match="Use:"):
            get_tool("nope")

    def test_installable_tools_have_https_or_known_sources(self) -> None:
        for tool in TOOLS:
            if tool.source:
                assert tool.source.kind in ("github", "npm"), tool.id
            if tool.source and tool.source.fallback_url:
                assert tool.source.fallback_url.startswith("https://")
        assert not get_tool("wine").installable

    def test_arch_words_for_arm(self) -> None:
        from emupipeline.tools import manifest

        with patch.object(manifest.platform, "machine", return_value="aarch64"):
            assert manifest._arch_words() == ("linuxarm64", "arm64", "arm64")
            assert "linuxarm64" in manifest._tools()[0].source.asset


class TestLocate:
    def test_managed_install_wins_over_path(self, root: Path) -> None:
        _managed(root, "ffmpeg", {"ffmpeg": "bin/ffmpeg", "ffprobe": "bin/ffprobe"})
        with patch("shutil.which", return_value="/usr/bin/ffmpeg"):
            found = loc.binary_path("ffmpeg")
        assert found == str(root / "ffmpeg" / "current" / "bin" / "ffmpeg")

    def test_falls_back_to_path_with_aliases(self, root: Path) -> None:
        with patch("shutil.which", side_effect=lambda n: "/usr/bin/7z" if n == "7z" else None):
            assert loc.binary_path("7zz") == "/usr/bin/7z"

    def test_unknown_binary_uses_path(self, root: Path) -> None:
        with patch("shutil.which", return_value="/bin/x"):
            assert loc.binary_path("something-else") == "/bin/x"

    def test_binary_or_name(self, root: Path) -> None:
        with patch("shutil.which", return_value=None):
            assert loc.binary_or_name("ffmpeg") == "ffmpeg"

    def test_legacy_opt_install_is_found(self, root: Path, tmp_path: Path) -> None:
        legacy = _exe(tmp_path / "opt" / "igir" / "igir")
        tool = get_tool("igir")
        fake = type(tool)(
            **{
                **{f: getattr(tool, f) for f in tool.__dataclass_fields__},
                "legacy_paths": (str(legacy),),
            }
        )
        with patch("shutil.which", return_value=None):
            found = loc.locate(fake.primary, fake)
        assert (found.path, found.origin) == (legacy, "legacy")

    def test_config_path_override(self, config_factory: Any, root: Path, tmp_path: Path) -> None:
        exe = _exe(tmp_path / "custom" / "waifu")
        config_factory({"tools": {"upscayl": {"path": str(exe)}}})
        found = loc.locate(get_tool("upscayl").primary, get_tool("upscayl"))
        assert (found.path, found.origin) == (exe, "config")

    def test_config_path_missing_is_reported_not_replaced(
        self, config_factory: Any, root: Path
    ) -> None:
        """No fallback (D13): the selected path does not exist → error, not a different program."""
        config_factory({"tools": {"upscayl": {"path": "/nonexistent/upscayl"}}})
        with patch("shutil.which", return_value="/usr/bin/upscayl-bin"):
            found = loc.locate(get_tool("upscayl").primary, get_tool("upscayl"))
        assert found.path is None
        assert found.origin == "config"
        assert "tools.upscayl.path" in found.note and "/nonexistent/upscayl" in found.note

    def test_config_name_override(self, config_factory: Any, root: Path) -> None:
        config_factory({"tools": {"chdman": {"path": "chdman-mame"}}})
        with patch(
            "shutil.which", side_effect=lambda n: f"/usr/bin/{n}" if n == "chdman-mame" else None
        ):
            assert loc.binary_path("chdman") == "/usr/bin/chdman-mame"

    def test_not_found(self, root: Path) -> None:
        with patch("shutil.which", return_value=None):
            assert loc.binary_path("maxcso") is None

    def test_broken_installed_json_is_ignored(self, root: Path) -> None:
        (root / "installed.json").write_text("{nope", encoding="utf-8")
        assert loc.read_installed(root) == {"tools": {}}
        (root / "installed.json").write_text("[]", encoding="utf-8")
        assert loc.read_installed(root) == {"tools": {}}

    def test_default_roots(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(loc.ROOTS_ENV, raising=False)
        roots = loc.managed_roots()
        assert roots == [loc.user_root(), loc.SYSTEM_ROOT]
        assert str(loc.user_bin()).endswith(".local/bin")


class TestVersionAndStatus:
    def test_read_version_and_cache(self, tmp_path: Path) -> None:
        exe = _exe(tmp_path / "ffmpeg")
        run = MagicMock(return_value=MagicMock(stdout="ffmpeg version n8.1-foo", stderr=""))
        with patch("emupipeline.core.exec.subprocess.run", run):
            assert loc.read_version(get_tool("ffmpeg"), exe) == "8.1"
            assert loc.read_version(get_tool("ffmpeg"), exe) == "8.1"
        assert run.call_count == 1

    def test_a_new_version_behind_the_same_link_is_read_again(self, tmp_path: Path) -> None:
        """npm gives the same date to all the files; `current` changes, the path does not."""
        import os

        old = _exe(tmp_path / "1.0" / "ffmpeg")
        new = _exe(tmp_path / "2.0" / "ffmpeg")
        new.write_text("#!/bin/sh\necho ok  # 2.0\n", encoding="utf-8")
        os.utime(new, ns=(old.stat().st_atime_ns, old.stat().st_mtime_ns))
        current = tmp_path / "current"
        current.symlink_to("1.0")
        out = {str(old): "ffmpeg version n7.1", str(new): "ffmpeg version n8.1"}
        run = MagicMock(
            side_effect=lambda cmd, **k: MagicMock(stdout=out[os.path.realpath(cmd[0])], stderr="")
        )
        tool = get_tool("ffmpeg")
        with patch("emupipeline.core.exec.subprocess.run", run):
            assert loc.read_version(tool, current / "ffmpeg") == "7.1"
            current.unlink()
            current.symlink_to("2.0")
            assert loc.read_version(tool, current / "ffmpeg") == "8.1"

    def test_the_same_file_rewritten_with_the_same_date_is_read_again(self, tmp_path: Path) -> None:
        import os

        exe = _exe(tmp_path / "ffmpeg")
        stamp = exe.stat().st_mtime_ns
        answers = iter(["ffmpeg version n7.1", "ffmpeg version n8.1"])
        run = MagicMock(side_effect=lambda cmd, **k: MagicMock(stdout=next(answers), stderr=""))
        tool = get_tool("ffmpeg")
        with patch("emupipeline.core.exec.subprocess.run", run):
            assert loc.read_version(tool, exe) == "7.1"
            exe.write_text("#!/bin/sh\necho ok, but larger\n", encoding="utf-8")
            os.utime(exe, ns=(stamp, stamp))
            assert loc.read_version(tool, exe) == "8.1"

    def test_read_version_failures(self, tmp_path: Path) -> None:
        assert loc.read_version(get_tool("igir"), tmp_path / "missing") is None
        exe = _exe(tmp_path / "igir")
        with patch("emupipeline.core.exec.subprocess.run", side_effect=OSError("boom")):
            assert loc.read_version(get_tool("igir"), exe) is None

    @pytest.mark.parametrize(
        ("v", "m", "ok"),
        [
            ("7.1.2-35", "7.0", True),
            ("6.9", "7.0", False),
            ("x", "1.0", True),
            ("4.0", "4.0", True),
        ],
    )
    def test_version_ge(self, v: str, m: str, ok: bool) -> None:
        assert loc.version_ge(v, m) is ok

    def test_tool_status_with_managed_version(self, root: Path) -> None:
        _managed(root, "imagemagick", {"magick": "AppRun"}, version="7.1.2-35")
        with patch.object(loc, "read_version", return_value="6.9.11"):
            st = loc.tool_status("imagemagick")
        assert st.found and st.origin == "managed" and st.managed_version == "7.1.2-35"
        assert st.version_ok is False  # 6.9 < 7.0

    def test_all_status_lists_every_tool(self, root: Path) -> None:
        # No config: no tools.<id>.path of a different test has an effect on the search.
        with (
            patch("shutil.which", return_value=None),
            patch.object(loc, "_config_value", return_value=None),
        ):
            statuses = loc.all_status(with_version=False)
        assert [s.tool.id for s in statuses] == [t.id for t in TOOLS]
        assert not any(s.found for s in statuses)


class TestInstalledDataDir:
    """Data folder of an installed tool (example: models of upscayl)."""

    def test_found_in_current_version(self, root: Path) -> None:
        _managed(root, "upscayl", {"upscayl-bin": "u/upscayl-bin"})
        models = root / "upscayl" / "current" / "models"
        models.mkdir(parents=True, exist_ok=True)
        assert loc.installed_data_dir("upscayl", "models") == models

    def test_not_installed(self, root: Path) -> None:
        assert loc.installed_data_dir("upscayl", "models") is None

    def test_installed_without_that_folder(self, root: Path) -> None:
        _managed(root, "upscayl", {"upscayl-bin": "u/upscayl-bin"})
        (root / "upscayl" / "current").mkdir(parents=True, exist_ok=True)
        assert loc.installed_data_dir("upscayl", "models") is None


class TestMissingTool:
    """The message of a missing tool: what is missing, the reason, and how to install it (D13)."""

    def test_found_tool_has_no_message(self, root: Path) -> None:
        with patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"):
            assert loc.missing_tool("ffmpeg") is None

    def test_missing_installable_tool_names_the_install_command(self, root: Path) -> None:
        with patch("shutil.which", return_value=None):
            msg = loc.missing_tool("imagemagick")
        assert msg == (
            "Cannot find ImageMagick 7 (magick). Install it with: emupipeline tools install "
            "imagemagick"
        )

    def test_label_equal_to_the_binary_is_not_repeated(self, root: Path) -> None:
        """Before: "chdman (chdman) not found"."""
        with patch("shutil.which", return_value=None):
            msg = loc.missing_tool("chdman")
        assert msg is not None and msg.startswith("Cannot find chdman. ")

    def test_only_the_missing_binaries_are_named(self, root: Path) -> None:
        with patch(
            "shutil.which", side_effect=lambda n: "/usr/bin/ffmpeg" if n == "ffmpeg" else None
        ):
            msg = loc.missing_tool("ffmpeg")
        assert msg is not None and msg.startswith("Cannot find FFmpeg (ffprobe). ")

    def test_config_note_comes_before_the_hint(self, config_factory: Any, root: Path) -> None:
        config_factory({"tools": {"upscayl": {"path": "/does/not/exist/upscayl-bin"}}})
        msg = loc.missing_tool("upscayl")
        assert msg is not None
        assert "  " not in msg
        assert msg.index("tools.upscayl.path") < msg.index("emupipeline tools install upscayl")
        assert "executed. Install it with" in msg

    def test_tool_the_program_cannot_install_names_the_system_package(self, root: Path) -> None:
        with patch("shutil.which", return_value=None):
            msg = loc.missing_tool("wine")
        assert msg is not None
        assert "emupipeline tools install" not in msg
        assert "sudo dnf install wine" in msg


class TestConfiguredName:
    """tools.<id>.path with a name: only this one is good (D13)."""

    def test_missing_name_is_reported_not_replaced(self, config_factory: Any, root: Path) -> None:
        """Before: an incorrect name was ignored and a different chdman was used, without a warning."""
        _managed(root, "chdman", {"chdman": "chdman"})
        config_factory({"tools": {"chdman": {"path": "chdman-bad"}}})
        with patch(
            "shutil.which", side_effect=lambda n: "/usr/bin/chdman" if n == "chdman" else None
        ):
            found = loc.locate(get_tool("chdman").primary, get_tool("chdman"))
        assert (found.path, found.origin) == (None, "config")
        assert "tools.chdman.path" in found.note and "chdman-bad" in found.note

    def test_the_name_wins_over_the_managed_one(self, config_factory: Any, root: Path) -> None:
        _managed(root, "chdman", {"chdman": "chdman"})
        config_factory({"tools": {"chdman": {"path": "chdman-mame"}}})
        with patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"):
            found = loc.locate(get_tool("chdman").primary, get_tool("chdman"))
        assert (str(found.path), found.origin) == ("/usr/bin/chdman-mame", "config")

    @pytest.mark.parametrize("folder", ["", "/opt/x/"])
    def test_the_second_program_is_not_the_first(
        self, config_factory: Any, root: Path, tmp_path: Path, folder: str
    ) -> None:
        """tools.ffmpeg.path is for ffmpeg; ffprobe is the one next to it (or the one of the
        system)."""
        value = "ffmpeg7"
        if folder:
            value = str(_exe(tmp_path / "x" / "ffmpeg"))
            _exe(tmp_path / "x" / "ffprobe")
        config_factory({"tools": {"ffmpeg": {"path": value}}})
        with patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"):
            found = loc.binary_path("ffprobe")
        assert found == (str(tmp_path / "x" / "ffprobe") if folder else "/usr/bin/ffprobe")
