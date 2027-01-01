"""core/archives.py: what is in the zip, and if the contents are complete."""

from __future__ import annotations

import os
import sqlite3
import zipfile
from pathlib import Path
from typing import Any

import pytest

from emupipeline.core import archives, state


def _zip(path: Path, **files: bytes) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return path


def _damage(path: Path) -> Path:
    raw = bytearray(path.read_bytes())
    raw[32:34] = b"\0\0"  # in the contents; the index is still correct
    path.write_bytes(raw)
    return path


class TestContent:
    def test_crcs_come_from_the_index(self, tmp_path: Path) -> None:
        with zipfile.ZipFile(tmp_path / "a.zip", "w") as zf:
            zf.writestr("x", b"abc")
            zf.mkdir("folder")
        assert archives.crcs(tmp_path / "a.zip") == {"352441c2"}

    def test_crcs_of_what_is_not_a_zip(self, tmp_path: Path) -> None:
        (tmp_path / "a.zip").write_text("nothing")
        assert archives.crcs(tmp_path / "a.zip") is None
        assert archives.crcs(tmp_path / "gone.zip") is None

    def test_good_and_damaged(self, tmp_path: Path) -> None:
        good = _zip(tmp_path / "a.zip", x=b"contents" * 9)
        assert archives.problem(good) is None
        assert archives.problem(_damage(good)) == "damaged: x is not correct"

    def test_cut_and_empty(self, tmp_path: Path) -> None:
        cut = _zip(tmp_path / "a.zip", x=b"contents" * 9)
        cut.write_bytes(cut.read_bytes()[:50])
        assert archives.problem(cut) == "damaged: it does not open fully"
        assert archives.problem(_zip(tmp_path / "b.zip")) == "empty"

    def test_unreadable(self, tmp_path: Path) -> None:
        assert "cannot read it" in str(archives.problem(tmp_path / "gone.zip"))

    def test_unknown_compression_is_not_called_bad(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def unknown(self: Any) -> None:
            raise NotImplementedError("zstd")

        monkeypatch.setattr(zipfile.ZipFile, "testzip", unknown)
        assert archives.problem(_zip(tmp_path / "a.zip", x=b"x")) is None

    def test_7z_is_read_by_7zip(
        self, tmp_path: Path, programs: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        file = tmp_path / "a.7z"
        file.write_bytes(b"7z")
        monkeypatch.setattr(archives, "binary_path", lambda name: None)
        assert not archives.can_check(file)
        where = {"7zz": Path("/usr/bin/7zz")}
        monkeypatch.setattr(archives, "binary_path", where.get)
        assert archives.can_check(file) and archives.can_check(tmp_path / "A.ZIP")
        assert not archives.can_check(tmp_path / "a.bin")
        codes = iter([0, 2])
        calls: list[list[str]] = []

        def seven_zip(cmd: list[str]) -> tuple[int, str, str]:
            calls.append(cmd)
            return (next(codes), "", "")

        programs.on("7zz", seven_zip)
        assert archives.problem(file) is None
        assert archives.problem(file) == "damaged: it does not open fully"
        # empty "-p": a 7z with a password gives an error and does not wait for a person to type it.
        assert calls == [["/usr/bin/7zz", "t", "-p", "-bd", str(file)]] * 2


class TestReadOnce:
    @pytest.fixture
    def reads(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        seen: list[str] = []
        real = archives.problem

        def spy(path: Path) -> str | None:
            seen.append(path.name)
            return real(path)

        monkeypatch.setattr(archives, "problem", spy)
        return seen

    def test_a_good_file_is_read_once(self, tmp_path: Path, reads: list[str]) -> None:
        good = _zip(tmp_path / "a.zip", x=b"x" * 9)
        bad = _damage(_zip(tmp_path / "b.zip", x=b"x" * 9))
        for _ in range(2):
            found = archives.problems([good, bad], tmp_path, threads=1, remember=True)
            assert found == {bad: "damaged: x is not correct"}
        assert reads == [
            "a.zip",
            "b.zip",
            "b.zip",
        ]  # the damaged one is read again: it can have changed
        os.utime(good, ns=(1, 1))
        archives.problems([good], tmp_path, threads=1, remember=True)
        assert reads[-1] == "a.zip" and len(reads) == 4

    def test_simulating_writes_nothing(self, tmp_path: Path) -> None:
        good = _zip(tmp_path / "a.zip", x=b"x")
        assert archives.problems([good], tmp_path, threads=1, remember=False) == {}
        assert not state.state_path(tmp_path).exists()

    def test_a_database_without_the_table(self, tmp_path: Path, reads: list[str]) -> None:
        good = _zip(tmp_path / "a.zip", x=b"x")
        state.state_path(tmp_path).parent.mkdir()
        sqlite3.connect(state.state_path(tmp_path)).close()
        assert archives.problems([good], tmp_path, threads=1, remember=False) == {}
        assert reads == ["a.zip"]

    def test_a_missing_file_is_a_problem(self, tmp_path: Path) -> None:
        found = archives.problems([tmp_path / "x.zip"], tmp_path, threads=1, remember=True)
        assert list(found) == [tmp_path / "x.zip"]

    def test_progress_and_cancel(self, tmp_path: Path, reads: list[str]) -> None:
        files = [_zip(tmp_path / f"{i}.zip", x=b"x") for i in range(5)]
        seen: list[tuple[int, int]] = []
        archives.problems(
            files,
            tmp_path,
            threads=1,
            remember=False,
            on_file=lambda done, total: seen.append((done, total)),
        )
        assert seen == [(i, 5) for i in range(1, 6)]
        reads.clear()
        stop = archives.problems(files, tmp_path, threads=1, remember=False, cancelled=lambda: True)
        assert (stop, reads) == ({}, [])

    def test_threads_come_from_the_caller(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[int] = []
        real = archives.ThreadPoolExecutor

        def pool(n: int) -> Any:
            asked.append(n)
            return real(n)

        monkeypatch.setattr(archives, "ThreadPoolExecutor", pool)
        archives.problems([], tmp_path, threads=3, remember=False)
        assert asked == [3]

    def test_a_latin1_name(self, tmp_path: Path, reads: list[str]) -> None:
        """Zip of an old collection (A\xe7\xe3o.zip in latin-1): SQLite refused the name."""
        good = _zip(tmp_path / "a.zip", x=b"x").rename(tmp_path / "A\udce7\udce3o.zip")
        for _ in range(2):
            assert archives.problems([good], tmp_path, threads=1, remember=True) == {}
        assert len(reads) == 1
