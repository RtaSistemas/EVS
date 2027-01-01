"""
External programs: the only place of the project that starts a process (EVS-WO-003, D14).

- `run`: waits for the end, gets stdout and stderr. No shell. At the time limit, the process is
  killed and `subprocess.TimeoutExpired` is raised. Missing program: `OSError` (FileNotFoundError).
- `lines`: reads the output line by line while the program runs (with stderr).
- `spawn`: starts and does not wait (example: open a folder in the file manager).

`env` is added to the current environment and never replaces it.
No program gets the stdin (it is /dev/null): nothing can stop to wait for an answer.
"""

from __future__ import annotations

import logging
import os
import shlex
import signal
import subprocess
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

_log = logging.getLogger("emupipeline.exec")


def _env(extra: Mapping[str, str] | None) -> dict[str, str] | None:
    if not extra:
        return None
    merged = dict(os.environ)
    merged.update(extra)
    return merged


def _show(cmd: Sequence[str]) -> str:
    return shlex.join(str(c) for c in cmd)


def run(
    cmd: Sequence[str],
    *,
    timeout: float | None,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    text: bool = True,
) -> subprocess.CompletedProcess[Any]:
    """Run `cmd` and wait. Return the code, stdout, and stderr (text, or bytes with text=False)."""
    args = [str(c) for c in cmd]
    _log.debug("exec: %s", _show(args))
    return subprocess.run(  # noqa: S603 — arguments in a list, no shell
        args,
        stdin=subprocess.DEVNULL,  # a hidden question (password of 7z) reads an end of file and does not wait
        capture_output=True,
        text=text,
        errors="replace" if text else None,
        timeout=timeout,
        cwd=cwd,
        env=_env(env),
        check=False,  # pragma: no mutate — False is the default already; written to be clear
    )


@contextmanager
def lines(
    cmd: Sequence[str], *, env: Mapping[str, str] | None = None
) -> Iterator[subprocess.Popen[str]]:
    """
    Process with its output (stdout + stderr) to read line by line.

    At the end of the `with`, it waits for the end; `proc.returncode` is then available.
    """
    args = [str(c) for c in cmd]
    _log.debug("exec (line", _show(args))
    proc = subprocess.Popen(  # noqa: S603 — arguments in a list, no shell
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        bufsize=1,
        env=_env(env),
    )
    try:
        yield proc
    finally:
        proc.stdout.close()  # type: ignore[union-attr]  # — stdout=PIPE: it is never None
        proc.wait()


STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)


def was_stopped(returncode: int) -> bool:
    """Did the program stop because of Ctrl+C or a request to stop (not a defect of the file)?"""
    return -returncode in STOP_SIGNALS


def spawn(cmd: Sequence[str]) -> None:
    """Start `cmd` disconnected from this process and do not wait."""
    args = [str(c) for c in cmd]
    _log.debug("exec (spawn): %s", _show(args))
    subprocess.Popen(  # noqa: S603 — arguments in a list, no shell
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
