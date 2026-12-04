"""
Identificação do disco (volume) onde fica uma pasta.

Um cartão SD ou HD externo pode ser montado em caminhos diferentes a cada vez
(/run/media/deck/SD, /media/usuario/SD…). O catálogo reconhece o disco pelo
UUID do sistema de arquivos, lido com `findmnt` (util-linux).

Sem `findmnt` (ou sem UUID, como em pastas de rede), o volume é reconhecido
pelo caminho absoluto.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class VolumeInfo:
    """Disco que contém uma pasta."""

    uuid: str | None
    label: str | None
    fs_type: str | None
    mount_point: Path | None

    def key_for(self, root: Path) -> str:
        """
        Chave estável do volume para uma pasta raiz.

        Com UUID: "uuid:<UUID>:<pasta relativa ao ponto de montagem>", que não
        muda quando o disco é montado em outro lugar.
        """
        root = root.resolve()
        if self.uuid and self.mount_point is not None:
            try:
                inside = root.relative_to(self.mount_point).as_posix()
            except ValueError:
                inside = root.as_posix()
            return f"uuid:{self.uuid}:{inside or '.'}"
        return f"path:{root.as_posix()}"


def volume_info(path: Path) -> VolumeInfo:
    """Lê UUID, rótulo, tipo e ponto de montagem do disco de `path`. Nunca levanta."""
    findmnt = shutil.which("findmnt")
    if findmnt is None:
        return VolumeInfo(None, None, None, None)
    try:
        result = subprocess.run(  # noqa: S603 — argumentos em lista, sem shell
            [findmnt, "-J", "-T", str(path), "-o", "TARGET,UUID,LABEL,FSTYPE"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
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
    )
