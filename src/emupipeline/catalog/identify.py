"""
Identification of the contents of a file, without a change to it.

Each type of file has the quickest way to know its contents:

| Type | How | Cost |
|---|---|---|
| zip | central directory: name, size, and CRC32 of each internal file | reads only the index |
| 7z  | `7z l -slt`: name, size, and CRC32 | reads only the index (needs 7-Zip) |
| CHD | header: SHA1 of the contents (the one that the DAT of MAME has in <disk>) | 124 bytes |
| cue, gdi | hash + list of the files of the game | reads a small text |
| m3u | list of the discs of the game | reads a small text |
| raw ROM | CRC32 + SHA1 of the full file | reads the full file |
| RVZ, CSO, WBFS… | quick fingerprint (start + end) | 2 MB |

Files that are too large (above `full_hash_max_mb`) get only the quick fingerprint, unless the full
hash is requested. The fingerprint finds the same file in two places, but it does not agree with a
DAT.
"""

from __future__ import annotations

import struct
import subprocess
import zipfile
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from emupipeline.core.exec import run as run_program
from emupipeline.core.hashing import crc32_sha1, quick_fingerprint

if TYPE_CHECKING:
    from pathlib import Path

QUICK_SPAN = 1024 * 1024

ARCHIVE_EXTS = frozenset({".zip", ".7z"})
INDEX_EXTS = frozenset({".cue", ".gdi"})  # they are in the DATs of Redump
PLAYLIST_EXTS = frozenset({".m3u"})  # list of discs; it is not in DATs
CHD_EXTS = frozenset({".chd"})
# Compressed or encrypted formats: their hash does not agree with the original DAT.
OPAQUE_EXTS = frozenset(
    {
        ".rvz",
        ".wia",
        ".wbfs",
        ".gcz",
        ".ciso",
        ".cso",
        ".zso",
        ".jso",
        ".dax",
        ".pbp",
        ".nsp",
        ".nsz",
        ".xci",
        ".xcz",
        ".wua",
        ".wux",
        ".rar",
        ".ecm",
    }
)

# Never ROMs: pictures, videos, texts, saves, metadata of frontends.
DEFAULT_IGNORE_EXTS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".bmp",
        ".svg",
        ".ico",
        ".jxl",
        ".mp4",
        ".mkv",
        ".avi",
        ".mov",
        ".webm",
        ".flv",
        ".wmv",
        ".mp3",
        ".ogg",
        ".flac",
        ".wav",
        ".txt",
        ".nfo",
        ".pdf",
        ".htm",
        ".html",
        ".xml",
        ".json",
        ".yaml",
        ".yml",
        ".ini",
        ".cfg",
        ".conf",
        ".log",
        ".db",
        ".sqlite",
        ".lnk",
        ".url",
        ".desktop",
        ".srm",
        ".sav",
        ".state",
        ".auto",
        ".mcr",
        ".rtc",
        ".dsv",
        ".eep",
        ".fla",
        ".pickle",
        ".part",
        ".tmp",
        ".ds_store",
    }
)

DEFAULT_IGNORE_DIRS = frozenset(
    {
        "media",
        "downloaded_media",
        "images",
        "videos",
        "manuals",
        "snap",
        "snaps",
        "screenshots",
        "boxart",
        "covers",
        "marquees",
        "wheel",
        "titles",
        "fanart",
        "saves",
        "states",
        "savestates",
        "cheats",
        "__macosx",
        "lost+found",
        "$recycle.bin",
        "system volume information",
    }
)


@dataclass(frozen=True, slots=True)
class Member:
    """A file in a zip or 7z."""

    name: str
    size: int
    crc32: str | None
    sha1: str | None = None


@dataclass(slots=True)
class FileReport:
    """What was found about a file."""

    kind: str  # archive | chd | index | playlist | opaque | raw
    crc32: str | None = None
    sha1: str | None = None
    fingerprint: str | None = None  # quick fingerprint (does not agree with a DAT)
    hash_quality: str = "none"  # full | header | quick | none
    hashed_bytes: int = 0
    members: list[Member] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)  # files named by cue/gdi/m3u
    error: str | None = None


