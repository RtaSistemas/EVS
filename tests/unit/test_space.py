"""core/space.py: no write without space (failure report, item 3)."""

from __future__ import annotations

import errno
import sqlite3
from pathlib import Path

import pytest

from emupipeline.core import space

GIB = 1024**3


class TestFree:
    def test_uses_the_nearest_existing_folder(self, tmp_path: Path) -> None:
        assert space.free_bytes(tmp_path / "no" / "exists" / "not-yet") > 0

    def test_reads_the_volume_of_the_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[Path] = []

        class Usage:
            free = 5

        def fake(path: Path) -> Usage:
            seen.append(Path(path))
            return Usage()

        monkeypatch.setattr(space.shutil, "disk_usage", fake)
        assert space.free_bytes(tmp_path / "a" / "b") == 5
        assert seen == [tmp_path]


class TestRequire:
    @pytest.fixture
    def free(self, monkeypatch: pytest.MonkeyPatch):
        def set_free(value: int) -> None:
            monkeypatch.setattr(space, "free_bytes", lambda path: value)

        return set_free

    def test_enough_space_passes(self, free, tmp_path: Path) -> None:
        free(10 * GIB)
        space.require(tmp_path, 5 * GIB)

    def test_the_reserve_is_kept_free(self, free, tmp_path: Path) -> None:
        """Free − necessary must leave the reserve (1 GiB): the system must not get to zero."""
        free(5 * GIB + space.RESERVE)
        space.require(tmp_path, 5 * GIB)  # exactly the reserve is left: it passes
        free(5 * GIB + space.RESERVE - 1)
        with pytest.raises(space.NotEnoughSpace):
            space.require(tmp_path, 5 * GIB)

    def test_message_says_how_much_and_where(self, free, tmp_path: Path) -> None:
        free(2 * GIB)
        with pytest.raises(space.NotEnoughSpace) as info:
            space.require(tmp_path, 3 * GIB)
        text = str(info.value)
        assert text.startswith("no disk space:")
        assert "3.0 GB" in text and "reserve of 1.0 GB" in text and "2.0 GB free" in text
        assert str(tmp_path) in text

    def test_is_an_os_error(self, free, tmp_path: Path) -> None:
        """The steps already treat OSError as an error of the file: nothing stays half done."""
        free(0)
        with pytest.raises(OSError, match="no disk space"):
            space.require(tmp_path, 1)

    def test_zero_bytes_needs_only_the_reserve(self, free, tmp_path: Path) -> None:
        free(space.RESERVE)
        space.require(tmp_path, 0)


class TestReserve:
    """Files that are written at the same time (run_parallel) share the same free space."""

    @pytest.fixture
    def free(self, monkeypatch: pytest.MonkeyPatch):
        def set_free(value: int) -> None:
            monkeypatch.setattr(space, "free_bytes", lambda path: value)

        return set_free

    def test_a_second_writer_counts_what_the_first_will_write(self, free, tmp_path: Path) -> None:
        free(10 * GIB)
        with space.reserve(tmp_path, 5 * GIB):
            assert space.reserved_bytes(tmp_path) == 5 * GIB
            # 10 − 5 − 5 < reserve
            with (
                pytest.raises(space.NotEnoughSpace) as info,
                space.reserve(tmp_path / "s", 5 * GIB),
            ):
                pass
            assert "5.0 GB already reserved" in str(info.value)
            with space.reserve(tmp_path, 4 * GIB):  # 10 − 5 − 4 = 1: the reserve is left
                assert space.reserved_bytes(tmp_path) == 9 * GIB
            assert space.reserved_bytes(tmp_path) == 5 * GIB
        assert space.reserved_bytes(tmp_path) == 0
        with space.reserve(tmp_path, 5 * GIB):  # the first one ended: it fits again
            pass

    def test_what_is_already_written_is_not_counted_twice(self, free, tmp_path: Path) -> None:
        """The free space already subtracts what the temporary file has; the reservation counts only
        the rest."""
        free(10 * GIB)
        tmp = tmp_path / ".tmp_video"
        tmp.write_bytes(b"x" * 1000)
        with space.reserve(tmp_path, 5000, writing=tmp):
            assert space.reserved_bytes(tmp_path) == 4000
            tmp.write_bytes(b"x" * 6000)  # it wrote more than the estimate: nothing negative
            assert space.reserved_bytes(tmp_path) == 0
        assert space.reserved_bytes(tmp_path) == 0

    def test_a_reservation_without_a_file_counts_everything(self, free, tmp_path: Path) -> None:
        free(10 * GIB)
        with space.reserve(tmp_path, 5000, writing=tmp_path / "does-not-exist-yet"):
            assert space.reserved_bytes(tmp_path) == 5000

    def test_released_when_the_write_fails(self, free, tmp_path: Path) -> None:
        free(10 * GIB)
        with pytest.raises(RuntimeError), space.reserve(tmp_path, 5 * GIB):
            raise RuntimeError("magick stopped")
        assert space.reserved_bytes(tmp_path) == 0

    def test_a_refused_reservation_holds_nothing(self, free, tmp_path: Path) -> None:
        free(1 * GIB)
        with pytest.raises(space.NotEnoughSpace), space.reserve(tmp_path, 1):
            pass
        assert space.reserved_bytes(tmp_path) == 0

    def test_message_without_others_is_the_plain_one(self, free, tmp_path: Path) -> None:
        free(2 * GIB)
        with pytest.raises(space.NotEnoughSpace) as info, space.reserve(tmp_path, 3 * GIB):
            pass
        assert str(info.value) == (
            "no disk space: 3.0 GB necessary (plus a reserve of 1.0 GB) and 2.0 GB free in "
            f"{tmp_path}"
        )

    def test_a_missing_folder_uses_the_nearest_existing_one(self, free, tmp_path: Path) -> None:
        free(10 * GIB)
        with space.reserve(tmp_path / "not-yet" / "no", 2 * GIB):
            assert space.reserved_bytes(tmp_path) == 2 * GIB


