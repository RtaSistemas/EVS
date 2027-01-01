"""
Where each external tool is.

Sequence of the search for an executable:
  1. configuration — tools.<id>.path (if it does not exist: an error, no other search);
  2. installation that EmuPipeline manages (~/.local/opt/emupipeline/tools and
     /opt/emupipeline/tools), read from installed.json;
  3. known manual installations (example: /opt/ffmpeg/ffmpeg, made by scripts);
  4. PATH, with the name and the other names of the executable.

The steps call `binary_path("ffmpeg")`, not `shutil.which("ffmpeg")`. Thus a tool that EmuPipeline
installed operates also without the link in the PATH.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from emupipeline.core.exec import run as run_program
from emupipeline.tools.manifest import TOOLS, Binary, ToolSpec, get_tool, tool_for_binary

SYSTEM_ROOT = Path("/opt/emupipeline/tools")
SYSTEM_BIN = Path("/usr/local/bin")
INSTALLED_FILE = "installed.json"
LOCK_FILE = "tools.lock.json"  # SHA-256 of what was installed (WO-001 T9)
ROOTS_ENV = "EMUPIPELINE_TOOLS_ROOTS"  # list separated by ":" (tests and special cases)


def user_root() -> Path:
    """Managed folder of the user (~/.local/opt/emupipeline/tools)."""
    return Path.home() / ".local" / "opt" / "emupipeline" / "tools"


def user_bin() -> Path:
    """Folder of links of the user (~/.local/bin)."""
    return Path.home() / ".local" / "bin"


def managed_roots() -> list[Path]:
    """Managed folders, from the most specific (user) to the one of the system."""
    env = os.environ.get(ROOTS_ENV)
    if env:
        return [Path(p) for p in env.split(os.pathsep) if p]
    return [user_root(), SYSTEM_ROOT]


def read_installed(root: Path) -> dict[str, Any]:
    """Contents of <root>/installed.json ({"tools": {...}}). Empty if it does not exist or is
    damaged."""
    try:
        data = json.loads((root / INSTALLED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"tools": {}}
    if not isinstance(data, dict) or not isinstance(data.get("tools"), dict):
        return {"tools": {}}
    return data


@dataclass(frozen=True, slots=True)
class Located:
    """Result of the search for an executable."""

    binary: str
    path: Path | None
    origin: str | None  # config | managed | legacy | path | None
    root: Path | None = None  # managed folder, when origin == "managed"
    note: str = ""


@dataclass(slots=True)
class ToolStatus:
    """Status of a tool."""

    tool: ToolSpec
    binaries: dict[str, Located] = field(default_factory=dict)
    version: str | None = None
    version_ok: bool = True
    managed_version: str | None = None  # version recorded in installed.json

    @property
    def found(self) -> bool:
        """True if all the executables of the tool were found."""
        return all(b.path is not None for b in self.binaries.values())

    @property
    def origin(self) -> str | None:
        """Origin of the main executable."""
        return self.binaries[self.tool.primary.name].origin

    @property
    def path(self) -> Path | None:
        """Path of the main executable."""
        return self.binaries[self.tool.primary.name].path


def _is_exec(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _config_value(tool: ToolSpec) -> str | None:
    """tools.<id>.path of the config, if there is one."""
    try:
        from emupipeline.core.config import get_config

        cfg = get_config()
    except (FileNotFoundError, SystemExit, OSError, ValueError):
        return None
    override = cfg.schema.tools.get(tool.id)
    return override.path if override is not None else None


def _configured(binary: Binary, tool: ToolSpec) -> Located | None:
    """
    What tools.<id>.path selects, or None (there is none, or it is the usual name).

    No fallback (D13): what the user selected and does not exist is "not found", with the reason.
    The field is for the main executable. The others of the tool (ffprobe) are searched next to it;
    if they are not there, as usual.
    """
    value = _config_value(tool)
    if not value:
        return None
    main = binary.name == tool.primary.name
    if "/" in value or value.startswith("~"):
        path = Path(value).expanduser()
        if not main:
            path = path.with_name(binary.name)
        found = path if _is_exec(path) else None
        why = f"points to {path}, which does not exist or cannot be executed"
    elif value in (binary.name, *binary.aliases):
        return None
    else:
        which = shutil.which(value) if main else None
        found = Path(which) if which else None
        why = f"is {value}, which is not in the PATH"
    if found is not None:
        return Located(binary.name, found, "config")
    if not main:
        return None
    return Located(binary.name, None, "config", note=f"tools.{tool.id}.path {why}")


def locate(binary: Binary, tool: ToolSpec | None) -> Located:  # noqa: C901, PLR0912 — long function that existed; a split needs tests for each branch (pending)
    """Search for an executable in the sequence config → managed → manual → PATH."""
    names = [binary.name, *binary.aliases]
    note = ""

    if tool is not None:
        configured = _configured(binary, tool)
        if configured is not None:
            return configured

        for root in managed_roots():
            entry = read_installed(root)["tools"].get(tool.id)
            if not isinstance(entry, dict):
                continue
            rel = (entry.get("binaries") or {}).get(binary.name)
            if rel:
                path = root / tool.id / "current" / rel
                if _is_exec(path):
                    return Located(binary.name, path, "managed", root=root)

        for legacy in tool.legacy_paths:
            path = Path(legacy)
            if path.name in names and _is_exec(path):
                return Located(binary.name, path, "legacy")

    for name in names:
        found = shutil.which(name)
        if found:
            return Located(binary.name, Path(found), "path")
    return Located(binary.name, None, None, note=note)


def installed_data_dir(tool_id: str, name: str) -> Path | None:
    """Folder `name` of the installed version of `tool_id` (example: models of upscayl), or None."""
    for root in managed_roots():
        if isinstance(read_installed(root)["tools"].get(tool_id), dict):
            folder = root / tool_id / "current" / name
            if folder.is_dir():
                return folder
    return None


def binary_path(name: str) -> str | None:
    """
    Path of a known executable (ffmpeg, igir, chdman, 7zz…), or None.

    For names that are not in the manifest, use only the PATH.
    """
    tool = tool_for_binary(name)
    if tool is None:
        return shutil.which(name)
    binary = next(b for b in tool.binaries if name in (b.name, *b.aliases))
    found = locate(binary, tool).path
    return str(found) if found else None


def binary_or_name(name: str) -> str:
    """Path of the executable, or its name if it is not found (the error comes at the run)."""
    return binary_path(name) or name


# ---------------------------------------------------------------------------
# Version
# ---------------------------------------------------------------------------

_version_cache: dict[tuple[str, int, int, int], str | None] = {}
_version_lock = threading.Lock()


def read_version(tool: ToolSpec, path: Path) -> str | None:
    """
    Version read from the executable itself. It never raises.

    The cache uses the real file: resolved path (`current` changes the version and not the path),
    date in ns, inode, and size (npm gives the same date to all).
    """
    try:
        st = path.stat()
        key = (str(path.resolve()), st.st_mtime_ns, st.st_ino, st.st_size)
    except (OSError, RuntimeError):
        return None
    with _version_lock:
        if key in _version_cache:
            return _version_cache[key]
    version: str | None = None
    try:
        result = run_program([str(path), *tool.version_args], timeout=15)
        match = re.search(tool.version_regex, (result.stdout or "") + (result.stderr or ""))
        version = match.group(1) if match else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        version = None
    with _version_lock:
        _version_cache[key] = version
    return version


def version_ge(version: str, minimum: str) -> bool:
    """'7.1.2-35' >= '7.0'? Versions that are not readable count as compatible."""

    def parse(s: str) -> tuple[int, ...]:
        return tuple(int(x) for x in re.findall(r"\d+", s)[:3])

    got, need = parse(version), parse(minimum)
    return True if not got else got >= need


def tool_status(tool_id: str, *, with_version: bool = True) -> ToolStatus:
    """Status of a tool: where the executables are, and the version."""
    tool = get_tool(tool_id)
    status = ToolStatus(tool=tool)
    for binary in tool.binaries:
        status.binaries[binary.name] = locate(binary, tool)
    for root in managed_roots():
        entry = read_installed(root)["tools"].get(tool.id)
        if isinstance(entry, dict):
            status.managed_version = str(entry.get("version") or "") or None
            break
    if with_version and status.path is not None:
        status.version = read_version(tool, status.path)
        if status.version and tool.min_version:
            status.version_ok = version_ge(status.version, tool.min_version)
    return status


def missing_tool(tool_id: str) -> str | None:
    """
    Why the tool cannot be used, with the installation instruction (D13); None if it was found.

    Example: "ImageMagick 7 (magick) was not found. Install it with: emupipeline tools install
    imagemagick". For a tool that the program does not install: the command of the system package.
    """
    status = tool_status(tool_id, with_version=False)
    if status.found:
        return None
    tool = status.tool
    missing = ", ".join(name for name, found in status.binaries.items() if found.path is None)
    notes = [f"{found.note.rstrip('.')}." for found in status.binaries.values() if found.note]
    if tool.installable:
        hint = f"Install it with: emupipeline tools install {tool.id}"
    else:
        hint = "Install it with the system: " + "; ".join(tool.packages.values())
    # "chdman (chdman)" would repeat the name: the program is in parentheses only when it is
    # different.
    name = tool.label if missing == tool.label else f"{tool.label} ({missing})"
    return " ".join([f"Cannot find {name}.", *notes, hint])


def all_status(*, with_version: bool = True) -> list[ToolStatus]:
    """Status of all the tools of the manifest."""
    return [tool_status(t.id, with_version=with_version) for t in TOOLS]