def is_cartridge_image(name: str) -> bool:
    """PICO-8 cartridge: it is a PNG, but it is the game."""
    return name.lower().endswith(".p8.png")


def kind_of(path: Path) -> str:
    """Type of the file from its extension."""
    ext = path.suffix.lower()
    if ext in ARCHIVE_EXTS:
        return "archive"
    if ext in CHD_EXTS:
        return "chd"
    if ext in INDEX_EXTS:
        return "index"
    if ext in PLAYLIST_EXTS:
        return "playlist"
    if ext in OPAQUE_EXTS:
        return "opaque"
    return "raw"


def identify(path: Path, *, full_hash_max_bytes: int, force_full: bool = False) -> FileReport:  # noqa: PLR0911 — long function that existed; a split needs tests for each branch (pending)
    """
    Identify a file. It never raises an exception: errors go to `FileReport.error`.

    Args:
        full_hash_max_bytes: above this size, use the quick fingerprint.
        force_full: calculate the full hash also for large files.
    """
    kind = kind_of(path)
    try:
        if kind == "archive":
            report = _read_zip(path) if path.suffix.lower() == ".zip" else _read_7z(path)
            if report.error is None:
                return report
            # No readable index: identify the file as one unit.
            fallback = _hash_policy(path, full_hash_max_bytes, force_full)
            fallback.kind = "archive"
            fallback.error = report.error
            return fallback
        if kind == "chd":
            return _read_chd(path)
        if kind == "index":
            report = _hash_file(path, quick=False)
            report.kind = "index"
            report.refs = read_index_refs(path)
            return report
        if kind == "playlist":
            return FileReport(kind="playlist", refs=read_index_refs(path))
        if kind == "opaque":
            report = _hash_file(path, quick=not force_full)
            report.kind = "opaque"
            return report
        report = _hash_policy(path, full_hash_max_bytes, force_full)
        report.kind = "raw"
        return report
    except Exception as exc:  # noqa: BLE001 — contract: it never raises; a zip with an incorrect name stopped the full scan
        return FileReport(kind=kind, error=f"{type(exc).__name__}: {exc}")


def _hash_policy(path: Path, full_hash_max_bytes: int, force_full: bool) -> FileReport:
    quick = not force_full and path.stat().st_size > full_hash_max_bytes
    return _hash_file(path, quick=quick)


# ---------------------------------------------------------------------------
# Hash of a file
# ---------------------------------------------------------------------------


def _hash_file(path: Path, *, quick: bool) -> FileReport:
    """CRC32 + SHA1 of the full file, or the quick fingerprint."""
    size = path.stat().st_size
    if quick and size > 2 * QUICK_SPAN:
        fingerprint, hashed = quick_fingerprint(path, span=QUICK_SPAN)
        return FileReport(
            kind="raw",
            fingerprint=fingerprint,
            hash_quality="quick",
            hashed_bytes=hashed,
        )

    crc, sha1, read = crc32_sha1(path)
    # The quick one also: on a different device the same file can have only this one (catalog diff).
    both = size > 2 * QUICK_SPAN
    return FileReport(
        kind="raw",
        fingerprint=quick_fingerprint(path, span=QUICK_SPAN)[0] if both else None,
        crc32=crc,
        sha1=sha1,
        hash_quality="full",
        hashed_bytes=read,
    )


# ---------------------------------------------------------------------------
# Containers
# ---------------------------------------------------------------------------


def _read_zip(path: Path) -> FileReport:
    try:
        with zipfile.ZipFile(path) as zf:
            members = [
                Member(name=info.filename, size=info.file_size, crc32=f"{info.CRC:08x}")
                for info in zf.infolist()
                if not info.is_dir()
            ]
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError) as exc:
        return FileReport(kind="archive", error=f"cannot read the zip: {exc}")
    return FileReport(kind="archive", members=members, hash_quality="header")


