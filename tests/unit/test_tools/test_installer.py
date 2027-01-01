"""Tests for emupipeline.tools.installer (downloads simulated with local files)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
import zipfile
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from emupipeline.tools import installer as inst_mod
from emupipeline.tools import sources as sources_mod
from emupipeline.tools.installer import Installer, InstallError, _safe
from emupipeline.tools.prefix import Prefix
from emupipeline.tools.sources import Release

if TYPE_CHECKING:
    from pathlib import Path

EXE = b"#!/bin/sh\necho 'chdman - MAME Compressed Hunks of Data (CHD) manager 0.289'\n"


class _Resp(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *a: object) -> None:
        self.close()


def _tar(members: dict[str, bytes], mode: int = 0o755, gz: bool = True) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz" if gz else "w") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o755 & 0xFFFF) << 16
            zf.writestr(info, data)
    return buf.getvalue()


@pytest.fixture
def prefix(tmp_path: Path) -> Prefix:
    return Prefix("custom", tmp_path / "opt" / "tools", tmp_path / "bin")


@pytest.fixture
def make(tmp_path: Path, prefix: Prefix) -> Any:
    """Installer whose download returns `payload` and whose source is `release`."""

    def _make(release: Release, payload: bytes, events: list[Any] | None = None) -> Installer:
        # These tests cover the mechanics (download, check, extract, link). The selection of the
        # version (pin or newest) and the refusal without a checksum have their own tests in
        # TestPinnedVersions (WO-001 T9).
        installer = Installer(
            prefix,
            downloads=tmp_path / "cache",
            on_event=(events.append if events is not None else None),
            latest=True,
            allow_unverified=True,
        )
        patcher_open = patch.object(
            sources_mod, "_urlopen", side_effect=lambda *a, **k: _Resp(payload)
        )
        patcher_rel = patch.object(inst_mod, "latest_release", return_value=release)
        patcher_open.start()
        patcher_rel.start()
        _make.patchers += [patcher_open, patcher_rel]  # type: ignore[attr-defined]  # — attribute kept on the function of the fixture
        return installer

    _make.patchers = []  # type: ignore[attr-defined]  # — attribute kept on the function of the fixture
    yield _make
    for p in reversed(_make.patchers):  # type: ignore[attr-defined]  # — attribute kept on the function of the fixture
        p.stop()


def _rel(
    tool: str,
    fmt: str,
    filename: str,
    payload: bytes,
    *,
    algo: str | None = "sha256",
    version: str = "1.0",
) -> Release:
    checksum = (algo, hashlib.new(algo, payload).hexdigest()) if algo else None
    return Release(
        tool,
        version,
        f"https://example.org/{filename}",
        filename,
        fmt,
        size=len(payload),
        checksum=checksum,
    )


class TestInstall:
    def test_npm_style_tarball(self, make: Any, prefix: Prefix) -> None:
        payload = _tar({"package/dist/chdman": EXE, "package/README.md": b"x"})
        events: list[Any] = []
        inst = make(_rel("chdman", "npm", "chdman.tgz", payload, algo="sha512"), payload, events)
        result = inst.install("chdman")

        link = prefix.bin_dir / "chdman"
        assert link.is_symlink() and os.access(link, os.X_OK)
        assert (prefix.root / "chdman" / "current").resolve() == result.path
        assert result.detected_version == "0.289"
        data = json.loads((prefix.root / "installed.json").read_text())
        entry = data["tools"]["chdman"]
        assert entry["binaries"] == {"chdman": "package/dist/chdman"}
        assert entry["checksum"].startswith("sha512:")
        types = [e["type"] for e in events]
        assert types[0] == "start" and types[-1] == "done" and "progress" in types

    def test_second_install_is_up_to_date(self, make: Any) -> None:
        payload = _tar({"package/dist/chdman": EXE})
        inst = make(_rel("chdman", "npm", "c.tgz", payload), payload)
        inst.install("chdman")
        assert inst.install("chdman").status == "up_to_date"
        assert inst.install("chdman", force=True).status == "installed"

    def test_slim_keeps_only_binaries_and_license(self, make: Any, prefix: Prefix) -> None:
        payload = _tar(
            {
                "ffmpeg-x/bin/ffmpeg": b"#!/bin/sh\necho 'ffmpeg version n8.1'\n",
                "ffmpeg-x/bin/ffprobe": b"#!/bin/sh\n",
                "ffmpeg-x/bin/ffplay": b"big",
                "ffmpeg-x/doc/manual.html": b"doc",
                "ffmpeg-x/LICENSE.txt": b"GPL",
            },
            gz=False,
        )
        inst = make(_rel("ffmpeg", "tar", "ff.tar.xz", payload), payload)
        result = inst.install("ffmpeg")
        current = prefix.root / "ffmpeg" / "current"
        assert sorted(p.name for p in (current / "bin").iterdir()) == ["ffmpeg", "ffprobe"]
        assert (current / "LICENSE.txt").exists()
        assert not any(current.rglob("ffplay"))
        assert result.detected_version == "8.1"
        assert (prefix.bin_dir / "ffprobe").is_symlink()

    def test_zip_keeps_exec_bits(self, make: Any, prefix: Prefix) -> None:
        payload = _zip(
            {
                "7z-25/7zz": b"#!/bin/sh\n",
                "7z-25/docs/License.txt": b"m",
            }
        )
        inst = make(_rel("7zip", "zip", "z.zip", payload, algo=None), payload)
        inst.install("7zip")
        exe = prefix.bin_dir / "7zz"
        assert os.access(exe.resolve(), os.X_OK)
        assert any((prefix.root / "7zip" / "current").rglob("License.txt"))  # the rest stays

    def test_appimage_is_extracted(self, make: Any, prefix: Prefix) -> None:
        script = (
            b'#!/bin/sh\nif [ "$1" = --appimage-extract ]; then mkdir -p squashfs-root;'
            b" printf '#!/bin/sh\\necho ImageMagick 7.1.2-35\\n' > squashfs-root/AppRun;"
            b" chmod +x squashfs-root/AppRun; fi\n"
        )
        inst = make(_rel("imagemagick", "appimage", "IM-7.AppImage", script, algo=None), script)
        result = inst.install("imagemagick")
        target = (prefix.bin_dir / "magick").resolve()
        assert target.name == "AppRun"
        assert result.detected_version == "7.1.2-35"

    def test_appimage_runs_through_apprun_even_with_usr_bin_inside(
        self, make: Any, prefix: Prefix
    ) -> None:
        """The AppImage of ImageMagick has usr/bin/magick, but only AppRun prepares the libraries
        and the configuration; the link must point to AppRun."""
        script = (
            b'#!/bin/sh\nif [ "$1" = --appimage-extract ]; then mkdir -p squashfs-root/usr/bin;'
            b" printf '#!/bin/sh\\necho ImageMagick 7.1.2-35\\n' > squashfs-root/AppRun;"
            b" printf '#!/bin/sh\\necho no config\\n' > squashfs-root/usr/bin/magick;"
            b" chmod +x squashfs-root/AppRun squashfs-root/usr/bin/magick; fi\n"
        )
        inst = make(_rel("imagemagick", "appimage", "IM-7.AppImage", script, algo=None), script)
        inst.install("imagemagick")
        assert (prefix.bin_dir / "magick").resolve().name == "AppRun"

    def test_appimage_extraction_failure_keeps_file(self, make: Any, prefix: Prefix) -> None:
        script = b'#!/bin/sh\n[ "$1" = --appimage-extract ] && exit 1\necho ImageMagick 7.1.2-35\n'
        inst = make(_rel("imagemagick", "appimage", "IM-7.AppImage", script, algo=None), script)
        inst.install("imagemagick")
        assert (prefix.bin_dir / "magick").resolve().name == "IM-7.AppImage"

    def test_existing_foreign_file_is_not_replaced(self, make: Any, prefix: Prefix) -> None:
        prefix.bin_dir.mkdir(parents=True)
        foreign = prefix.bin_dir / "chdman"
        foreign.write_text("of the system", encoding="utf-8")
        payload = _tar({"package/dist/chdman": EXE})
        inst = make(_rel("chdman", "npm", "c.tgz", payload), payload)
        assert inst.plan("chdman").conflicts
        result = inst.install("chdman")
        assert result.skipped_links == [str(foreign)]
        assert foreign.read_text(encoding="utf-8") == "of the system"

    def test_old_versions_are_pruned(self, make: Any, prefix: Prefix) -> None:
        payload = _tar({"package/dist/chdman": EXE})
        for v in ("1.0", "2.0", "3.0"):
            inst = make(_rel("chdman", "npm", f"c{v}.tgz", payload, version=v), payload)
            inst.install("chdman")
        versions = sorted(p.name for p in (prefix.root / "chdman").iterdir() if not p.is_symlink())
        assert versions == ["2.0", "3.0"]

    def test_remove(self, make: Any, prefix: Prefix) -> None:
        payload = _tar({"package/dist/chdman": EXE})
        inst = make(_rel("chdman", "npm", "c.tgz", payload), payload)
        inst.install("chdman")
        assert inst.remove("chdman") is True
        assert not (prefix.bin_dir / "chdman").exists()
        assert not (prefix.root / "chdman").exists()
        assert "chdman" not in inst.installed()["tools"]
        assert inst.remove("chdman") is False


class TestFailures:
    def test_bad_checksum(self, make: Any, prefix: Prefix) -> None:
        payload = _tar({"package/dist/chdman": EXE})
        rel = Release(
            "chdman",
            "1.0",
            "https://example.org/c.tgz",
            "c.tgz",
            "npm",
            checksum=("sha256", "0" * 64),
        )
        inst = make(rel, payload)
        with pytest.raises(InstallError, match="The checksum is not correct"):
            inst.install("chdman")
        assert not (prefix.root / "chdman" / "current").exists()

    def test_checksum_list(self, make: Any) -> None:
        payload = _tar({"package/dist/chdman": EXE})
        rel = Release(
            "chdman",
            "1.0",
            "https://e.org/c.tgz",
            "c.tgz",
            "npm",
            checksum_url="https://e.org/checksums.sha256",
        )
        inst = make(rel, payload)
        good = f"{hashlib.sha256(payload).hexdigest()}  c.tgz\n"
        with patch.object(inst_mod, "fetch_text", return_value=good):
            inst.install("chdman")
        with (
            patch.object(inst_mod, "fetch_text", return_value="abc  other\n"),
            pytest.raises(InstallError, match="is not in the published list"),
        ):
            inst.install("chdman", force=True)

    def test_missing_binary_in_archive(self, make: Any) -> None:
        payload = _tar({"package/README.md": b"x"})
        inst = make(_rel("chdman", "npm", "c.tgz", payload), payload)
        with pytest.raises(InstallError, match="does not contain the program"):
            inst.install("chdman")

    def test_path_traversal_is_refused(self, make: Any) -> None:
        payload = _tar({"../evil": b"x", "package/dist/chdman": EXE})
        inst = make(_rel("chdman", "npm", "c.tgz", payload), payload)
        with pytest.raises(InstallError, match="is not in the folder"):
            inst.install("chdman")

    def test_zip_traversal_is_refused(self, make: Any) -> None:
        payload = _zip({"../evil": b"x"})
        inst = make(_rel("7zip", "zip", "z.zip", payload, algo=None), payload)
        with pytest.raises(InstallError, match="is not in the folder"):
            inst.install("7zip")

    def test_download_error(self, tmp_path: Path, prefix: Prefix) -> None:
        inst = Installer(prefix, downloads=tmp_path / "cache")
        rel = Release("chdman", "1.0", "https://e.org/c.tgz", "c.tgz", "npm")
        with (
            patch.object(sources_mod, "_urlopen", side_effect=OSError("network down")),
            pytest.raises(InstallError, match="The download of"),
        ):
            inst.install("chdman", release=rel)

    def test_source_error_becomes_install_error(self, prefix: Prefix) -> None:
        from emupipeline.tools.sources import SourceError

        with (
            patch.object(inst_mod, "latest_release", side_effect=SourceError("API down")),
            pytest.raises(InstallError, match="API down"),
        ):
            Installer(prefix, latest=True).install("chdman")

    def test_no_permission(self, prefix: Prefix) -> None:
        rel = Release("chdman", "1.0", "https://e.org/c.tgz", "c.tgz", "npm")
        with (
            patch.object(Prefix, "needs_root", new=True),
            pytest.raises(InstallError, match="No permission"),
        ):
            Installer(prefix).install("chdman", release=rel)

    def test_bad_archives(self, make: Any) -> None:
        inst = make(_rel("chdman", "npm", "c.tgz", b"not a tar"), b"not a tar")
        with pytest.raises(InstallError, match=r"\.tar file is not valid"):
            inst.install("chdman")

    def test_safe_version_names(self) -> None:
        assert _safe("1.2.3") == "1.2.3"
        assert _safe("../x y") == "x_y"
        assert _safe("..") == "latest"


class TestPinnedVersions:
    """D4: the tested version by default; without a checksum, only with permission (WO-001 T9)."""

    def _installer(self, prefix, tmp_path, payload, **kw):
        installer = Installer(prefix, downloads=tmp_path / "cache", **kw)
        return installer, patch.object(
            sources_mod, "_urlopen", side_effect=lambda *a, **k: _Resp(payload)
        )

    def _pinned_tool(self, payload: bytes):
        from dataclasses import replace

        from emupipeline.tools.manifest import Pin, get_tool

        base = get_tool("chdman")
        pin = Pin(
            "9.9",
            "https://example.invalid/chdman.tgz",
            "chdman.tgz",
            hashlib.sha256(payload).hexdigest(),
        )
        return replace(base, pinned=pin)

    def test_default_install_uses_the_pin(self, prefix, tmp_path) -> None:
        payload = _tar({"package/chdman": b"#!/bin/sh\necho chdman 0.9\n"}, gz=True)
        tool = self._pinned_tool(payload)
        installer, net = self._installer(prefix, tmp_path, payload)
        with (
            net,
            patch.object(inst_mod, "get_tool", return_value=tool),
            patch.object(inst_mod, "latest_release", side_effect=AssertionError("do not call")),
        ):
            plan = installer.plan("chdman")
        assert plan.release.version == "9.9"
        assert plan.release.checksum == ("sha256", tool.pinned.sha256)

    def test_pin_hash_mismatch_is_refused_and_staging_removed(self, prefix, tmp_path) -> None:
        payload = _tar({"package/chdman": b"x"}, gz=True)
        tool = self._pinned_tool(b"other contents")
        installer, net = self._installer(prefix, tmp_path, payload)
        with (
            net,
            patch.object(inst_mod, "get_tool", return_value=tool),
            pytest.raises(InstallError, match="The checksum is not correct"),
        ):
            installer.install("chdman")
        assert not (prefix.root / "chdman").exists() or not any(
            p.name.startswith(".staging-") for p in (prefix.root / "chdman").iterdir()
        )
        assert not list((tmp_path / "cache").glob("*.tgz"))

    def test_latest_without_published_checksum_is_refused(self, prefix, tmp_path) -> None:
        payload = _tar({"package/chdman": b"x"}, gz=True)
        rel = _rel("chdman", "npm", "c.tgz", payload, algo=None)
        installer, net = self._installer(prefix, tmp_path, payload, latest=True)
        with (
            net,
            patch.object(inst_mod, "latest_release", return_value=rel),
            pytest.raises(InstallError, match="allow-unverified"),
        ):
            installer.install("chdman")

    def test_allow_unverified_installs_and_writes_lock(self, prefix, tmp_path) -> None:
        import json

        payload = _tar({"package/chdman": b"#!/bin/sh\necho chdman 0.9\n"}, gz=True)
        rel = _rel("chdman", "npm", "c.tgz", payload, algo=None)
        installer, net = self._installer(
            prefix, tmp_path, payload, latest=True, allow_unverified=True
        )
        with net, patch.object(inst_mod, "latest_release", return_value=rel):
            installer.install("chdman")
        lock = json.loads((prefix.root / "tools.lock.json").read_text(encoding="utf-8"))
        assert lock["chdman"]["sha256"] == hashlib.sha256(payload).hexdigest()
        assert lock["chdman"]["verified"] is False

    def test_manifest_pins_are_well_formed(self) -> None:
        import re

        from emupipeline.tools.manifest import PINS_X64, TOOLS

        ids = {t.id for t in TOOLS}
        for tool_id, pin in PINS_X64.items():
            assert tool_id in ids
            assert re.fullmatch(r"[0-9a-f]{64}", pin.sha256), tool_id
            assert pin.url.startswith("https://") and pin.url.endswith(pin.filename)


class TestDataPacks:
    """Pinned data package (example: models of the upscaler) in the folder of the version (WO-003
    T6)."""

    MODELS = {
        "realesrgan-ncnn-vulkan/models/realesrgan-x4plus.param": b"7767517\n",
        "realesrgan-ncnn-vulkan/models/realesrgan-x4plus.bin": b"\x00" * 16,
        "realesrgan-ncnn-vulkan/realesrgan-ncnn-vulkan": b"#!/bin/sh\n",  # it is not copied
    }

    def _install(self, tmp_path: Path, prefix: Prefix, *, sha: str | None = None) -> Any:
        from dataclasses import replace

        from emupipeline.tools.manifest import DataPack, get_tool

        main = _zip({"upscayl-bin-1-linux/upscayl-bin": b"#!/bin/sh\necho Upscayl\n"})
        models = _zip(self.MODELS)
        pack = DataPack(
            url="https://example.org/models.zip",
            filename="models.zip",
            sha256=sha or hashlib.sha256(models).hexdigest(),
            member="models",
            dest="models",
        )
        tool = replace(get_tool("upscayl"), data=(pack,))
        payloads = {"https://example.org/up.zip": main, pack.url: models}
        rel = _rel("upscayl", "zip", "up.zip", main)
        installer = Installer(
            prefix, downloads=tmp_path / "cache", latest=True, allow_unverified=True
        )
        with (
            patch.object(
                sources_mod,
                "_urlopen",
                side_effect=lambda req, *a, **k: _Resp(payloads[req.full_url]),
            ),
            patch.object(inst_mod, "latest_release", return_value=rel),
            patch.object(inst_mod, "get_tool", return_value=tool),
        ):
            return installer.install("upscayl")

    def test_pack_lands_in_the_version_folder(self, tmp_path: Path, prefix: Prefix) -> None:
        self._install(tmp_path, prefix)
        models = prefix.root / "upscayl" / "current" / "models"
        assert sorted(p.name for p in models.iterdir()) == [
            "realesrgan-x4plus.bin",
            "realesrgan-x4plus.param",
        ]
        assert (prefix.bin_dir / "upscayl-bin").exists()

    def test_wrong_checksum_installs_nothing(self, tmp_path: Path, prefix: Prefix) -> None:
        with pytest.raises(InstallError, match="models.zip"):
            self._install(tmp_path, prefix, sha="0" * 64)
        assert not (prefix.root / "upscayl" / "current").exists()
        assert not (prefix.bin_dir / "upscayl-bin").exists()


BROKEN = b"\x7fELF-not-really\n"  # it starts as an ELF, but does not run


def _chdman(version: str, exe: bytes = EXE) -> tuple[Release, bytes]:
    payload = _tar({"package/dist/chdman": exe})
    return _rel(
        "chdman", "npm", f"chdman-{version}-{len(exe)}.tgz", payload, version=version
    ), payload


class TestSmokeTestBeforeSwitch:
    """The new program is tested before `current` changes; if it fails, the previous version stays."""

    def _good_then(self, make: Any, prefix: Prefix, version: str, exe: bytes) -> Installer:
        make(*_chdman("1.0")).install("chdman")
        return make(*_chdman(version, exe))

    def _still_on_1_0(self, prefix: Prefix) -> None:
        tool_dir = prefix.root / "chdman"
        assert str((tool_dir / "current").readlink()) == "1.0"
        assert (prefix.bin_dir / "chdman").resolve().read_bytes() == EXE
        assert (
            json.loads((prefix.root / "installed.json").read_text())["tools"]["chdman"]["version"]
            == "1.0"
        )
        assert sorted(p.name for p in tool_dir.iterdir()) == ["1.0", "current"]

    def test_a_broken_new_version_keeps_the_old_one(self, make: Any, prefix: Prefix) -> None:
        inst = self._good_then(make, prefix, "2.0", BROKEN)
        with pytest.raises(InstallError, match="version before it stays"):
            inst.install("chdman")
        self._still_on_1_0(prefix)

    def test_a_broken_forced_reinstall_keeps_the_working_copy(
        self, make: Any, prefix: Prefix
    ) -> None:
        inst = self._good_then(make, prefix, "1.0", BROKEN)
        with pytest.raises(InstallError):
            inst.install("chdman", force=True)
        self._still_on_1_0(prefix)

    def test_a_tool_that_must_answer_its_version_and_does_not_is_refused(
        self, make: Any, prefix: Prefix
    ) -> None:
        payload = _tar({"ff/bin/ffmpeg": b"#!/bin/sh\nexit 0\n", "ff/bin/ffprobe": b"#!/bin/sh\n"})
        inst = make(_rel("ffmpeg", "tar", "ff.tgz", payload), payload)
        with pytest.raises(InstallError, match="-version"):
            inst.install("ffmpeg")
        assert not (prefix.root / "ffmpeg" / "current").exists()
        assert not (prefix.bin_dir / "ffmpeg").exists()
        assert [p.name for p in (prefix.root / "ffmpeg").iterdir()] == []

    @pytest.mark.parametrize(
        "exe",
        [b"some text\n", b"\x7fELF", b"\x7fELF\x00rest", b"\x7fELF\x03rest", b""],
    )
    def test_without_version_args_it_must_be_elf_or_a_script(
        self, make: Any, prefix: Prefix, exe: bytes
    ) -> None:
        payload = _zip({"7z/7zz": exe})
        inst = make(_rel("7zip", "zip", "z.zip", payload), payload)
        with pytest.raises(InstallError, match="ELF"):
            inst.install("7zip")
        assert not (prefix.root / "7zip" / "current").exists()

    @pytest.mark.parametrize("exe", [b"#!/bin/sh\n", b"\x7fELF\x01", b"\x7fELF\x02\x01\x01"])
    def test_without_version_args_an_elf_or_a_script_is_enough(
        self, make: Any, prefix: Prefix, exe: bytes
    ) -> None:
        payload = _zip({"7z/7zz": exe})
        inst = make(_rel("7zip", "zip", "z.zip", payload), payload)
        assert inst.install("7zip").status == "installed"
        assert (prefix.root / "7zip" / "current").exists()

    def test_a_binary_without_exec_permission_is_refused(self, prefix: Prefix) -> None:
        exe = prefix.root / "x"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"#!/bin/sh\n")
        exe.chmod(0o644)
        from emupipeline.tools.manifest import get_tool

        with pytest.raises(InstallError, match="executed"):
            Installer(prefix)._smoke_test(get_tool("7zip"), exe)
        exe.chmod(0o755)
        assert Installer(prefix)._smoke_test(get_tool("7zip"), exe) is None

    def test_a_folder_is_refused(self, prefix: Prefix) -> None:
        from emupipeline.tools.manifest import get_tool

        prefix.root.mkdir(parents=True)
        with pytest.raises(InstallError, match="is not a file"):
            Installer(prefix)._smoke_test(get_tool("7zip"), prefix.root)

    def test_a_failed_save_switches_back(self, make: Any, prefix: Prefix) -> None:
        inst = self._good_then(make, prefix, "2.0", EXE + b"# 2.0\n")
        with (
            patch.object(Installer, "_save_installed", side_effect=OSError("the disk is full")),
            pytest.raises(InstallError, match="the disk is full"),
        ):
            inst.install("chdman")
        self._still_on_1_0(prefix)

    def test_a_failed_first_install_leaves_no_current(self, make: Any, prefix: Prefix) -> None:
        inst = make(*_chdman("1.0"))
        with (
            patch.object(Installer, "_save_installed", side_effect=OSError("the disk is full")),
            pytest.raises(InstallError),
        ):
            inst.install("chdman")
        assert not (prefix.root / "chdman" / "current").is_symlink()
        assert not (prefix.root / "chdman" / "1.0").exists()


class TestRollback:
    """Failure of the record: all goes back as it was (current, links, folder, lock, record)."""

    @staticmethod
    def _lock(prefix: Prefix) -> dict[str, Any]:
        path = prefix.root / "tools.lock.json"
        return json.loads(path.read_text()) if path.exists() else {}

    @staticmethod
    def _failing_save() -> Any:
        return patch.object(Installer, "_save_installed", side_effect=OSError("the disk is full"))

    def test_a_failed_save_restores_the_lock_entry(self, make: Any, prefix: Prefix) -> None:
        """The lock was written before the record and then pointed to the version that was undone."""
        make(*_chdman("1.0")).install("chdman")
        before = self._lock(prefix)
        inst = make(*_chdman("2.0", EXE + b"# 2.0\n"))
        with self._failing_save(), pytest.raises(InstallError):
            inst.install("chdman")
        assert self._lock(prefix) == before
        assert self._lock(prefix)["chdman"]["version"] == "1.0"

    def test_a_failed_first_install_leaves_no_lock_entry(self, make: Any, prefix: Prefix) -> None:
        make(*_chdman("1.0")).install("chdman")
        payload = _zip({"7z/7zz": b"#!/bin/sh\n"})
        inst = make(_rel("7zip", "zip", "z.zip", payload), payload)
        with self._failing_save(), pytest.raises(InstallError):
            inst.install("7zip")
        assert set(self._lock(prefix)) == {"chdman"}  # the one of the other program stays

    def test_a_failed_same_version_reinstall_keeps_the_old_build(
        self, make: Any, prefix: Prefix
    ) -> None:
        """The folder of the version was deleted before the activation: "the previous one stays" was
        false."""
        make(*_chdman("1.0")).install("chdman")
        inst = make(*_chdman("1.0", EXE + b"# installed again\n"))
        with self._failing_save(), pytest.raises(InstallError, match="version before it stays"):
            inst.install("chdman", force=True)
        tool_dir = prefix.root / "chdman"
        assert (prefix.bin_dir / "chdman").resolve().read_bytes() == EXE
        assert sorted(p.name for p in tool_dir.iterdir()) == ["1.0", "current"]

    def test_a_same_version_reinstall_drops_the_old_build_after_success(
        self, make: Any, prefix: Prefix
    ) -> None:
        make(*_chdman("1.0")).install("chdman")
        make(*_chdman("1.0", EXE + b"# installed again\n")).install("chdman", force=True)
        tool_dir = prefix.root / "chdman"
        assert (prefix.bin_dir / "chdman").resolve().read_bytes() == EXE + b"# installed again\n"
        assert sorted(p.name for p in tool_dir.iterdir()) == ["1.0", "current"]

    def test_a_failed_install_keeps_a_version_folder_that_was_there(
        self, make: Any, prefix: Prefix
    ) -> None:
        """A return to the kept 1.0 (current at 2.0) that failed deleted the full folder of 1.0."""
        make(*_chdman("1.0")).install("chdman")
        make(*_chdman("2.0", EXE + b"# 2.0\n")).install("chdman")
        inst = make(*_chdman("1.0", EXE + b"# again\n"))
        with self._failing_save(), pytest.raises(InstallError):
            inst.install("chdman", force=True)
        tool_dir = prefix.root / "chdman"
        assert str((tool_dir / "current").readlink()) == "2.0"
        kept = [p.read_bytes() for p in (tool_dir / "1.0").rglob("chdman") if p.is_file()]
        assert kept == [EXE]
        assert sorted(p.name for p in tool_dir.iterdir()) == ["1.0", "2.0", "current"]

    def test_a_failed_new_version_removes_only_its_own_folder(
        self, make: Any, prefix: Prefix
    ) -> None:
        make(*_chdman("1.0")).install("chdman")
        inst = make(*_chdman("2.0", EXE + b"# 2.0\n"))
        with self._failing_save(), pytest.raises(InstallError):
            inst.install("chdman")
        assert sorted(p.name for p in (prefix.root / "chdman").iterdir()) == ["1.0", "current"]

    def test_replace_dir_puts_the_old_folder_back_when_the_move_fails(
        self, prefix: Prefix, tmp_path: Path
    ) -> None:
        from pathlib import Path as RealPath

        final = tmp_path / "1.0"
        final.mkdir()
        (final / "old").write_text("v")
        staging = tmp_path / ".staging"
        staging.mkdir()
        real_replace = RealPath.replace

        def replace(self: Path, target: Any) -> Any:
            if self == staging:
                raise OSError("no disk space")
            return real_replace(self, target)

        with patch.object(RealPath, "replace", replace), pytest.raises(OSError):
            Installer(prefix)._replace_dir(staging, final)
        assert (final / "old").read_text() == "v"
        assert sorted(p.name for p in tmp_path.iterdir()) == [".staging", "1.0"]
        assert Installer(prefix)._replace_dir(tmp_path / ".staging", tmp_path / "2.0") is None


class TestUpToDate:
    """Same version with a different file (example: ffmpeg master-latest) is not "up to date"."""

    def test_same_version_with_another_checksum_is_installed_again(
        self, make: Any, prefix: Prefix
    ) -> None:
        make(*_chdman("1.0")).install("chdman")
        rebuilt = EXE + b"# built again\n"
        inst = make(*_chdman("1.0", rebuilt))
        assert inst.plan("chdman").up_to_date is False
        assert inst.install("chdman").status == "installed"
        assert (prefix.bin_dir / "chdman").resolve().read_bytes() == rebuilt

    def test_same_version_and_checksum_is_up_to_date(self, make: Any) -> None:
        rel, payload = _chdman("1.0")
        make(rel, payload).install("chdman")
        assert make(rel, payload).plan("chdman").up_to_date is True

    def _no_checksum(self, make: Any, *, url: str = "u", size: int | None = 10) -> Installer:
        payload = _tar({"package/dist/chdman": EXE})
        rel = Release("chdman", "1.0", f"https://e/{url}.tgz", "c.tgz", "npm", size=size)
        return make(rel, payload)

    def test_without_checksum_url_and_size_decide(self, make: Any) -> None:
        self._no_checksum(make).install("chdman")
        assert self._no_checksum(make).plan("chdman").up_to_date is True
        assert self._no_checksum(make, size=11).plan("chdman").up_to_date is False
        assert self._no_checksum(make, url="other").plan("chdman").up_to_date is False

    def test_an_unknown_size_compares_only_the_url(self, make: Any) -> None:
        self._no_checksum(make, size=None).install("chdman")
        assert self._no_checksum(make, size=11).plan("chdman").up_to_date is True
        assert self._no_checksum(make, url="other", size=11).plan("chdman").up_to_date is False

    def test_an_old_entry_without_url_counts_as_the_same(self, prefix: Prefix) -> None:
        from emupipeline.tools.installer import Plan
        from emupipeline.tools.manifest import get_tool

        rel = Release("chdman", "1.0", "https://e/c.tgz", "c.tgz", "npm", size=5)
        plan = Plan(get_tool("chdman"), rel, prefix.root, installed_version="1.0")
        assert plan.up_to_date is True
        assert (
            Plan(get_tool("chdman"), rel, prefix.root, installed_version="0.9").up_to_date is False
        )


class TestNewerThanPin:
    """`tools update` without --latest does not change a newer version back to the tested one."""

    def _setup(self, prefix: Prefix, tmp_path: Path, installed: str) -> tuple[Any, Any]:
        from dataclasses import replace

        from emupipeline.tools.manifest import Pin, get_tool

        pin_payload = _tar({"package/chdman": EXE})
        pin = Pin(
            "9.9",
            "https://example.invalid/chdman.tgz",
            "chdman.tgz",
            hashlib.sha256(pin_payload).hexdigest(),
        )
        tool = replace(get_tool("chdman"), pinned=pin)
        newer = _tar({"package/chdman": EXE + b"# new\n"})
        rel = _rel("chdman", "npm", "n.tgz", newer, version=installed)
        payloads = {rel.url: newer, pin.url: pin_payload}
        patches = (
            patch.object(
                sources_mod,
                "_urlopen",
                side_effect=lambda req, *a, **k: _Resp(payloads[req.full_url]),
            ),
            patch.object(inst_mod, "get_tool", return_value=tool),
        )
        for p in patches:
            p.start()
        Installer(prefix, downloads=tmp_path / "cache").install("chdman", release=rel)
        return tool, patches

    def test_a_newer_install_is_kept(self, prefix: Prefix, tmp_path: Path) -> None:
        events: list[Any] = []
        _, patches = self._setup(prefix, tmp_path, "10.0")
        try:
            inst = Installer(prefix, downloads=tmp_path / "cache", on_event=events.append)
            plan = inst.plan("chdman")
            assert (plan.newer_than_pin, plan.up_to_date) == (True, True)
            assert plan.to_dict()["newer_than_pin"] is True
            result = inst.install("chdman")
            assert (result.status, result.version) == ("newer_than_pin", "10.0")
            assert any("--force" in e.get("msg", "") for e in events)
            assert str((prefix.root / "chdman" / "current").readlink()) == "10.0"
            assert inst.install("chdman", force=True).version == "9.9"
            assert str((prefix.root / "chdman" / "current").readlink()) == "9.9"
        finally:
            for p in patches:
                p.stop()

    @pytest.mark.parametrize("installed", ["9.0", "9.9-beta"])
    def test_an_older_or_equal_install_goes_to_the_pin(
        self, prefix: Prefix, tmp_path: Path, installed: str
    ) -> None:
        _, patches = self._setup(prefix, tmp_path, installed)
        try:
            plan = Installer(prefix, downloads=tmp_path / "cache").plan("chdman")
            assert (plan.newer_than_pin, plan.up_to_date) == (False, False)
        finally:
            for p in patches:
                p.stop()

    def test_with_latest_there_is_no_pin_to_compare(self, prefix: Prefix, tmp_path: Path) -> None:
        _, patches = self._setup(prefix, tmp_path, "10.0")
        try:
            rel = Release("chdman", "11.0", "https://e/x.tgz", "x.tgz", "npm")
            with patch.object(inst_mod, "latest_release", return_value=rel):
                plan = Installer(prefix, downloads=tmp_path / "cache", latest=True).plan("chdman")
            assert plan.newer_than_pin is False and plan.up_to_date is False
        finally:
            for p in patches:
                p.stop()


class TestOneUpscaler:
    """D13: one upscaler only (upscayl-bin), with its package of models pinned."""

    def test_old_upscalers_are_gone(self) -> None:
        from emupipeline.tools.manifest import TOOLS

        ids = {t.id for t in TOOLS}
        assert "upscayl" in ids
        assert not {"waifu2x", "realesrgan"} & ids

    def test_upscayl_is_pinned_with_its_model_pack(self) -> None:
        from emupipeline.tools.manifest import get_tool

        with patch("emupipeline.tools.manifest.machine_arch", return_value="x86_64"):
            from emupipeline.tools import manifest

            tool = next(t for t in manifest._tools() if t.id == "upscayl")
        assert tool.pinned is not None
        assert tool.pinned.sha256 == (
            "6dad58da39547d64753470ef5a24c4094ce1085b9cb81dabf7e44bd3b7a807a4"
        )
        (pack,) = tool.data
        assert pack.sha256 == "e5aa6eb131234b87c0c51f82b89390f5e3e642b7b70f2b9bbe95b6a285a40c96"
        assert pack.url.startswith("https://github.com/xinntao/Real-ESRGAN/releases/")
        assert get_tool("upscayl").primary.name == "upscayl-bin"


class TestTarLinks:
    """Link that points to the inside, used as a path by a different member: refused."""

    def _tar(self, tmp_path: Path, links: list[tuple[str, str]]) -> Path:
        import io
        import tarfile

        archive = tmp_path / "a.tar"
        with tarfile.open(archive, "w") as tar:
            for name, target in links:
                info = tarfile.TarInfo(name)
                info.type = tarfile.SYMTYPE
                info.linkname = target
                tar.addfile(info)
            data = tarfile.TarInfo("bin/tool")
            data.size = 2
            tar.addfile(data, io.BytesIO(b"ok"))
        return archive

    def test_a_chain_of_links_cannot_escape(self, tmp_path: Path) -> None:
        from emupipeline.tools.installer import _safe_untar

        archive = self._tar(tmp_path, [("a", "."), ("a/l", "..")])
        dest = tmp_path / "out"
        dest.mkdir()
        with pytest.raises(InstallError, match="is in a link"):
            _safe_untar(archive, dest)

    def test_a_plain_link_inside_is_fine(self, tmp_path: Path) -> None:
        from emupipeline.tools.installer import _safe_untar

        archive = self._tar(tmp_path, [("bin/shortcut", "tool")])
        dest = tmp_path / "out"
        dest.mkdir()
        _safe_untar(archive, dest)
        assert (dest / "bin" / "tool").read_bytes() == b"ok"


class TestTarHardLinks:
    """Hard link of a tar: the target is relative to the root of the archive, not to the member
    folder."""

    def _tar(self, tmp_path: Path, members: list[tarfile.TarInfo | tuple[str, bytes]]) -> Path:
        archive = tmp_path / "h.tar"
        with tarfile.open(archive, "w") as tar:
            for m in members:
                if isinstance(m, tarfile.TarInfo):
                    tar.addfile(m)
                else:
                    info = tarfile.TarInfo(m[0])
                    info.size = len(m[1])
                    tar.addfile(info, io.BytesIO(m[1]))
        return archive

    def _hard(self, name: str, target: str) -> tarfile.TarInfo:
        info = tarfile.TarInfo(name)
        info.type = tarfile.LNKTYPE
        info.linkname = target
        return info

    def test_a_hard_link_climbing_from_the_root_is_refused(self, tmp_path: Path) -> None:
        """The link "a/h" -> "../x": from the folder "a" it is inside; from the root of the archive,
        outside."""
        from emupipeline.tools.installer import _safe_untar

        archive = self._tar(tmp_path, [self._hard("a/h", "../x")])
        dest = tmp_path / "out"
        dest.mkdir()
        with pytest.raises(InstallError, match="goes out of the folder"):
            _safe_untar(archive, dest)

    def test_without_the_data_filter_nothing_outside_is_overwritten(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Python 3.11.0–3.11.3 has no tarfile.data_filter: our check is sufficient."""
        from emupipeline.tools.installer import _safe_untar

        victim = tmp_path / "outside" / "victim.txt"
        victim.parent.mkdir()
        victim.write_text("ORIGINAL", encoding="utf-8")
        dest = tmp_path / "tools" / "x" / "staging"
        dest.mkdir(parents=True)
        archive = self._tar(
            tmp_path,
            [
                self._hard("a/b/c/h", "../../../outside/victim.txt"),
                ("a/b/c/h", b"PWNED"),
            ],
        )
        monkeypatch.setattr("emupipeline.tools.installer._TAR_FILTERS", False)
        with pytest.raises(InstallError, match="goes out of the folder"):
            _safe_untar(archive, dest)
        assert victim.read_text(encoding="utf-8") == "ORIGINAL"

    def test_a_hard_link_to_a_member_of_the_archive_is_fine(self, tmp_path: Path) -> None:
        from emupipeline.tools.installer import _safe_untar

        archive = self._tar(tmp_path, [("bin/tool", b"ok"), self._hard("lib/deep/h", "bin/tool")])
        dest = tmp_path / "out"
        dest.mkdir()
        _safe_untar(archive, dest)
        assert (dest / "lib" / "deep" / "h").read_bytes() == b"ok"

    def test_without_the_data_filter_a_good_archive_still_extracts(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from emupipeline.tools.installer import _safe_untar

        archive = self._tar(tmp_path, [("bin/tool", b"ok"), self._hard("bin/h", "bin/tool")])
        dest = tmp_path / "out"
        dest.mkdir()
        monkeypatch.setattr("emupipeline.tools.installer._TAR_FILTERS", False)
        _safe_untar(archive, dest)
        assert (dest / "bin" / "h").read_bytes() == b"ok"

    def test_a_repeated_file_name_is_refused(self, tmp_path: Path) -> None:
        from emupipeline.tools.installer import _safe_untar

        archive = self._tar(tmp_path, [("bin/tool", b"one"), ("bin//tool", b"two")])
        dest = tmp_path / "out"
        dest.mkdir()
        with pytest.raises(InstallError, match="two times"):
            _safe_untar(archive, dest)
        assert not (dest / "bin").exists()

    def test_a_repeated_folder_entry_is_fine(self, tmp_path: Path) -> None:
        from emupipeline.tools.installer import _safe_untar

        folder = tarfile.TarInfo("bin")
        folder.type = tarfile.DIRTYPE
        folder.mode = 0o755
        archive = self._tar(tmp_path, [folder, folder, ("bin/tool", b"ok")])
        dest = tmp_path / "out"
        dest.mkdir()
        _safe_untar(archive, dest)
        assert (dest / "bin" / "tool").read_bytes() == b"ok"


class TestZipExtraction:
    """zip: no write permission for the group and the others; names that change at the extraction."""

    def _zip(self, tmp_path: Path, name: str, mode: int, data: bytes = b"#!/bin/sh\n") -> Path:
        archive = tmp_path / "z.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o100000 | mode) << 16
            zf.writestr(info, data)
        return archive

    def test_world_writable_members_lose_the_write_bits(self, tmp_path: Path) -> None:
        from emupipeline.tools.installer import _safe_unzip

        dest = tmp_path / "out"
        dest.mkdir()
        _safe_unzip(self._zip(tmp_path, "bin/upscayl-bin", 0o777), dest)
        assert (dest / "bin" / "upscayl-bin").stat().st_mode & 0o777 == 0o755

    def test_owner_can_always_read_and_write(self, tmp_path: Path) -> None:
        from emupipeline.tools.installer import _safe_unzip

        dest = tmp_path / "out"
        dest.mkdir()
        _safe_unzip(self._zip(tmp_path, "doc.txt", 0o044), dest)
        assert (dest / "doc.txt").stat().st_mode & 0o777 == 0o644

    @pytest.mark.parametrize("name", ["a/../b", "./b", "a//b"])
    def test_a_name_that_changes_when_extracted_is_refused(self, tmp_path: Path, name: str) -> None:
        from emupipeline.tools.installer import _safe_unzip

        dest = tmp_path / "out"
        dest.mkdir()
        with pytest.raises(InstallError, match="is not normalized"):
            _safe_unzip(self._zip(tmp_path, name, 0o755), dest)
        assert list(dest.iterdir()) == []

    def test_a_folder_entry_is_fine(self, tmp_path: Path) -> None:
        from emupipeline.tools.installer import _safe_unzip

        archive = tmp_path / "z.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(zipfile.ZipInfo("pkg/"), b"")
            zf.writestr(zipfile.ZipInfo("pkg/tool"), b"x")
        dest = tmp_path / "out"
        dest.mkdir()
        _safe_unzip(archive, dest)
        assert (dest / "pkg" / "tool").read_bytes() == b"x"
