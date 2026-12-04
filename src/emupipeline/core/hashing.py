"""
Hash de arquivo: o único lugar do projeto que lê um arquivo para calcular hash
(EVS-WO-003, D14).

Leitura em blocos de 1 MB, sem carregar o arquivo inteiro na memória.
"""

from __future__ import annotations

import hashlib
import zlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

CHUNK = 1024 * 1024


def file_digest(path: Path, algo: str = "sha256") -> str:
    """Hash hexadecimal do conteúdo inteiro (`sha256`, `sha512`, `sha1`, `md5`…)."""
    try:
        h = hashlib.new(algo, usedforsecurity=False)
    except ValueError as exc:
        raise ValueError(f"algoritmo de hash desconhecido: {algo!r}") from exc
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def file_sha256(path: Path) -> str:
    """SHA-256 do conteúdo inteiro."""
    return file_digest(path, "sha256")


def crc32_sha1(path: Path) -> tuple[str, str, int]:
    """CRC32 e SHA-1 numa leitura só (o que os DATs registram). Devolve também o tamanho lido."""
    sha1 = hashlib.sha1(usedforsecurity=False)
    crc = 0
    size = 0
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            sha1.update(chunk)
            crc = zlib.crc32(chunk, crc)
            size += len(chunk)
    return f"{crc & 0xFFFFFFFF:08x}", sha1.hexdigest(), size


def quick_fingerprint(path: Path, *, span: int) -> tuple[str, int]:
    """
    SHA-1 de (tamanho + primeiros `span` bytes + últimos `span` bytes).

    Acha o mesmo arquivo em dois discos sem ler tudo. Não vê mudança no meio do
    arquivo: serve para reconhecer, nunca para conferir integridade.
    """
    size = path.stat().st_size
    h = hashlib.sha1(usedforsecurity=False)
    h.update(str(size).encode())
    with path.open("rb") as fh:
        head = fh.read(span)
        fh.seek(-span, 2)
        tail = fh.read(span)
    h.update(head)
    h.update(tail)
    return h.hexdigest(), len(head) + len(tail)


def text_sha256(text: str) -> str:
    """SHA-256 de um texto (UTF-8). Ex.: chave de cache."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
