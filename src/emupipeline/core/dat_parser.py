"""
Leitor de DATs XML em streaming (Logiqx e MAME -listxml).

Formatos aceitos:
  - Logiqx / ClrMamePro XML: <datafile><game>…  (No-Intro, Redump, FBNeo)
  - MAME -listxml:           <mame><machine>…

Para cada jogo, devolve os arquivos esperados (<rom>) e as imagens de disco
(<disk>, que no MAME correspondem a arquivos CHD) com tamanho e hashes.

Lê o arquivo aos poucos (iterparse) e descarta cada jogo depois de usá-lo,
então um DAT do MAME com centenas de MB não precisa caber na memória.

O formato texto do ClrMamePro (`clrmamepro ( … )`) não é suportado.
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
    """O arquivo não é um DAT XML válido."""


@dataclass(frozen=True, slots=True)
class DatRom:
    """Um arquivo esperado por um jogo do DAT."""

    name: str
    size: int | None
    crc32: str | None  # 8 dígitos hex minúsculos
    sha1: str | None  # 40 dígitos hex minúsculos
    md5: str | None
    kind: str = "rom"  # "rom" ou "disk" (imagem CHD no MAME)
    status: str = "good"  # good | baddump | nodump | verified
    merge: str | None = None  # nome do arquivo igual no parent (sets merged/split)


@dataclass(slots=True)
class DatGame:
    """Um jogo (ou máquina) do DAT."""

    name: str
    description: str
    cloneof: str | None = None
    romof: str | None = None
    is_bios: bool = False
    sourcefile: str = ""
    year: str = ""  # como está no DAT: "1991", "199?"…
    manufacturer: str = ""  # "Capcom", "Capcom (Romstar license)"…
    roms: list[DatRom] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class DatHeader:
    """Cabeçalho do DAT."""

    name: str
    description: str
    version: str


# ---------------------------------------------------------------------------
# Normalização de hashes
# ---------------------------------------------------------------------------


def norm_crc32(value: str | None) -> str | None:
    """'DEADBEEF' → 'deadbeef'; '1a2b' → '00001a2b'; inválido → None."""
    if not value:
        return None
    v = value.strip().lower()
    return v.zfill(8) if _HEX8.match(v) else None


def norm_sha1(value: str | None) -> str | None:
    """SHA1 em hex minúsculo, ou None se o valor não for um SHA1."""
    if not value:
        return None
    v = value.strip().lower()
    return v if _HEX40.match(v) else None


def norm_md5(value: str | None) -> str | None:
    """MD5 em hex minúsculo, ou None se o valor não for um MD5."""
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
# Leitura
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


NO_GAMES = "não tem nenhum jogo"
_ARCHIVE_MAGIC = (b"PK\x03\x04", b"7z\xbc\xaf\x27\x1c", b"Rar!", b"\x1f\x8b")


def why_not_a_dat(path: Path, detail: object) -> str:
    """Por que o arquivo não é um DAT em XML e o que fazer (`detail`: o erro do leitor)."""
    with path.open("rb") as fh:
        raw = fh.read(512)
    head = raw.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if raw.startswith(_ARCHIVE_MAGIC):
        problem = "está compactado. Extraia o DAT de dentro dele"
    elif not head:
        problem = "está vazio. Baixe de novo"
    elif head.startswith((b"<html", b"<!doctype html")):
        problem = "é uma página da internet, não um DAT. Baixe o arquivo de novo"
    elif head.startswith((b"clrmamepro", b"game (")):
        problem = "está no formato antigo do ClrMamePro (texto). Baixe a versão em XML"
    elif "no element found" in str(detail) or "unclosed token" in str(detail):
        problem = f"está cortado no meio ({detail}). Baixe de novo"
    elif str(detail) == NO_GAMES:
        problem = "não tem nenhum jogo. Confira se é o DAT certo"
    else:
        problem = f"não é um DAT em XML ({detail})"
    return f"{path.name} {problem}."


def iter_dat(path: str | Path) -> Iterator[DatGame]:
    """
    Percorre os jogos de um DAT XML, um por vez.

    Raises:
        DatParseError: o arquivo não é XML válido.
        FileNotFoundError: o arquivo não existe.
    """
    path = Path(path)
    depth = 0
    root: ET.Element | None = None
    try:
        with path.open("rb") as fh:
            for event, elem in ET.iterparse(fh, events=("start", "end")):  # noqa: S314 — XML local; o expat não resolve entidades externas (Python >= 3.7.1)
                if event == "start":
                    if root is None:
                        root = elem
                    depth += 1
                    continue
                depth -= 1
                # Jogos ficam logo abaixo da raiz (profundidade 1 depois do "end").
                if elem.tag in GAME_TAGS and depth == 1:
                    game = _game_from_element(elem)
                    if root is not None:
                        root.clear()  # libera os jogos já lidos
                    if game is not None:
                        yield game
    except ET.ParseError as exc:
        raise DatParseError(why_not_a_dat(path, exc)) from exc


def read_header(path: str | Path) -> DatHeader:
    """
    Lê só o cabeçalho do DAT. Para no primeiro jogo, então é rápido.

    DATs do MAME não têm <header>: o nome vem do atributo `build` da raiz.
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
    """Preenche `state` com os campos do cabeçalho. Para no primeiro jogo."""
    in_header = False
    for event, elem in ET.iterparse(fh, events=("start", "end")):  # noqa: S314 — XML local; o expat não resolve entidades externas (Python >= 3.7.1)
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
