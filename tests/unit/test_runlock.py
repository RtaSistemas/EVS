"""core/runlock.py: one run that changes files at a time, between processes (report, item 4)."""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from emupipeline.core import runlock

if TYPE_CHECKING:
    from pathlib import Path

HOLDER = """
import sys, time
from pathlib import Path
from emupipeline.core import runlock
with runlock.hold(Path(sys.argv[1]), "other terminal"):
    print("held", flush=True)
    sys.stdin.read()
"""


class TestHold:
    def test_second_holder_is_refused_with_who_and_since_when(self, tmp_path: Path) -> None:
        import os

        with (
            runlock.hold(tmp_path, "a run of steps"),
            pytest.raises(runlock.RunInProgress) as info,
            runlock.hold(tmp_path, "restore of kept files"),
        ):
            pass
        text = str(info.value)
        assert text.startswith("a different run is changing the files")
        assert f"PID {os.getpid()}" in text and "a run of steps" in text

    def test_released_on_exit_and_on_error(self, tmp_path: Path) -> None:
        with runlock.hold(tmp_path, "a"):
            pass
        with pytest.raises(ValueError), runlock.hold(tmp_path, "b"):
            raise ValueError("failed in the middle")
        with runlock.hold(tmp_path, "c"):  # free after the two exits
            pass

    def test_each_base_dir_has_its_own_lock(self, tmp_path: Path) -> None:
        with runlock.hold(tmp_path / "a", "x"), runlock.hold(tmp_path / "b", "y"):
            pass

    def test_lock_file_is_in_the_state_folder(self, tmp_path: Path) -> None:
        with runlock.hold(tmp_path, "x"):
            assert (tmp_path / ".emupipeline" / "run.lock").is_file()

    def test_another_process_holds_it(self, tmp_path: Path) -> None:
        proc = subprocess.Popen(  # noqa: S603 — python of the test itself, fixed arguments
            [sys.executable, "-c", HOLDER, str(tmp_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert proc.stdout is not None and proc.stdout.readline().strip() == "held"
            with (
                pytest.raises(runlock.RunInProgress, match=f"PID {proc.pid}"),
                runlock.hold(tmp_path, "this one"),
            ):
                pass
        finally:
            assert proc.stdin is not None
            proc.stdin.close()
            proc.wait(10)
        with runlock.hold(tmp_path, "after"):  # the other process ended: free
            pass

    def test_a_crashed_holder_does_not_leave_the_lock(self, tmp_path: Path) -> None:
        """The lock is of the system (flock): if the process dies, it goes away."""
        proc = subprocess.Popen(  # noqa: S603 — python of the test itself, fixed arguments
            [sys.executable, "-c", HOLDER, str(tmp_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        assert proc.stdout is not None and proc.stdout.readline().strip() == "held"
        proc.kill()
        proc.wait(10)
        with runlock.hold(tmp_path, "after the crash"):
            pass


class TestHolderText:
    def test_unknown_holder_when_the_lock_file_is_empty(self, tmp_path: Path) -> None:
        import fcntl

        path = runlock.lock_path(tmp_path)
        path.parent.mkdir(parents=True)
        with path.open("w") as other:  # somebody holds the lock and did not write who it is
            fcntl.flock(other, fcntl.LOCK_EX)
            with pytest.raises(runlock.RunInProgress) as info, runlock.hold(tmp_path, "x"):
                pass
        assert str(info.value) == (
            "a different run is changing the files of this library (a different process). "
            "Wait until it stops."
        )

    def test_unreadable_holder_text(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        import fcntl

        path = runlock.lock_path(tmp_path)
        path.parent.mkdir(parents=True)

        def broken(*a: object) -> bytes:
            raise OSError("no read permission")

        monkeypatch.setattr(runlock.os, "pread", broken)
        with path.open("w") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            with (
                pytest.raises(runlock.RunInProgress, match=r"\(a different process\)"),
                runlock.hold(tmp_path, "x"),
            ):
                pass
