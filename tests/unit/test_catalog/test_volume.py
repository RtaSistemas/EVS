"""Testes para emupipeline.catalog.volume."""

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
        assert info == VolumeInfo("1234-ABCD", "SD", "exfat", Path("/run/media/deck/SD"))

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
        assert key_a == key_b == "uuid:U1:Emulation/roms"

    def test_root_is_mount_point(self, tmp_path: Path) -> None:
        assert VolumeInfo("U1", None, None, tmp_path).key_for(tmp_path) == "uuid:U1:."

    def test_without_uuid_uses_path(self, tmp_path: Path) -> None:
        assert (
            VolumeInfo(None, None, None, None).key_for(tmp_path)
            == f"path:{tmp_path.resolve().as_posix()}"
        )

    def test_root_outside_mount_point(self, tmp_path: Path) -> None:
        key = VolumeInfo("U1", None, None, Path("/elsewhere")).key_for(tmp_path)
        assert key == f"uuid:U1:{tmp_path.resolve().as_posix()}"
