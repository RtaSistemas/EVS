"""
Hash of a file: the only place of the project that reads a file to calculate a hash (EVS-WO-003,
D14).

It reads in blocks of 1 MB and does not load the full file into the memory.

`remember()`: during the work on a file of the batch, the SHA-256 of the same contents is calculated
only one time (the upscale read the picture 3–4 times: already done?, triage, folder of kept files).
The key is (volume, inode, size, mtime). A write in place changes the inode, and an edit changes the
size or the mtime. Thus any change reads again.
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

# Memory for each thread (each worker of the batch has one file at a time).
_memory = threading.local()


@contextmanager
def remember() -> Iterator[None]:
    """In the block, `file_sha256` keeps the result of each contents (in this thread)."""
    outer = getattr(_memory, "digests", None)
    if outer is None:
        _memory.digests = {}
    try:
        yield
    finally:
        if outer is None:
            _memory.digests = None


def file_digest(path: Path, algo: str = "sha256") -> str:  # pragma: no mutate — "SHA256" is equal
    """Hexadecimal hash of the full contents (`sha256`, `sha512`, `sha1`, `md5`…)."""
    try:
        h = hashlib.new(algo, usedforsecurity=False)  # pragma: no mutate — different only in FIPS
    except ValueError as exc:
        raise ValueError(f"unknown hash algorithm: {algo!r}") from exc
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def file_sha256(path: Path) -> str:
    """SHA-256 of the full contents (kept in `remember()`)."""
    digests: dict[tuple[int, int, int, int], str] | None = getattr(_memory, "digests", None)
    if digests is None:
        return file_digest(path, "sha256")  # pragma: no mutate — "SHA256" is the same
    st = path.stat()
    key = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    if key not in digests:
        digests[key] = file_digest(path, "sha256")  # pragma: no mutate — the same
    return digests[key]


def crc32_sha1(path: Path) -> tuple[str, str, int]:
    """CRC32 and SHA-1 in one read (what the DATs have). Also return the size that was read."""
    sha1 = hashlib.sha1(usedforsecurity=False)  # pragma: no mutate — different only in FIPS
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
    SHA-1 of (size + first `span` bytes + last `span` bytes).

    Finds the same file on two disks without a full read. It does not see a change in the middle of
    the file: it is to recognize a file, never to check its integrity.
    """
    size = path.stat().st_size
    h = hashlib.sha1(usedforsecurity=False)  # pragma: no mutate — different only in FIPS
    h.update(str(size).encode())
    with path.open("rb") as fh:
        head = fh.read(span)
        fh.seek(-span, 2)
        tail = fh.read(span)  # pragma: no mutate — after seek(-span, 2) only span bytes are left
    h.update(head)
    h.update(tail)
    return h.hexdigest(), len(head) + len(tail)


def text_sha256(text: str) -> str:
    """SHA-256 of a text (UTF-8). Example: key of a cache."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
