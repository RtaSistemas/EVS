"""
Onde instalar: sistema (/opt) ou usuário (~/.local).

| Destino | Ferramentas                    | Links             | Precisa de root |
|---------|--------------------------------|-------------------|-----------------|
| system  | /opt/emupipeline/tools/<id>/   | /usr/local/bin/   | sim             |
| user    | ~/.local/opt/emupipeline/tools | ~/.local/bin/     | não             |

"auto" escolhe:
  - SteamOS → user. A Valve avisa que o que fica fora do Flatpak pode ser
    apagado na atualização do sistema (a raiz é somente leitura).
  - Outras distros (Bazzite, Fedora, Arch, Debian…) → system. No Bazzite,
    /opt aponta para /var/opt e /usr/local para /var/usrlocal: graváveis e
    preservados nas atualizações.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from emupipeline.tools.locate import SYSTEM_BIN, SYSTEM_ROOT, user_bin, user_root

OS_RELEASE = Path("/etc/os-release")


@dataclass(frozen=True, slots=True)
class OsInfo:
    """Distro em uso, lida de /etc/os-release."""

    id: str
    name: str
    id_like: tuple[str, ...]
    atomic: bool  # Fedora Atomic / Bazzite / SteamOS (raiz somente leitura)

    @property
    def family(self) -> str:
        """fedora | debian | arch | steamos | other — para sugerir o comando de pacote."""
        ids = (self.id, *self.id_like)
        if self.id == "steamos":
            return "steamos"
        for family in ("fedora", "debian", "arch"):
            if family in ids or (family == "debian" and "ubuntu" in ids):
                return family
        return "other"


def os_info(path: Path = OS_RELEASE) -> OsInfo:
    """Lê /etc/os-release. Nunca levanta."""
    values: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep:
                values[key.strip()] = value.strip().strip('"')
    except OSError:
        pass
    os_id = values.get("ID", "linux").lower()
    atomic = os_id == "steamos" or Path("/run/ostree-booted").exists()
    return OsInfo(
        id=os_id,
        name=values.get("PRETTY_NAME") or values.get("NAME") or os_id,
        id_like=tuple(values.get("ID_LIKE", "").lower().split()),
        atomic=atomic,
    )


@dataclass(frozen=True, slots=True)
class Prefix:
    """Destino de instalação."""

    kind: str  # system | user | custom
    root: Path  # pasta das ferramentas
    bin_dir: Path  # pasta dos links

    @property
    def needs_root(self) -> bool:
        """True se o usuário atual não consegue gravar no destino."""
        return not (_writable(self.root) and _writable(self.bin_dir))

    def to_dict(self) -> dict[str, object]:
        """Representação para JSON."""
        return {
            "kind": self.kind,
            "root": str(self.root),
            "bin_dir": str(self.bin_dir),
            "needs_root": self.needs_root,
        }


def _writable(path: Path) -> bool:
    """O usuário atual pode criar `path` (ou gravar nele, se já existe)?"""
    probe = path
    while not probe.exists():
        if probe.parent == probe:
            return False
        probe = probe.parent
    return os.access(probe, os.W_OK | os.X_OK)


def default_kind(info: OsInfo | None = None) -> str:
    """'user' no SteamOS; 'system' nas outras distros."""
    info = info or os_info()
    return "user" if info.id == "steamos" else "system"


def resolve_prefix(choice: str = "auto", info: OsInfo | None = None) -> Prefix:
    """
    Destino a partir de "auto", "user" ou "system".

    Raises:
        ValueError: escolha desconhecida.
    """
    kind = default_kind(info) if choice == "auto" else choice
    if kind == "system":
        return Prefix("system", SYSTEM_ROOT, SYSTEM_BIN)
    if kind == "user":
        return Prefix("user", user_root(), user_bin())
    raise ValueError(f"Destino desconhecido: {choice!r}. Use auto, user ou system.")


def privilege_helper() -> str | None:
    """
    Programa para ganhar root na interface gráfica: `pkexec` (janela de senha do
    sistema). None se não existir.
    """
    return shutil.which("pkexec")


def bin_dir_in_path(bin_dir: Path) -> bool:
    """A pasta dos links está no PATH? (Se não, o terminal não acha os comandos.)"""
    parts = [Path(p).expanduser() for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    return any(p == bin_dir for p in parts)
