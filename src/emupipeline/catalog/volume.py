"""
Identification of the disk (volume) of a folder.

An SD card or an external disk can be mounted at a different path each time (/run/media/user/SD,
/media/user/SD…). The catalog recognizes the disk by the UUID of the file system, which `findmnt`
(util-linux) gives.

The key also uses the mounted folder of the file system (FSROOT). A bind mount of /mnt/sd/roms and
/mnt/sd, or the btrfs subvolumes /home and / of Fedora, have the same UUID and the same path
relative to the mount point, but they are different folders.

Without `findmnt` (or without a UUID, as in network folders), the volume is recognized by its
absolute path.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from emupipeline.core.exec import run as run_program
from emupipeline.tools.locate import binary_path


@dataclass(frozen=True, slots=True)
class VolumeInfo:
    """Disk that contains a folder."""

    uuid: str | None
    label: str | None
    fs_type: str | None
    mount_point: Path | None
    fs_root: str = "/"  # mounted folder of the file system (FSROOT of findmnt)

    @property
    def whole_fs(self) -> bool:
        """The mount is the root of the file system (FSROOT "/": no bind and no subvolume)."""
        return PurePosixPath("/", self.fs_root).as_posix() == "/"

    def _inside(self, root: Path) -> str | None:
        """`root` relative to the mount point ("." at the mount itself); None if it is outside."""
        if not self.uuid or self.mount_point is None:
            return None
        try:
            return root.resolve().relative_to(self.mount_point).as_posix()
        except ValueError:
            return None

    def key_for(self, root: Path) -> str:
        """
        Stable key of the volume for a root folder.

        With a UUID: "uuid:<UUID>:<FSROOT>/<folder relative to the mount point>" (the path of the
        folder in the file system). It does not change when the disk is mounted at a different
        place, or when the folder is seen through a bind mount.
        """
        inside = self._inside(root)
        if inside is not None:
            return f"uuid:{self.uuid}:{(PurePosixPath('/', self.fs_root) / inside).as_posix()}"
        if self.uuid and self.mount_point is not None:
            return f"uuid:{self.uuid}:{root.resolve().as_posix()}"
        return f"path:{root.resolve().as_posix()}"

    def legacy_key_for(self, root: Path) -> str | None:
        """The key of the previous versions (without FSROOT), to migrate the volume; or None."""
        inside = self._inside(root)
        return None if inside is None else f"uuid:{self.uuid}:{inside}"


def volume_info(path: Path) -> VolumeInfo:
    """Read the UUID, label, type, and mount point of the disk of `path`. It never raises."""
    findmnt = binary_path("findmnt")
    if findmnt is None:
        return VolumeInfo(None, None, None, None)
    try:
        result = run_program(
            [findmnt, "-J", "-T", str(path), "-o", "TARGET,UUID,LABEL,FSTYPE,FSROOT"], timeout=10
        )
        data = json.loads(result.stdout) if result.returncode == 0 else {}
        fs = (data.get("filesystems") or [{}])[0]
    except (subprocess.TimeoutExpired, OSError, ValueError, IndexError):
        return VolumeInfo(None, None, None, None)
    target = fs.get("target")
    return VolumeInfo(
        uuid=fs.get("uuid") or None,
        label=fs.get("label") or None,
        fs_type=fs.get("fstype") or None,
        mount_point=Path(target) if target else None,
        fs_root=fs.get("fsroot") or "/",
    )
