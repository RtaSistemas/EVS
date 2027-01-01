"""
Identificação do disco (volume) onde fica uma pasta.

Um cartão SD ou HD externo pode ser montado em caminhos diferentes a cada vez
(/run/media/deck/SD, /media/usuario/SD…). O catálogo reconhece o disco pelo
UUID do sistema de arquivos, lido com `findmnt` (util-linux).

A chave usa também a pasta do sistema de arquivos que está montada (FSROOT):
um bind mount de /mnt/sd/roms e o próprio /mnt/sd, ou os subvolumes btrfs
/home e / do Fedora, têm o mesmo UUID e o mesmo caminho relativo ao ponto de
montagem, mas são pastas diferentes.

Sem `findmnt` (ou sem UUID, como em pastas de rede), o volume é reconhecido
pelo caminho absoluto.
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
    """Disco que contém uma pasta."""

    uuid: str | None
    label: str | None
    fs_type: str | None
    mount_point: Path | None
    fs_root: str = "/"  # pasta do sistema de arquivos montada ali (FSROOT do findmnt)

    @property
    def whole_fs(self) -> bool:
        """A montagem é a raiz do sistema de arquivos (FSROOT "/": sem bind nem subvolume)."""
        return PurePosixPath("/", self.fs_root).as_posix() == "/"

    def _inside(self, root: Path) -> str | None:
        """`root` relativo ao ponto de montagem ("." na própria montagem); None se fora."""
        if not self.uuid or self.mount_point is None:
            return None
        try:
            return root.resolve().relative_to(self.mount_point).as_posix()
        except ValueError:
            return None

    def key_for(self, root: Path) -> str:
        """
        Chave estável do volume para uma pasta raiz.

        Com UUID: "uuid:<UUID>:<FSROOT>/<pasta relativa ao ponto de montagem>" (o
        caminho da pasta dentro do sistema de arquivos), que não muda quando o
        disco é montado em outro lugar nem quando a pasta é vista por um bind mount.
        """
        inside = self._inside(root)
        if inside is not None:
            return f"uuid:{self.uuid}:{(PurePosixPath('/', self.fs_root) / inside).as_posix()}"
        if self.uuid and self.mount_point is not None:
            return f"uuid:{self.uuid}:{root.resolve().as_posix()}"
        return f"path:{root.resolve().as_posix()}"

    def legacy_key_for(self, root: Path) -> str | None:
        """A chave das versões anteriores (sem FSROOT), para migrar o volume; ou None."""
        inside = self._inside(root)
        return None if inside is None else f"uuid:{self.uuid}:{inside}"


def volume_info(path: Path) -> VolumeInfo:
    """Lê UUID, rótulo, tipo e ponto de montagem do disco de `path`. Nunca levanta."""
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
