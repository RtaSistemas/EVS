"""core/exec.py: the only place that starts external programs (EVS-WO-003 D14)."""

from __future__ import annotations

import logging
import subprocess
import sys
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from emupipeline.core import exec as ex

if TYPE_CHECKING:
    from pathlib import Path

PY = sys.executable


class TestRun:
    def test_captures_text_and_code(self) -> None:
        r = ex.run(
            [PY, "-c", "import sys; print('hi'); sys.stderr.write('error'); sys.exit(3)"],
            timeout=30,
        )
        assert (r.returncode, r.stdout.strip(), r.stderr) == (3, "hi", "error")

    def test_bytes_mode(self) -> None:
        r = ex.run(
            [PY, "-c", "import sys; sys.stderr.buffer.write(b'\\xff')"], timeout=30, text=False
        )
        assert r.stderr == b"\xff"

    def test_cwd_and_env(self, tmp_path: Path) -> None:
        r = ex.run(
            [PY, "-c", "import os; print(os.getcwd()); print(os.environ['EVS_X'])"],
            timeout=30,
            cwd=tmp_path,
            env={"EVS_X": "42"},
        )
        cwd, value = r.stdout.split()
        assert (cwd, value) == (str(tmp_path), "42")

    def test_env_is_added_to_the_current_environment(self, monkeypatch) -> None:
        monkeypatch.setenv("EVS_KEEP", "yes")
        r = ex.run(
            [PY, "-c", "import os; print(os.environ['EVS_KEEP'])"], timeout=30, env={"EVS_X": "1"}
        )
        assert r.stdout.strip() == "yes"

    def test_timeout_raises_and_kills(self) -> None:
        with pytest.raises(subprocess.TimeoutExpired):
            ex.run([PY, "-c", "import time; time.sleep(30)"], timeout=0.5)

    def test_missing_program_raises_oserror(self) -> None:
        with pytest.raises(OSError):
            ex.run(["/does/not/exist/program"], timeout=5)

    def test_command_is_logged_at_debug(self, caplog) -> None:
        logger = logging.getLogger("emupipeline.exec")
        logger.propagate = True
        with caplog.at_level(logging.DEBUG, logger="emupipeline.exec"):
            ex.run([PY, "-c", "pass"], timeout=30)
        assert any("-c pass" in r.getMessage() for r in caplog.records)

    def test_never_uses_a_shell(self) -> None:
        with patch("emupipeline.core.exec.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "", "")
            ex.run(["echo", "$HOME; rm -rf /"], timeout=5)
        assert run.call_args.kwargs.get("shell", False) is False
        assert run.call_args.args[0] == ["echo", "$HOME; rm -rf /"]


class TestLines:
    def test_yields_each_line_then_code(self) -> None:
        with ex.lines([PY, "-c", "print('a'); print('b'); import sys; sys.exit(2)"]) as proc:
            got = [line.strip() for line in proc.stdout]
        assert got == ["a", "b"]
        assert proc.returncode == 2

    def test_stderr_goes_to_the_same_stream(self) -> None:
        with ex.lines([PY, "-c", "import sys; sys.stderr.write('e\\n')"]) as proc:
            got = [line.strip() for line in proc.stdout]
        assert got == ["e"]


class TestNoStdin:
    """The program does not inherit the stdin: a hidden password question (7z) does not wait
    forever."""

    @pytest.fixture
    def open_stdin(self) -> Any:
        """The fd 0 of this process becomes an open and empty pipe (such as a silent terminal)."""
        import os

        read_end, write_end = os.pipe()
        saved = os.dup(0)
        os.dup2(read_end, 0)
        try:
            yield
        finally:
            os.dup2(saved, 0)
            for fd in (saved, read_end, write_end):
                os.close(fd)

    def test_run_child_reads_end_of_file_at_once(self, open_stdin: Any) -> None:
        r = ex.run([PY, "-c", "import sys; print(repr(sys.stdin.read()))"], timeout=5)
        assert r.stdout.strip() == "''"

    def test_run_passes_devnull(self) -> None:
        with patch("emupipeline.core.exec.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "", "")
            ex.run(["7z", "l", "a.7z"], timeout=5)
        assert run.call_args.kwargs["stdin"] is subprocess.DEVNULL

    def test_lines_passes_devnull(self) -> None:
        with patch("emupipeline.core.exec.subprocess.Popen") as popen, ex.lines(["x"]):
            pass
        assert popen.call_args.kwargs["stdin"] is subprocess.DEVNULL


@pytest.mark.parametrize(
    ("code", "yes"), [(-2, True), (-15, True), (-9, False), (0, False), (2, False), (255, False)]
)
def test_stopped_by_the_user(code: int, yes: bool) -> None:
    assert ex.was_stopped(code) is yes


class TestSpawn:
    def test_detached_and_not_waited(self) -> None:
        with patch("emupipeline.core.exec.subprocess.Popen") as popen:
            ex.spawn(["xdg-open", "folder"])
        kwargs = popen.call_args.kwargs
        assert kwargs["start_new_session"] is True
        assert kwargs["stdin"] is subprocess.DEVNULL
        assert kwargs["stdout"] is subprocess.DEVNULL


class TestMutationGaps:
    """Gaps that the mutation test found (EVS-WO-003 T15)."""

    def test_invalid_utf8_output_is_replaced_not_raised(self) -> None:
        code = "import sys; sys.stdout.buffer.write(b'ok\\xff')"
        assert ex.run([PY, "-c", code], timeout=30).stdout == "ok�"

    @pytest.mark.parametrize(
        ("call", "expected"),
        [
            (lambda: ex.run([PY, "-c", "pass"], timeout=30), f"exec: {PY} -c pass"),
            (lambda: ex.spawn([PY, "-c", "pass"]), f"exec (spawn): {PY} -c pass"),
        ],
    )
    def test_log_line(self, caplog: pytest.LogCaptureFixture, call: Any, expected: str) -> None:
        logger = logging.getLogger("emupipeline.exec")
        logger.propagate = True
        with caplog.at_level(logging.DEBUG, logger="emupipeline.exec"):
            call()
        assert [r.getMessage() for r in caplog.records] == [expected]

    def test_spawn_silences_stderr(self) -> None:
        with patch("emupipeline.core.exec.subprocess.Popen") as popen:
            ex.spawn(["xdg-open", "folder"])
        assert popen.call_args.kwargs["stderr"] is subprocess.DEVNULL
