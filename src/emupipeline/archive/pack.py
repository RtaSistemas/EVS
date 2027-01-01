"""
Empacotar o que foi baixado da internet (EVS-WO-008, D25).

Junta, numa pasta, os arquivos que o EmuPipeline buscou (os pacotes baixados das
ferramentas e os DATs, com as versões antigas), com um manifesto (de onde veio cada
um, versão, tamanho, SHA-256) e as somas (`SHA256SUMS`). A pasta serve de backup
ou de lote para enviar a outro lugar, **mas este módulo não envia nada**.

- Não afirma licença nenhuma: o README diz que cada arquivo mantém a dos autores.
- Os arquivos entram por link físico quando a pasta de saída está no mesmo disco, ou
  por cópia; antes de colocar, cada origem é conferida de novo (SHA-256) e o pacote
  inteiro é conferido depois (`verify`).
- Uma pasta de saída que já tem coisa dentro é recusada.
- Link simbólico (arquivo ou pasta de ferramenta) não entra: levaria ao pacote um
  arquivo de fora das pastas de downloads e de DATs. Ele é pulado e relatado.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from emupipeline import __version__
from emupipeline.core import space
from emupipeline.core.hashing import file_sha256
from emupipeline.core.paths import walk_files
from emupipeline.dats.store import LOCK_FILE as DATS_LOCK
from emupipeline.dats.store import DatStore
from emupipeline.tools.installer import cache_dir
from emupipeline.tools.locate import LOCK_FILE as TOOLS_LOCK
from emupipeline.tools.prefix import resolve_prefix

LOCK_WHAT = "creation of a backup pack"
MANIFEST = "MANIFEST.json"
SUMS = "SHA256SUMS"
README = "README.txt"
SCHEMA_VERSION = 1


class PackError(RuntimeError):
    """O pacote não pôde ser feito (ou conferido); a mensagem diz por quê."""


@dataclass(frozen=True)
class Item:
    """Um arquivo do pacote: de onde sai (`source`), onde fica (`rel`) e o que se sabe dele."""

    kind: str  # tool | dat | registry
    rel: str  # caminho dentro do pacote, com /
    source: Path
    sha256: str
    size: int
    meta: dict[str, Any] = field(default_factory=dict)


def pack_name(created: str) -> str:
    """`emupipeline-backup-AAAAMMDD-HHMMSS` a partir de `2026-12-06T12:34:56Z`."""
    stamp = created.replace("-", "").replace(":", "").replace("T", "-").removesuffix("Z")
    return f"emupipeline-backup-{stamp}"


def _tool_locks() -> list[tuple[Path, dict[str, Any] | None]]:
    """Cada tools.lock.json que existe (user e system) e o conteúdo; None = ilegível."""
    locks: list[tuple[Path, dict[str, Any] | None]] = []
    for kind in ("user", "system"):
        path = resolve_prefix(kind).root / TOOLS_LOCK
        if not path.exists():
            continue
        try:
            lock = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            locks.append((path, None))
            continue
        locks.append((path, lock if isinstance(lock, dict) else None))
    return locks


def unreadable_registries(dats_root: Path) -> list[Path]:
    """
    Os registros de download que existem mas não se leem (ferramentas e DATs).

    Os arquivos deles entram no pacote do mesmo jeito, mas sem a origem anotada.
    """
    bad = [path for path, lock in _tool_locks() if lock is None]
    store = DatStore(dats_root)
    return [*bad, store.lock_path] if store.unreadable() else bad


def _registrations() -> list[tuple[str, dict[str, Any]]]:
    """(ferramenta, registro) de cada tools.lock.json dos destinos user e system."""
    return [
        (tool, entry)
        for _, lock in _tool_locks()
        for tool, entry in (lock or {}).items()
        if isinstance(entry, dict)
    ]


def _tool_items(skipped: list[str]) -> list[Item]:
    root = cache_dir()
    if not root.is_dir():
        return []
    registrations = _registrations()
    items = []
    for tool_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        if tool_dir.is_symlink():
            skipped.append(f"tools/{tool_dir.name} (symbolic link)")
            continue
        for path in walk_files(tool_dir, recursive=False):  # pragma: no mutate — None e False são o mesmo  # fmt: skip
            if path.suffix == ".part":
                continue  # download que não terminou
            if path.is_symlink():
                skipped.append(f"tools/{tool_dir.name}/{path.name} (symbolic link)")
                continue
            sha = file_sha256(path)
            match = next(
                (e for t, e in registrations if t == tool_dir.name and e.get("sha256") == sha), None
            )
            meta = {
                "tool": tool_dir.name,
                "version": match.get("version") if match else None,
                "url": match.get("url") if match else None,
                "registered": match is not None,
            }
            items.append(
                Item(
                    "tool",
                    f"tools/{tool_dir.name}/{path.name}",
                    path,
                    sha,
                    path.stat().st_size,
                    meta,
                )
            )
    return items


def _dat_items(root: Path, skipped: list[str]) -> list[Item]:
    if not root.is_dir():
        return []
    entries = {e["path"]: e for e in DatStore(root).entries().values() if "path" in e}
    items = []
    for path in walk_files(root):  # não entra em pasta que é link
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            skipped.append(f"dats/{rel} (symbolic link)")
            continue
        if rel == DATS_LOCK:
            kind, meta = "registry", {}
        else:
            entry = entries.get(rel)
            kind = "dat"
            if entry:
                meta = {
                    "source": entry["source"],
                    "name": entry["name"],
                    "url": entry.get("url"),
                    "dat_version": entry.get("dat_version", ""),
                    "current": True,
                }
            else:
                meta = {"source": rel.partition("/")[0], "current": False}
        items.append(Item(kind, f"dats/{rel}", path, file_sha256(path), path.stat().st_size, meta))
    return items


def collect(dats_root: Path, skipped: list[str] | None = None) -> list[Item]:
    """
    Tudo que foi baixado (ferramentas e DATs), ordenado pelo caminho no pacote.

    Links simbólicos ficam de fora; `skipped` (se dada) recebe um texto para cada um.
    """
    out: list[str] = [] if skipped is None else skipped
    return sorted([*_tool_items(out), *_dat_items(dats_root, out)], key=lambda i: i.rel)


def _place(source: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, dest)  # mesmo disco: não ocupa espaço
    except OSError:
        shutil.copy2(source, dest)


README_TEXT = (
    "EmuPipeline backup\n"
    "==================\n\n"
    "These are files that EmuPipeline downloaded from the internet (tools and DAT files),\n"
    "kept exactly as they were downloaded.\n\n"
    "  MANIFEST.json  where each file came from (URL), its version, size and SHA-256\n"
    "  SHA256SUMS     check them all with:  sha256sum -c SHA256SUMS\n"
    "  tools/         the downloaded packages of external tools (AppImage, tar, zip)\n"
    "  dats/          the DAT files and their older versions (dats/dats.lock.json\n"
    "                 is the registry of what was downloaded and when)\n\n"
    "This pack does not grant any license. Every file keeps the license of its original\n"
    "authors: read them before you share this pack.\n\n"
    "Made by emupipeline {version} on {created}.\n"
)


def _readme(created: str) -> str:
    return README_TEXT.format(version=__version__, created=created)


def build(items: list[Item], out: Path, *, created: str) -> dict[str, Any]:
    """
    Monta o pacote em `out` e devolve o manifesto.

    Raises:
        PackError: `out` já tem coisa, ou um arquivo mudou desde que foi listado.
        NotEnoughSpace: não cabe (a conta é a de uma cópia inteira, com a reserva do sistema).
    """
    if out.exists() and any(out.iterdir()):
        raise PackError(f"the folder {out} exists and is not empty; select a different name")
    for item in items:  # nada é colocado antes de conferir tudo
        if item.source.is_symlink():
            raise PackError(f"{item.source} is a symbolic link; make the pack again")
        if file_sha256(item.source) != item.sha256:
            raise PackError(f"{item.source} changed after it was listed; make the pack again")
    total = sum(i.size for i in items)
    space.require(out.parent, total)
    out.mkdir(parents=True, exist_ok=True)
    for item in items:
        _place(item.source, out / item.rel)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generator": f"emupipeline {__version__}",
        "created": created,
        "items": [
            {"kind": i.kind, "path": i.rel, "sha256": i.sha256, "size": i.size, "meta": i.meta}
            for i in items
        ],
        "totals": {"files": len(items), "bytes": total},
    }
    (out / MANIFEST).write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out / SUMS).write_text(_sums_text([(i.rel, i.sha256) for i in items]), encoding="utf-8")
    (out / README).write_text(_readme(created), encoding="utf-8")
    return manifest


def verify(out: Path) -> list[str]:
    """Confere o pacote contra o próprio manifesto: lista o que sumiu ou mudou (vazia = ok).

    Caminho do manifesto que sai do pacote (`..`, absoluto) é um problema, não um arquivo
    a conferir; arquivo no pacote que o manifesto não lista também aparece ("a mais"),
    inclusive com nome oculto. Link simbólico (no lugar de um arquivo, ou numa pasta do
    caminho) é recusado: o conteúdo estaria fora do pacote. O SHA256SUMS precisa ser
    exatamente o que o manifesto diz (é ele que o README manda conferir).
    """
    try:
        manifest = json.loads((out / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PackError(f"cannot read {out / MANIFEST}: {exc}") from exc
    entries = _manifest_items(manifest, out)
    problems = []
    listed: set[str] = set()
    base = out.resolve()
    for rel, sha in entries:
        parts = PurePosixPath(rel)
        if parts.is_absolute() or ".." in parts.parts:
            problems.append(f"not in the pack: {rel}")
            continue
        listed.add(parts.as_posix())
        path = out / rel
        if path.is_symlink() or not path.resolve().is_relative_to(base):
            problems.append(f"symbolic link: {rel}")
        elif not path.is_file():
            problems.append(f"missing: {rel}")
        elif file_sha256(path) != sha:
            problems.append(f"changed: {rel}")
    return problems + _check_sums(out, entries) + _unexpected(out, listed)


def _unexpected(out: Path, listed: set[str]) -> list[str]:
    """Links simbólicos e arquivos a mais (nomes ocultos também) dentro do pacote."""
    problems = []
    own = {MANIFEST, SUMS, README}
    for path in walk_files(out, include_hidden=True, include_links=True):
        rel = path.relative_to(out).as_posix()
        if path.is_symlink():
            if rel not in listed:  # o listado já foi acusado no verify
                problems.append(f"symbolic link: {rel}")
        elif rel not in listed and rel not in own:
            problems.append(f"not in the manifest: {rel}")
    return problems


def _sums_text(entries: list[tuple[str, str]]) -> str:
    """O SHA256SUMS de uma lista (caminho, sha256): uma linha por arquivo, pelo caminho."""
    return "".join(f"{sha}  {rel}\n" for rel, sha in sorted(entries))


def _check_sums(out: Path, entries: list[tuple[str, str]]) -> list[str]:
    """O SHA256SUMS do pacote é exatamente o que o manifesto diz? (lista de problemas)"""
    path = out / SUMS
    if path.is_symlink():
        return []  # acusado na varredura
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return [f"missing: {SUMS}"]
    except (OSError, ValueError):
        text = None
    return [] if text == _sums_text(entries) else [f"{SUMS} does not agree with the manifest"]


def _manifest_items(manifest: Any, out: Path) -> list[tuple[str, str]]:
    """(caminho, sha256) de cada item; manifesto fora do formato é recusado."""
    items = manifest.get("items") if isinstance(manifest, dict) else None
    if not isinstance(items, list) or not all(
        isinstance(i, dict) and isinstance(i.get("path"), str) and isinstance(i.get("sha256"), str)
        for i in items
    ):
        raise PackError(f"{out / MANIFEST} does not have the correct format.")
    return [(i["path"], i["sha256"]) for i in items]