def seven_zip_binary() -> str | None:
    """Path of 7-Zip (7zz, 7z, or 7za), if it is installed."""
    from emupipeline.tools.locate import binary_path

    return binary_path("7zz")


def _read_7z(path: Path) -> FileReport:
    binary = seven_zip_binary()
    if binary is None:
        return FileReport(kind="archive", error="7-Zip is not installed (7z/7zz)")
    try:
        result = run_program([binary, "l", "-slt", "-ba", str(path)], timeout=120)
    except subprocess.TimeoutExpired:
        return FileReport(kind="archive", error="7z took too much time to list the files")
    if result.returncode != 0:
        tail = (result.stderr or result.stdout).strip().splitlines()[-1:] or ["?"]
        return FileReport(kind="archive", error=f"7z failed: {tail[0]}")
    return FileReport(
        kind="archive", members=parse_7z_listing(result.stdout), hash_quality="header"
    )


def parse_7z_listing(text: str) -> list[Member]:
    """Read the output of `7z l -slt -ba` (blocks of `Key = value` with an empty line between them)."""
    members: list[Member] = []
    block: dict[str, str] = {}

    def flush() -> None:
        name = block.get("Path")
        is_dir = block.get("Folder") == "+" or block.get("Attributes", "").startswith("D")
        is_archive_header = "Type" in block  # block that describes the .7z
        if name and not is_dir and not is_archive_header and block.get("Size", "").isdigit():
            crc = block.get("CRC", "").strip().lower()
            members.append(
                Member(name=name, size=int(block["Size"]), crc32=crc.zfill(8) if crc else None)
            )
        block.clear()

    for line in text.splitlines():
        if not line.strip():
            flush()
            continue
        key, sep, value = line.partition(" = ")
        if sep:
            block[key.strip()] = value.strip()
    flush()
    return members


# Position of the "combined" SHA1 (data + metadata) in the header of each version.
# It is the SHA1 that the DATs of MAME have in <disk sha1="…">.
_CHD_SHA1_OFFSET = {3: 80, 4: 48, 5: 84}


def _read_chd(path: Path) -> FileReport:
    with path.open("rb") as fh:
        header = fh.read(124)
    if len(header) < 16 or header[:8] != b"MComprHD":
        return FileReport(kind="chd", error="not a CHD (the header is not valid)")
    length, version = struct.unpack(">II", header[8:16])
    offset = _CHD_SHA1_OFFSET.get(version)
    if offset is None or len(header) < offset + 20 or length < offset + 20:
        return FileReport(kind="chd", error=f"this CHD version is not supported: {version}")
    digest = header[offset : offset + 20]
    sha1 = None if digest == b"\0" * 20 else digest.hex()
    return FileReport(kind="chd", sha1=sha1, hash_quality="header" if sha1 else "none")


# ---------------------------------------------------------------------------
# Games with more than one file
# ---------------------------------------------------------------------------


def read_index_refs(path: Path) -> list[str]:
    """
    Files named by a .cue, .gdi, or .m3u, relative to the folder of the index.

    Paths with a backslash (Windows) are converted.
    """
    # surrogateescape: the name of a track in latin-1 is equal to the name of the file on the disk.
    text = path.read_text(encoding="utf-8", errors="surrogateescape")
    ext = path.suffix.lower()
    refs: list[str] = []
    if ext == ".cue":
        for line in text.splitlines():
            line = line.strip()
            if line.upper().startswith("FILE "):
                rest = line[5:].strip()
                name = rest[1:].split('"', 1)[0] if rest.startswith('"') else rest.rsplit(" ", 1)[0]
                refs.append(name)
    elif ext == ".gdi":
        for line in text.splitlines()[1:]:
            parts = line.strip()
            if not parts:
                continue
            if '"' in parts:
                refs.append(parts.split('"')[1])
            else:
                tokens = parts.split()
                if len(tokens) >= 5:
                    refs.append(tokens[4])
    elif ext == ".m3u":
        refs = [
            ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")
        ]
    return [r.replace("\\", "/") for r in refs if r]
