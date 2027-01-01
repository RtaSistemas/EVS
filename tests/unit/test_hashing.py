"""core/hashing.py: the only place that calculates the hash of a file (EVS-WO-003 D14)."""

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
    # Larger than one read block, to use the loop.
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
        with pytest.raises(ValueError, match="algorithm"):
            hashing.file_digest(blob, "does-not-exist")

    def test_empty_file(self, tmp_path: Path) -> None:
        empty = tmp_path / "empty"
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
        """Documented limit: the quick fingerprint only reads the start, the end, and the size."""
        before = hashing.quick_fingerprint(blob, span=1000)
        data = bytearray(blob.read_bytes())
        data[len(data) // 2] ^= 0xFF
        blob.write_bytes(bytes(data))
        assert hashing.quick_fingerprint(blob, span=1000) == before


def test_text_sha256() -> None:
    assert hashing.text_sha256("abc") == hashlib.sha256(b"abc").hexdigest()


class _Recorder:
    """False file that records the requested size of each read."""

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
    """It never loads the full file: it reads CHUNK by CHUNK (mutants of T15 survived)."""

    def test_default_algorithm_is_sha256(self, blob: Path) -> None:
        assert hashing.file_digest(blob) == hashlib.sha256(blob.read_bytes()).hexdigest()

    @pytest.mark.parametrize("func", [hashing.file_digest, hashing.crc32_sha1])
    def test_every_read_is_one_block(self, func: object) -> None:
        rec = _Recorder(b"x" * (hashing.CHUNK * 2 + 10))
        func(rec)  # type: ignore[operator]  # — the false one acts as Path.open
        assert rec.reads == [hashing.CHUNK] * 4  # 2 full, 1 partial, 1 empty (end)


class TestRemember:
    """During a file of the batch, the same contents are read only one time (it was 3–4 times)."""

    @pytest.fixture
    def reads(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        seen: list[str] = []
        real = hashing.file_digest

        def counting(path: Path, algo: str = "sha256") -> str:
            seen.append(path.name)
            return real(path, algo)

        monkeypatch.setattr(hashing, "file_digest", counting)
        return seen

    def test_inside_remember_a_file_is_read_once(self, tmp_path: Path, reads: list[str]) -> None:
        f = tmp_path / "a.png"
        f.write_bytes(b"contents")
        with hashing.remember():
            first = hashing.file_sha256(f)
            assert hashing.file_sha256(f) == first == hashlib.sha256(b"contents").hexdigest()
        assert reads == ["a.png"]

    def test_outside_remember_every_call_reads(self, tmp_path: Path, reads: list[str]) -> None:
        f = tmp_path / "a.png"
        f.write_bytes(b"x")
        hashing.file_sha256(f)
        hashing.file_sha256(f)
        assert reads == ["a.png", "a.png"]

    def test_a_changed_file_is_read_again(self, tmp_path: Path, reads: list[str]) -> None:
        f = tmp_path / "a.png"
        f.write_bytes(b"before")
        with hashing.remember():
            old = hashing.file_sha256(f)
            f.write_bytes(b"after, larger")  # size and mtime change
            new = hashing.file_sha256(f)
        assert old != new == hashlib.sha256(b"after, larger").hexdigest()
        assert reads == ["a.png", "a.png"]

    def test_a_replaced_file_with_the_same_size_is_read_again(
        self, tmp_path: Path, reads: list[str]
    ) -> None:
        """A write in place replaces the file (different inode), also with the same size."""
        import os

        f = tmp_path / "a.png"
        f.write_bytes(b"AAAA")
        with hashing.remember():
            hashing.file_sha256(f)
            stat = f.stat()
            tmp = tmp_path / "t"
            tmp.write_bytes(b"BBBB")
            os.utime(tmp, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            tmp.replace(f)
            assert hashing.file_sha256(f) == hashlib.sha256(b"BBBB").hexdigest()
        assert len(reads) == 2

    def test_the_memory_ends_with_the_block(self, tmp_path: Path, reads: list[str]) -> None:
        f = tmp_path / "a.png"
        f.write_bytes(b"x")
        with hashing.remember():
            hashing.file_sha256(f)
        hashing.file_sha256(f)
        assert reads == ["a.png", "a.png"]

    def test_nested_blocks_share_the_memory(self, tmp_path: Path, reads: list[str]) -> None:
        f = tmp_path / "a.png"
        f.write_bytes(b"x")
        with hashing.remember():
            hashing.file_sha256(f)
            with hashing.remember():
                hashing.file_sha256(f)
            hashing.file_sha256(f)
        assert reads == ["a.png"]

    def test_each_thread_has_its_own_memory(self, tmp_path: Path, reads: list[str]) -> None:
        import threading

        f = tmp_path / "a.png"
        f.write_bytes(b"x")
        with hashing.remember():
            hashing.file_sha256(f)
            other = threading.Thread(target=hashing.file_sha256, args=(f,))
            other.start()
            other.join()
        assert reads == ["a.png", "a.png"]

    def test_only_sha256_is_remembered(self, tmp_path: Path, reads: list[str]) -> None:
        f = tmp_path / "a.png"
        f.write_bytes(b"x")
        with hashing.remember():
            hashing.file_sha256(f)
            assert hashing.file_digest(f, "md5") == hashlib.md5(b"x").hexdigest()  # noqa: S324 — only a comparison in the test
        assert reads == ["a.png", "a.png"]
