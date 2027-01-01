"""
Identificação do conteúdo de um arquivo sem modificá-lo.

Cada tipo de arquivo tem o jeito mais barato de saber o que tem dentro:

| Tipo | Como | Custo |
|---|---|---|
| zip | diretório central: nome, tamanho e CRC32 de cada arquivo interno | só lê o índice |
| 7z  | `7z l -slt`: nome, tamanho e CRC32 | só lê o índice (precisa do 7-Zip) |
| CHD | cabeçalho: SHA1 do conteúdo (o mesmo que o DAT do MAME usa em <disk>) | 124 bytes |
| cue, gdi | hash + lista dos arquivos que formam o jogo | lê um texto pequeno |
| m3u | lista dos discos do jogo | lê um texto pequeno |
| ROM crua | CRC32 + SHA1 do arquivo inteiro | lê o arquivo todo |
| RVZ, CSO, WBFS… | impressão digital rápida (início + fim) | 2 MB |

Arquivos grandes demais (acima de `full_hash_max_mb`) recebem só a impressão
digital rápida, a menos que se peça hash completo. A impressão digital serve
para achar o mesmo arquivo em dois lugares, mas não casa com um DAT.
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
INDEX_EXTS = frozenset({".cue", ".gdi"})  # aparecem nos DATs da Redump
PLAYLIST_EXTS = frozenset({".m3u"})  # lista de discos; não aparece em DATs
CHD_EXTS = frozenset({".chd"})
# Formatos comprimidos ou cifrados cujo hash não bate com o DAT original.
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

# Nunca são ROMs: imagens, vídeos, textos, saves, metadados de frontends.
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
    """Um arquivo dentro de um zip ou 7z."""

    name: str
    size: int
    crc32: str | None
    sha1: str | None = None


@dataclass(slots=True)
class FileReport:
    """O que se descobriu sobre um arquivo."""

    kind: str  # archive | chd | index | playlist | opaque | raw
    crc32: str | None = None
    sha1: str | None = None
    fingerprint: str | None = None  # impressão digital rápida (não casa com DAT)
    hash_quality: str = "none"  # full | header | quick | none
    hashed_bytes: int = 0
    members: list[Member] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)  # arquivos citados por cue/gdi/m3u
    error: str | None = None


def is_cartridge_image(name: str) -> bool:
    """Cartucho do PICO-8: é um PNG, mas é o jogo."""
    return name.lower().endswith(".p8.png")


def kind_of(path: Path) -> str:
    """Tipo do arquivo pela extensão."""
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


def identify(path: Path, *, full_hash_max_bytes: int, force_full: bool = False) -> FileReport:  # noqa: PLR0911 — função longa já existente; dividir pede testes por ramo (pendente)
    """
    Identifica um arquivo. Nunca levanta exceção: erros vão em `FileReport.error`.

    Args:
        full_hash_max_bytes: acima deste tamanho, usa a impressão digital rápida.
        force_full: calcula o hash completo mesmo de arquivos grandes.
    """
    kind = kind_of(path)
    try:
        if kind == "archive":
            report = _read_zip(path) if path.suffix.lower() == ".zip" else _read_7z(path)
            if report.error is None:
                return report
            # Sem índice legível: identifica o arquivo como um todo.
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
    except Exception as exc:  # noqa: BLE001 — contrato: nunca levanta; um zip com nome inválido derrubava a varredura inteira
        return FileReport(kind=kind, error=f"{type(exc).__name__}: {exc}")


def _hash_policy(path: Path, full_hash_max_bytes: int, force_full: bool) -> FileReport:
    quick = not force_full and path.stat().st_size > full_hash_max_bytes
    return _hash_file(path, quick=quick)


# ---------------------------------------------------------------------------
# Hash de arquivo
# ---------------------------------------------------------------------------


def _hash_file(path: Path, *, quick: bool) -> FileReport:
    """CRC32 + SHA1 do arquivo inteiro, ou impressão digital rápida."""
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
    # A rápida também: noutro dispositivo o mesmo arquivo pode ter só ela (catalog diff).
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
# Contêineres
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
    """Caminho do 7-Zip (7zz, 7z ou 7za), se instalado."""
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
    """Lê a saída de `7z l -slt -ba` (blocos `Chave = valor` separados por linha vazia)."""
    members: list[Member] = []
    block: dict[str, str] = {}

    def flush() -> None:
        name = block.get("Path")
        is_dir = block.get("Folder") == "+" or block.get("Attributes", "").startswith("D")
        is_archive_header = "Type" in block  # bloco que descreve o próprio .7z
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


# Posição do SHA1 "combinado" (dados + metadados) no cabeçalho de cada versão.
# É o SHA1 que os DATs do MAME guardam em <disk sha1="…">.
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
# Jogos com vários arquivos
# ---------------------------------------------------------------------------


def read_index_refs(path: Path) -> list[str]:
    """
    Arquivos citados por um .cue, .gdi ou .m3u, relativos à pasta do índice.

    Caminhos com barra invertida (Windows) são convertidos.
    """
    # surrogateescape: nome de faixa em Latin-1 fica igual ao nome do arquivo no disco.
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
