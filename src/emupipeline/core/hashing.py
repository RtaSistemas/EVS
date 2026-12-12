"""
Hash de arquivo: o único lugar do projeto que lê um arquivo para calcular hash
(EVS-WO-003, D14).

Leitura em blocos de 1 MB, sem carregar o arquivo inteiro na memória.

`remember()`: durante o processamento de um arquivo do lote, o SHA-256 de um mesmo
conteúdo é lido uma vez só (o upscale lia a imagem 3–4 vezes: já feito?, triagem,
pasta de originais). A chave é (volume, inode, tamanho, mtime): gravar no lugar troca
o inode, editar muda tamanho ou mtime — qualquer mudança lê de novo.
"""

from __future__ import annotations

import hashlib
import threading
import zlib
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

CHUNK = 1024 * 1024

# Memória por thread (cada worker do lote cuida de um arquivo por vez).
_memory = threading.local()


@contextmanager
def remember() -> Iterator[None]:
    """Dentro do bloco, `file_sha256` lembra o resultado de cada conteúdo (nesta thread)."""
    outer = getattr(_memory, "digests", None)
    if outer is None:
        _memory.digests = {}
    try:
        yield
    finally:
        if outer is None:
            _memory.digests = None


def file_digest(path: Path, algo: str = "sha256") -> str:  # pragma: no mutate — "SHA256" igual
    """Hash hexadecimal do conteúdo inteiro (`sha256`, `sha512`, `sha1`, `md5`…)."""
    try:
        h = hashlib.new(algo, usedforsecurity=False)  # pragma: no mutate — só muda em FIPS
    except ValueError as exc:
        raise ValueError(f"algoritmo de hash desconhecido: {algo!r}") from exc
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def file_sha256(path: Path) -> str:
    """SHA-256 do conteúdo inteiro (lembrado dentro de `remember()`)."""
    digests: dict[tuple[int, int, int, int], str] | None = getattr(_memory, "digests", None)
    if digests is None:
        return file_digest(path, "sha256")  # pragma: no mutate — "SHA256" e o padrão são o mesmo
    st = path.stat()
    key = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    if key not in digests:
        digests[key] = file_digest(path, "sha256")  # pragma: no mutate — idem
    return digests[key]


def crc32_sha1(path: Path) -> tuple[str, str, int]:
    """CRC32 e SHA-1 numa leitura só (o que os DATs registram). Devolve também o tamanho lido."""
    sha1 = hashlib.sha1(usedforsecurity=False)  # pragma: no mutate — só muda em FIPS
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
    h = hashlib.sha1(usedforsecurity=False)  # pragma: no mutate — só muda em FIPS
    h.update(str(size).encode())
    with path.open("rb") as fh:
        head = fh.read(span)
        fh.seek(-span, 2)
        tail = fh.read(span)  # pragma: no mutate — depois do seek(-span, 2) só restam span bytes
    h.update(head)
    h.update(tail)
    return h.hexdigest(), len(head) + len(tail)


def text_sha256(text: str) -> str:
    """SHA-256 de um texto (UTF-8). Ex.: chave de cache."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
