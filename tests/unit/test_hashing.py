"""core/hashing.py: o único lugar que calcula hash de arquivo (EVS-WO-003 D14)."""

from __future__ import annotations

import hashlib
import zlib
from typing import TYPE_CHECKING

import pytest

from emupipeline.core import hashing

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def blob(tmp_path: Path) -> Path:
    p = tmp_path / "blob.bin"
    # Maior que um bloco de leitura, para exercitar o laço.
    p.write_bytes(bytes(range(256)) * 9000)
    return p


class TestDigests:
    @pytest.mark.parametrize("algo", ["sha256", "sha512", "sha1", "md5"])
    def test_matches_hashlib(self, blob: Path, algo: str) -> None:
        data = blob.read_bytes()
        assert hashing.file_digest(blob, algo) == hashlib.new(algo, data).hexdigest()

    def test_sha256_shortcut(self, blob: Path) -> None:
        assert hashing.file_sha256(blob) == hashlib.sha256(blob.read_bytes()).hexdigest()

    def test_unknown_algorithm(self, blob: Path) -> None:
        with pytest.raises(ValueError, match="algoritmo"):
            hashing.file_digest(blob, "nao-existe")

    def test_empty_file(self, tmp_path: Path) -> None:
        empty = tmp_path / "vazio"
        empty.write_bytes(b"")
        assert hashing.file_sha256(empty) == hashlib.sha256(b"").hexdigest()


class TestCrcSha1:
    def test_one_pass_gives_crc_sha1_and_size(self, blob: Path) -> None:
        data = blob.read_bytes()
        crc, sha1, size = hashing.crc32_sha1(blob)
        assert crc == f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"
        assert sha1 == hashlib.sha1(data, usedforsecurity=False).hexdigest()
        assert size == len(data)


class TestQuickFingerprint:
    def test_uses_size_head_and_tail(self, blob: Path) -> None:
        data = blob.read_bytes()
        raw = str(len(data)).encode() + data[:1000] + data[-1000:]
        expected = hashlib.sha1(raw, usedforsecurity=False).hexdigest()
        assert hashing.quick_fingerprint(blob, span=1000) == (expected, 2000)

    def test_change_in_the_middle_is_not_seen(self, blob: Path) -> None:
        """Limite documentado: a impressão rápida só olha começo, fim e tamanho."""
        before = hashing.quick_fingerprint(blob, span=1000)
        data = bytearray(blob.read_bytes())
        data[len(data) // 2] ^= 0xFF
        blob.write_bytes(bytes(data))
        assert hashing.quick_fingerprint(blob, span=1000) == before


def test_text_sha256() -> None:
    assert hashing.text_sha256("abc") == hashlib.sha256(b"abc").hexdigest()


class _Recorder:
    """Arquivo falso que anota o tamanho pedido em cada leitura."""

    def __init__(self, data: bytes) -> None:
        import io

        self._io = io.BytesIO(data)
        self.reads: list[int | None] = []

    def open(self, mode: str) -> _Recorder:
        return self

    def __enter__(self) -> _Recorder:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self, n: int | None = None) -> bytes:
        self.reads.append(n)
        return self._io.read(n)


class TestReadsInBlocks:
    """Nunca carrega o arquivo inteiro: lê de CHUNK em CHUNK (mutantes de T15 sobreviviam)."""

    def test_default_algorithm_is_sha256(self, blob: Path) -> None:
        assert hashing.file_digest(blob) == hashlib.sha256(blob.read_bytes()).hexdigest()

    @pytest.mark.parametrize("func", [hashing.file_digest, hashing.crc32_sha1])
    def test_every_read_is_one_block(self, func: object) -> None:
        rec = _Recorder(b"x" * (hashing.CHUNK * 2 + 10))
        func(rec)  # type: ignore[operator]  # — o falso imita Path.open
        assert rec.reads == [hashing.CHUNK] * 4  # 2 cheios, 1 parcial, 1 vazio (fim)
