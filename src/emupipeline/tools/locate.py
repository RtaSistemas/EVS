"""
Onde está cada ferramenta externa.

Ordem de busca de um executável:
  1. configuração — tools.<id>.path (se não existir: erro, sem procurar outro);
  2. instalação gerenciada pelo EmuPipeline (~/.local/opt/emupipeline/tools e
     /opt/emupipeline/tools), lida de installed.json;
  3. instalações manuais conhecidas (ex.: /opt/ffmpeg/ffmpeg, feitas por scripts);
  4. PATH, com o nome e os apelidos do executável.

Os steps chamam `binary_path("ffmpeg")` em vez de `shutil.which("ffmpeg")`.
Assim uma ferramenta instalada pelo EmuPipeline funciona mesmo sem o link no PATH.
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
LOCK_FILE = "tools.lock.json"  # SHA-256 do que foi instalado (WO-001 T9)
ROOTS_ENV = "EMUPIPELINE_TOOLS_ROOTS"  # lista separada por ":" (testes e casos especiais)


def user_root() -> Path:
    """Pasta gerenciada do usuário (~/.local/opt/emupipeline/tools)."""
    return Path.home() / ".local" / "opt" / "emupipeline" / "tools"


def user_bin() -> Path:
    """Pasta de links do usuário (~/.local/bin)."""
    return Path.home() / ".local" / "bin"


def managed_roots() -> list[Path]:
    """Pastas gerenciadas, da mais específica (usuário) para a do sistema."""
    env = os.environ.get(ROOTS_ENV)
    if env:
        return [Path(p) for p in env.split(os.pathsep) if p]
    return [user_root(), SYSTEM_ROOT]


def read_installed(root: Path) -> dict[str, Any]:
    """Conteúdo de <root>/installed.json ({"tools": {...}}). Vazio se não existir ou estiver ruim."""
    try:
        data = json.loads((root / INSTALLED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"tools": {}}
    if not isinstance(data, dict) or not isinstance(data.get("tools"), dict):
        return {"tools": {}}
    return data


@dataclass(frozen=True, slots=True)
class Located:
    """Resultado da busca por um executável."""

    binary: str
    path: Path | None
    origin: str | None  # config | managed | legacy | path | None
    root: Path | None = None  # pasta gerenciada, quando origin == "managed"
    note: str = ""


@dataclass(slots=True)
class ToolStatus:
    """Situação de uma ferramenta."""

    tool: ToolSpec
    binaries: dict[str, Located] = field(default_factory=dict)
    version: str | None = None
    version_ok: bool = True
    managed_version: str | None = None  # versão registrada em installed.json

    @property
    def found(self) -> bool:
        """True se todos os executáveis da ferramenta foram achados."""
        return all(b.path is not None for b in self.binaries.values())

    @property
    def origin(self) -> str | None:
        """Origem do executável principal."""
        return self.binaries[self.tool.primary.name].origin

    @property
    def path(self) -> Path | None:
        """Caminho do executável principal."""
        return self.binaries[self.tool.primary.name].path


def _is_exec(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _config_value(tool: ToolSpec) -> str | None:
    """tools.<id>.path do config, se houver."""
    try:
        from emupipeline.core.config import get_config

        cfg = get_config()
    except (FileNotFoundError, SystemExit, OSError, ValueError):
        return None
    override = cfg.schema.tools.get(tool.id)
    return override.path if override is not None else None


def _configured(binary: Binary, tool: ToolSpec) -> Located | None:
    """
    O que tools.<id>.path escolhe, ou None (não há, ou é o nome de sempre).

    Sem fallback (D13): o que o usuário escolheu e não existe é "não achado", com o motivo.
    O campo é do executável principal. Os outros da ferramenta (ffprobe) são procurados ao
    lado dele; se não estão lá, como sempre.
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


def locate(binary: Binary, tool: ToolSpec | None) -> Located:  # noqa: C901, PLR0912 — função longa já existente; dividir pede testes por ramo (pendente)
    """Procura um executável na ordem config → gerenciada → manual → PATH."""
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
    """Pasta `name` da versão instalada de `tool_id` (ex.: modelos do upscayl), ou None."""
    for root in managed_roots():
        if isinstance(read_installed(root)["tools"].get(tool_id), dict):
            folder = root / tool_id / "current" / name
            if folder.is_dir():
                return folder
    return None


def binary_path(name: str) -> str | None:
    """
    Caminho de um executável conhecido (ffmpeg, igir, chdman, 7zz…), ou None.

    Para nomes fora do manifesto, usa só o PATH.
    """
    tool = tool_for_binary(name)
    if tool is None:
        return shutil.which(name)
    binary = next(b for b in tool.binaries if name in (b.name, *b.aliases))
    found = locate(binary, tool).path
    return str(found) if found else None


def binary_or_name(name: str) -> str:
    """Caminho do executável, ou o próprio nome se não for achado (o erro aparece ao rodar)."""
    return binary_path(name) or name


# ---------------------------------------------------------------------------
# Versão
# ---------------------------------------------------------------------------

_version_cache: dict[tuple[str, int, int, int], str | None] = {}
_version_lock = threading.Lock()


def read_version(tool: ToolSpec, path: Path) -> str | None:
    """
    Versão lida do próprio executável. Nunca levanta.

    Cache pelo arquivo de verdade: caminho resolvido (`current` muda de versão sem
    mudar o caminho), data em ns, inode e tamanho (o npm dá a todos a mesma data).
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
    """'7.1.2-35' >= '7.0'? Versões que não dá para ler contam como compatíveis."""

    def parse(s: str) -> tuple[int, ...]:
        return tuple(int(x) for x in re.findall(r"\d+", s)[:3])

    got, need = parse(version), parse(minimum)
    return True if not got else got >= need


def tool_status(tool_id: str, *, with_version: bool = True) -> ToolStatus:
    """Situação de uma ferramenta: onde estão os executáveis e qual a versão."""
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
    Por que a ferramenta não pode ser usada, com a instrução de instalação (D13); None se achada.

    Ex.: "ImageMagick 7 (magick) não encontrado. Instale com: emupipeline tools install
    imagemagick". Ferramenta que o programa não instala: o comando do pacote do sistema.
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
    # "chdman (chdman)" repetiria o nome: o binário só entre parênteses quando é outro.
    name = tool.label if missing == tool.label else f"{tool.label} ({missing})"
    return " ".join([f"Cannot find {name}.", *notes, hint])


def all_status(*, with_version: bool = True) -> list[ToolStatus]:
    """Situação de todas as ferramentas do manifesto."""
    return [tool_status(t.id, with_version=with_version) for t in TOOLS]
