"""
Where to install: system (/opt) or user (~/.local).

| Destination | Tools                          | Links             | Needs root |
|-------------|--------------------------------|-------------------|------------|
| system      | /opt/emupipeline/tools/<id>/   | /usr/local/bin/   | yes        |
| user        | ~/.local/opt/emupipeline/tools | ~/.local/bin/     | no         |

"auto" selects:
  - SteamOS → user. Valve tells that what is outside Flatpak can be deleted in an update of the
    system (the root is read-only).
  - Other distributions (Bazzite, Fedora, Arch, Debian…) → system. On Bazzite, /opt points to
    /var/opt and /usr/local to /var/usrlocal: they are writable, and the updates keep them.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from emupipeline.tools.locate import SYSTEM_BIN, SYSTEM_ROOT, binary_path, user_bin, user_root

OS_RELEASE = Path("/etc/os-release")


@dataclass(frozen=True, slots=True)
class OsInfo:
    """Distribution in use, read from /etc/os-release."""

    id: str
    name: str
    id_like: tuple[str, ...]
    atomic: bool  # Fedora Atomic / Bazzite / SteamOS (read-only root)

    @property
    def family(self) -> str:
        """fedora | debian | arch | steamos | other — to recommend the package command."""
        ids = (self.id, *self.id_like)
        if self.id == "steamos":
            return "steamos"
        for family in ("fedora", "debian", "arch"):
            if family in ids or (family == "debian" and "ubuntu" in ids):
                return family
        return "other"


def os_info(path: Path = OS_RELEASE) -> OsInfo:
    """Read /etc/os-release. It never raises."""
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
    """Destination of the installation."""

    kind: str  # system | user | custom
    root: Path  # folder of the tools
    bin_dir: Path  # folder of the links

    @property
    def needs_root(self) -> bool:
        """True if the current user cannot write to the destination."""
        return not (_writable(self.root) and _writable(self.bin_dir))

    def to_dict(self) -> dict[str, object]:
        """Representation for JSON."""
        return {
            "kind": self.kind,
            "root": str(self.root),
            "bin_dir": str(self.bin_dir),
            "needs_root": self.needs_root,
        }


def _writable(path: Path) -> bool:
    """Can the current user make `path` (or write to it, if it exists)?"""
    probe = path
    while not probe.exists():
        if probe.parent == probe:
            return False
        probe = probe.parent
    return os.access(probe, os.W_OK | os.X_OK)


def default_kind(info: OsInfo | None = None) -> str:
    """'user' on SteamOS; 'system' on the other distributions."""
    info = info or os_info()
    return "user" if info.id == "steamos" else "system"


def resolve_prefix(choice: str = "auto", info: OsInfo | None = None) -> Prefix:
    """
    Destination from "auto", "user", or "system".

    Raises:
        ValueError: unknown selection.
    """
    kind = default_kind(info) if choice == "auto" else choice
    if kind == "system":
        return Prefix("system", SYSTEM_ROOT, SYSTEM_BIN)
    if kind == "user":
        return Prefix("user", user_root(), user_bin())
    raise ValueError(f"Unknown destination: {choice!r}. Use auto, user, or system.")


def privilege_helper() -> str | None:
    """
    Program to get root in the graphical interface: `pkexec` (password window of the system). None
    if it does not exist.
    """
    return binary_path("pkexec")


def bin_dir_in_path(bin_dir: Path) -> bool:
    """Is the folder of the links in the PATH? (If not, the terminal does not find the commands.)"""
    parts = [Path(p).expanduser() for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    return any(p == bin_dir for p in parts)
