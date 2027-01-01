"""
Pack what was downloaded from the internet (EVS-WO-008, D25).

Put in one folder the files that EmuPipeline downloaded (the packages of the tools, and the DATs
with their old versions). Add a manifest (source, version, size, and SHA-256 of each file) and the
checksums (`SHA256SUMS`). The folder is a backup, or a batch to send to a different place,
**but this module sends nothing**.

- It gives no license: the README tells that each file keeps the license of its authors.
- The files go in as hard links when the output folder is on the same disk, or as copies. Each
  source is checked again first (SHA-256), and the full pack is checked after (`verify`).
- An output folder that is not empty is refused.
- A symbolic link (file or tool folder) does not go in: it would put in the pack a file from outside
  the folders of downloads and DATs. It is skipped and reported.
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
    """The pack could not be made (or checked); the message tells why."""


@dataclass(frozen=True)
class Item:
    """A file of the pack: its source (`source`), its place (`rel`), and what is known about it."""

    kind: str  # tool | dat | registry
    rel: str  # path in the pack, with /
    source: Path
    sha256: str
    size: int
    meta: dict[str, Any] = field(default_factory=dict)


def pack_name(created: str) -> str:
    """`emupipeline-backup-YYYYMMDD-HHMMSS` from `2026-12-06T12:34:56Z`."""
    stamp = created.replace("-", "").replace(":", "").replace("T", "-").removesuffix("Z")
    return f"emupipeline-backup-{stamp}"


def _tool_locks() -> list[tuple[Path, dict[str, Any] | None]]:
    """Each tools.lock.json that exists (user and system) and its contents; None = unreadable."""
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
    The records of downloads that exist but are not readable (tools and DATs).

    Their files go into the pack in the same way, but without their source.
    """
    bad = [path for path, lock in _tool_locks() if lock is None]
    store = DatStore(dats_root)
    return [*bad, store.lock_path] if store.unreadable() else bad


def _registrations() -> list[tuple[str, dict[str, Any]]]:
    """(tool, record) of each tools.lock.json of the destinations user and system."""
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
        for path in walk_files(tool_dir, recursive=False):  # pragma: no mutate — None and False are the same  # fmt: skip
            if path.suffix == ".part":
                continue  # download that did not end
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
    for path in walk_files(root):  # does not go into a folder that is a link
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
    All that was downloaded (tools and DATs), sorted by the path in the pack.

    Symbolic links are left out; `skipped` (if given) gets a text for each one.
    """
    out: list[str] = [] if skipped is None else skipped
    return sorted([*_tool_items(out), *_dat_items(dats_root, out)], key=lambda i: i.rel)


def _place(source: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, dest)  # same disk: it uses no space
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
    Make the pack in `out` and return the manifest.

    Raises:
        PackError: `out` is not empty, or a file changed after it was listed.
        NotEnoughSpace: it does not fit (calculated for a full copy, with the reserve of the
            system).
    """
    if out.exists() and any(out.iterdir()):
        raise PackError(f"the folder {out} exists and is not empty; select a different name")
    for item in items:  # nothing is placed before all is checked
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
    """Check the pack against its manifest: list what is missing or changed (empty = ok).

    A path of the manifest that goes out of the pack (`..`, absolute) is a problem, not a file to
    check. A file in the pack that is not in the manifest is also reported, also with a hidden name.
    A symbolic link (in the place of a file, or in a folder of the path) is refused: its contents
    would be outside the pack. SHA256SUMS must be exactly what the manifest tells (the README tells
    to check it).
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
    """Symbolic links and files that are not in the manifest (hidden names also) in the pack."""
    problems = []
    own = {MANIFEST, SUMS, README}
    for path in walk_files(out, include_hidden=True, include_links=True):
        rel = path.relative_to(out).as_posix()
        if path.is_symlink():
            if rel not in listed:  # verify reported the listed one already
                problems.append(f"symbolic link: {rel}")
        elif rel not in listed and rel not in own:
            problems.append(f"not in the manifest: {rel}")
    return problems


def _sums_text(entries: list[tuple[str, str]]) -> str:
    """The SHA256SUMS of a list (path, sha256): one line for each file, sorted by path."""
    return "".join(f"{sha}  {rel}\n" for rel, sha in sorted(entries))


def _check_sums(out: Path, entries: list[tuple[str, str]]) -> list[str]:
    """Is the SHA256SUMS of the pack exactly what the manifest tells? (list of problems)"""
    path = out / SUMS
    if path.is_symlink():
        return []  # reported in the scan
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return [f"missing: {SUMS}"]
    except (OSError, ValueError):
        text = None
    return [] if text == _sums_text(entries) else [f"{SUMS} does not agree with the manifest"]


def _manifest_items(manifest: Any, out: Path) -> list[tuple[str, str]]:
    """(path, sha256) of each item; a manifest with an incorrect format is refused."""
    items = manifest.get("items") if isinstance(manifest, dict) else None
    if not isinstance(items, list) or not all(
        isinstance(i, dict) and isinstance(i.get("path"), str) and isinstance(i.get("sha256"), str)
        for i in items
    ):
        raise PackError(f"{out / MANIFEST} does not have the correct format.")
    return [(i["path"], i["sha256"]) for i in items]
