"""Tests for emupipeline.catalog.volume."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from emupipeline.catalog import volume as vol
from emupipeline.catalog.volume import VolumeInfo, volume_info


def _findmnt(payload: dict, code: int = 0) -> MagicMock:
    return MagicMock(returncode=code, stdout=json.dumps(payload))


class TestVolumeInfo:
    def test_reads_findmnt_json(self, tmp_path: Path) -> None:
        payload = {
            "filesystems": [
                {
                    "target": "/run/media/deck/SD",
                    "uuid": "1234-ABCD",
                    "label": "SD",
                    "fstype": "exfat",
                }
            ]
        }
        with (
            patch.object(vol, "binary_path", return_value="/usr/bin/findmnt"),
            patch("emupipeline.core.exec.subprocess.run", return_value=_findmnt(payload)),
        ):
            info = volume_info(tmp_path)
        assert info == VolumeInfo("1234-ABCD", "SD", "exfat", Path("/run/media/deck/SD"), "/")

    def test_without_findmnt(self, tmp_path: Path) -> None:
        with patch.object(vol, "binary_path", return_value=None):
            assert volume_info(tmp_path) == VolumeInfo(None, None, None, None)

    def test_findmnt_failure(self, tmp_path: Path) -> None:
        with (
            patch.object(vol, "binary_path", return_value="findmnt"),
            patch("emupipeline.core.exec.subprocess.run", return_value=_findmnt({}, code=1)),
        ):
            assert volume_info(tmp_path).uuid is None
        with (
            patch.object(vol, "binary_path", return_value="findmnt"),
            patch.object(
                vol.subprocess, "run", side_effect=subprocess.TimeoutExpired("findmnt", 1)
            ),
        ):
            assert volume_info(tmp_path).mount_point is None


class TestKey:
    def test_uuid_key_is_stable_across_mount_points(self, tmp_path: Path) -> None:
        a = VolumeInfo("U1", None, None, tmp_path / "mnt-a")
        b = VolumeInfo("U1", None, None, tmp_path / "mnt-b")
        key_a = a.key_for(tmp_path / "mnt-a" / "Emulation" / "roms")
        key_b = b.key_for(tmp_path / "mnt-b" / "Emulation" / "roms")
        assert key_a == key_b == "uuid:U1:/Emulation/roms"

    def test_root_is_mount_point(self, tmp_path: Path) -> None:
        assert VolumeInfo("U1", None, None, tmp_path).key_for(tmp_path) == "uuid:U1:/"

    def test_without_uuid_uses_path(self, tmp_path: Path) -> None:
        assert (
            VolumeInfo(None, None, None, None).key_for(tmp_path)
            == f"path:{tmp_path.resolve().as_posix()}"
        )

    def test_root_outside_mount_point(self, tmp_path: Path) -> None:
        key = VolumeInfo("U1", None, None, Path("/elsewhere")).key_for(tmp_path)
        assert key == f"uuid:U1:{tmp_path.resolve().as_posix()}"


class TestFsRoot:
    """Bind mount and btrfs subvolume: the same UUID and relative path in different folders."""

    def test_findmnt_is_asked_for_fsroot(self, tmp_path: Path) -> None:
        payload = {"filesystems": [{"target": "/mnt/r", "uuid": "U", "fsroot": "/roms"}]}
        with (
            patch.object(vol, "binary_path", return_value="/usr/bin/findmnt"),
            patch("emupipeline.core.exec.subprocess.run", return_value=_findmnt(payload)) as run,
        ):
            info = volume_info(tmp_path)
        assert info == VolumeInfo("U", None, None, Path("/mnt/r"), "/roms")
        cmd = run.call_args.args[0]
        assert cmd[1:] == ["-J", "-T", str(tmp_path), "-o", "TARGET,UUID,LABEL,FSTYPE,FSROOT"]

    def test_missing_fsroot_is_the_filesystem_root(self, tmp_path: Path) -> None:
        payload = {"filesystems": [{"target": "/mnt/sd", "uuid": "U", "fsroot": None}]}
        with (
            patch.object(vol, "binary_path", return_value="/usr/bin/findmnt"),
            patch("emupipeline.core.exec.subprocess.run", return_value=_findmnt(payload)),
        ):
            assert volume_info(tmp_path).fs_root == "/"

    def test_bind_mount_does_not_collide(self, tmp_path: Path) -> None:
        sd, bind = tmp_path / "sd", tmp_path / "r"
        (sd / "roms").mkdir(parents=True)
        bind.mkdir()
        whole = VolumeInfo("U", None, None, sd, "/")
        part = VolumeInfo("U", None, None, bind, "/roms")
        assert whole.key_for(sd) == "uuid:U:/"
        assert part.key_for(bind) == "uuid:U:/roms"
        assert whole.key_for(sd / "roms") == part.key_for(bind)  # the same folder on the disk

    def test_btrfs_subvolumes_do_not_collide(self, tmp_path: Path) -> None:
        (tmp_path / "home" / "x").mkdir(parents=True)
        (tmp_path / "x").mkdir()
        home = VolumeInfo("U", None, "btrfs", tmp_path / "home", "/home")
        root = VolumeInfo("U", None, "btrfs", tmp_path, "/root")
        assert home.key_for(tmp_path / "home" / "x") == "uuid:U:/home/x"
        assert root.key_for(tmp_path / "x") == "uuid:U:/root/x"

    def test_subvolume_fsroot_is_normalized(self, tmp_path: Path) -> None:
        info = VolumeInfo("U", None, None, tmp_path, "/@home/")
        assert info.key_for(tmp_path) == "uuid:U:/@home"
        assert info.key_for(tmp_path / "a") == "uuid:U:/@home/a"

    def test_legacy_key(self, tmp_path: Path) -> None:
        info = VolumeInfo("U", None, None, tmp_path, "/home")
        assert info.legacy_key_for(tmp_path) == "uuid:U:."
        assert info.legacy_key_for(tmp_path / "a" / "b") == "uuid:U:a/b"
        assert VolumeInfo(None, None, None, None).legacy_key_for(tmp_path) is None
        assert VolumeInfo("U", None, None, None).legacy_key_for(tmp_path) is None
        outside = VolumeInfo("U", None, None, Path("/elsewhere"))
        assert outside.legacy_key_for(tmp_path) is None

    def test_whole_fs(self) -> None:
        assert VolumeInfo("U", None, None, None, "/").whole_fs is True
        assert VolumeInfo("U", None, None, None, "").whole_fs is True
        assert VolumeInfo("U", None, None, None, "/home").whole_fs is False
        assert VolumeInfo("U", None, None, None, "/@/").whole_fs is False
