"""
Streaming reader of XML DATs (Logiqx and MAME -listxml).

Accepted formats:
  - Logiqx / ClrMamePro XML: <datafile><game>…  (No-Intro, Redump, FBNeo)
  - MAME -listxml:           <mame><machine>…

For each game, it gives the expected files (<rom>) and the disk images (<disk>, which are CHD files
in MAME) with size and hashes.

It reads the file in parts (iterparse) and discards each game after its use. Thus a DAT of MAME with
hundreds of MB does not have to fit in the memory.

The text format of ClrMamePro (`clrmamepro ( … )`) is not supported.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    from collections.abc import Iterator

GAME_TAGS = frozenset({"game", "machine"})

_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_HEX32 = re.compile(r"^[0-9a-f]{32}$")
_HEX8 = re.compile(r"^[0-9a-f]{1,8}$")


class DatParseError(ValueError):
    """The file is not a correct XML DAT."""


@dataclass(frozen=True, slots=True)
class DatRom:
    """A file that a game of the DAT expects."""

    name: str
    size: int | None
    crc32: str | None  # 8 hex digits in lowercase
    sha1: str | None  # 40 hex digits in lowercase
    md5: str | None
    kind: str = "rom"  # "rom" or "disk" (CHD image in MAME)
    status: str = "good"  # good | baddump | nodump | verified
    merge: str | None = None  # name of the equal file in the parent (merged/split sets)


@dataclass(slots=True)
class DatGame:
    """A game (or machine) of the DAT."""

    name: str
    description: str
    cloneof: str | None = None
    romof: str | None = None
    is_bios: bool = False
    sourcefile: str = ""
    year: str = ""  # as in the DAT: "1991", "199?"…
    manufacturer: str = ""  # "Capcom", "Capcom (Romstar license)"…
    roms: list[DatRom] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class DatHeader:
    """Header of the DAT."""

    name: str
    description: str
    version: str


# ---------------------------------------------------------------------------
# Normalization of hashes
# ---------------------------------------------------------------------------


def norm_crc32(value: str | None) -> str | None:
    """'DEADBEEF' → 'deadbeef'; '1a2b' → '00001a2b'; incorrect → None."""
    if not value:
        return None
    v = value.strip().lower()
    return v.zfill(8) if _HEX8.match(v) else None


def norm_sha1(value: str | None) -> str | None:
    """SHA1 in lowercase hex, or None if the value is not a SHA1."""
    if not value:
        return None
    v = value.strip().lower()
    return v if _HEX40.match(v) else None


def norm_md5(value: str | None) -> str | None:
    """MD5 in lowercase hex, or None if the value is not an MD5."""
    if not value:
        return None
    v = value.strip().lower()
    return v if _HEX32.match(v) else None


def _size(value: str | None) -> int | None:
    if not value:
        return None
    try:
        n = int(value.strip(), 0) if value.strip().startswith("0x") else int(value.strip())
    except ValueError:
        return None
    return n if n >= 0 else None


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------


def _game_from_element(elem: ET.Element) -> DatGame | None:
    name = elem.get("name")
    if not name:
        return None
    desc_el = elem.find("description")
    description = (desc_el.text or "").strip() if desc_el is not None else ""
    game = DatGame(
        name=name,
        description=description or name,
        cloneof=elem.get("cloneof") or None,
        romof=elem.get("romof") or None,
        is_bios=elem.get("isbios", "no") == "yes",
        sourcefile=elem.get("sourcefile", ""),
        year=(elem.findtext("year") or "").strip(),
        manufacturer=(elem.findtext("manufacturer") or "").strip(),
    )
    for child in elem:
        if child.tag not in ("rom", "disk"):
            continue
        rom_name = child.get("name")
        if not rom_name:
            continue
        game.roms.append(
            DatRom(
                name=rom_name,
                size=_size(child.get("size")) if child.tag == "rom" else None,
                crc32=norm_crc32(child.get("crc")) if child.tag == "rom" else None,
                sha1=norm_sha1(child.get("sha1")),
                md5=norm_md5(child.get("md5")),
                kind=child.tag,
                status=child.get("status", "good"),
                merge=child.get("merge") or None,
            )
        )
    return game


NO_GAMES = "has no games"
_ARCHIVE_MAGIC = (b"PK\x03\x04", b"7z\xbc\xaf\x27\x1c", b"Rar!", b"\x1f\x8b")


def why_not_a_dat(path: Path, detail: object) -> str:
    """Why the file is not an XML DAT, and what to do (`detail`: the error of the reader)."""
    with path.open("rb") as fh:
        raw = fh.read(512)
    head = raw.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if raw.startswith(_ARCHIVE_MAGIC):
        problem = "is compressed. Extract the DAT from it"
    elif not head:
        problem = "is empty. Download it again"
    elif head.startswith((b"<html", b"<!doctype html")):
        problem = "is a web page, not a DAT. Download the file again"
    elif head.startswith((b"clrmamepro", b"game (")):
        problem = "is in the old ClrMamePro format (text). Download the XML version"
    elif "no element found" in str(detail) or "unclosed token" in str(detail):
        problem = f"is not complete ({detail}). Download it again"
    elif str(detail) == NO_GAMES:
        problem = "has no games. Make sure that it is the correct DAT"
    else:
        problem = f"is not an XML DAT ({detail})"
    return f"{path.name} {problem}."


def iter_dat(path: str | Path) -> Iterator[DatGame]:
    """
    Go through the games of an XML DAT, one at a time.

    Raises:
        DatParseError: the file is not correct XML.
        FileNotFoundError: the file does not exist.
    """
    path = Path(path)
    depth = 0
    root: ET.Element | None = None
    try:
        with path.open("rb") as fh:
            for event, elem in ET.iterparse(fh, events=("start", "end")):  # noqa: S314 — local XML; expat does not resolve external entities (Python >= 3.7.1)
                if event == "start":
                    if root is None:
                        root = elem
                    depth += 1
                    continue
                depth -= 1
                # Games are immediately below the root (depth 1 after the "end").
                if elem.tag in GAME_TAGS and depth == 1:
                    game = _game_from_element(elem)
                    if root is not None:
                        root.clear()  # releases the games that were read
                    if game is not None:
                        yield game
    except ET.ParseError as exc:
        raise DatParseError(why_not_a_dat(path, exc)) from exc


def read_header(path: str | Path) -> DatHeader:
    """
    Read only the header of the DAT. It stops at the first game, thus it is quick.

    DATs of MAME have no <header>: the name comes from the attribute `build` of the root.
    """
    path = Path(path)
    state = {"name": "", "description": "", "version": "", "build": ""}
    try:
        with path.open("rb") as fh:
            _scan_header(fh, state)
    except ET.ParseError as exc:
        raise DatParseError(why_not_a_dat(path, exc)) from exc

    name, version = state["name"], state["version"]
    if not name and state["build"]:
        name = "MAME"
        version = version or state["build"]
    name = name or path.stem
    return DatHeader(name=name, description=state["description"] or name, version=version)


def _scan_header(fh: BinaryIO, state: dict[str, str]) -> None:
    """Put the fields of the header in `state`. It stops at the first game."""
    in_header = False
    for event, elem in ET.iterparse(fh, events=("start", "end")):  # noqa: S314 — local XML; expat does not resolve external entities (Python >= 3.7.1)
        if event == "start":
            if elem.tag in ("datafile", "mame") and not state["build"]:
                state["build"] = elem.get("build", "")
            elif elem.tag == "header":
                in_header = True
            elif elem.tag in GAME_TAGS:
                return
            continue
        if elem.tag == "header":
            return
        if in_header and elem.tag in ("name", "n"):
            state["name"] = (elem.text or "").strip()
        elif in_header and elem.tag in ("description", "version"):
            state[elem.tag] = (elem.text or "").strip()