class TestEstimate:
    def test_sums_by_volume(self, tmp_path: Path) -> None:
        a = tmp_path / "a.png"
        a.write_bytes(b"x" * 100)
        b = tmp_path / "b.png"
        b.write_bytes(b"x" * 300)
        ((_dev, (need, where)),) = space.estimate([a, b], lambda p: 2.0).items()
        assert need == 800 and where == tmp_path

    def test_missing_file_counts_zero(self, tmp_path: Path) -> None:
        assert space.estimate([tmp_path / "gone.png"], lambda p: 1.0) == {}


class TestFactors:
    """How much more space each step can use (safe estimate, for each type of output)."""

    @pytest.mark.parametrize(
        ("module", "cls", "config", "factor"),
        [
            ("step_convert", "WebPConverter", {}, 1.0),
            ("step_upscale", "Upscaler", {"upscale": {"scale": 3}}, 9.0),
            ("step_upscale", "Upscaler", {"upscale": {"scale": 2}}, 4.0),
            ("step_presets", "ImagePresets", {}, 2.0),
            ("step_normalize", "ImageNormalize", {}, 2.0),
            ("step_optimize", "VideoOptimizer", {}, 1.0),
        ],
    )
    def test_factor(
        self, config_factory, module: str, cls: str, config: dict, factor: float
    ) -> None:
        import importlib

        config_factory(config)
        step = getattr(importlib.import_module(f"emupipeline.steps.{module}"), cls)()
        assert step.space_factor(Path("x.png")) == factor


class TestEstimateDetails:
    def test_a_missing_file_does_not_stop_the_count(self, tmp_path: Path) -> None:
        ok = tmp_path / "ok.png"
        ok.write_bytes(b"x" * 100)
        ((_dev, (need, _where)),) = space.estimate(
            [tmp_path / "gone.png", ok], lambda p: 1.0
        ).items()
        assert need == 100

    def test_the_factor_gets_the_file(self, tmp_path: Path) -> None:
        png, jpg = tmp_path / "a.png", tmp_path / "b.jpg"
        png.write_bytes(b"x" * 100)
        jpg.write_bytes(b"x" * 10)
        ((_dev, (need, _where)),) = space.estimate(
            [png, jpg], lambda p: 4.0 if p.suffix == ".png" else 1.0
        ).items()
        assert need == 410


class TestDiskFull:
    """D33: a full disk is told in these words, and not as "disk I/O error"."""

    @staticmethod
    def _sqlite(code: int) -> sqlite3.OperationalError:
        exc = sqlite3.OperationalError("disk I/O error")
        exc.sqlite_errorcode = code
        return exc

    @pytest.mark.parametrize("code", [errno.ENOSPC, errno.EDQUOT])
    def test_from_the_system(self, code: int) -> None:
        said = space.disk_full(OSError(code, "No space left on device"))
        assert said is not None
        assert "the disk is full" in said and said.count("emupipeline trash purge")

    @pytest.mark.parametrize(
        "code", [sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_IOERR_WRITE]
    )
    def test_from_the_state_database(self, code: int) -> None:
        said = space.disk_full(self._sqlite(code))
        assert said is not None and "the disk is full" in said

    def test_other_errors_are_not(self) -> None:
        assert space.disk_full(OSError(errno.EACCES, "x")) is None
        assert space.disk_full(self._sqlite(sqlite3.SQLITE_BUSY)) is None
        assert space.disk_full(sqlite3.OperationalError("no code")) is None
        assert space.disk_full(ValueError("x")) is None
