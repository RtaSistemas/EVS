"""
One run that changes files at a time, between processes (failure report, item 4).

The panel refused two runs at the same time already, but the terminal and the panel (or two
terminals) could change the same library together. `hold()` takes an exclusive `flock` on
`<base_dir>/.emupipeline/run.lock`:

- it is a lock of the operating system: if the process stops or is killed, the lock goes away;
- the second one gets `RunInProgress` with the PID, what is in progress, and its start time;
- only an operation that changes files holds it (normal run of steps, restore and delete of kept
  files); simulate and audit change nothing and do not need it.
"""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


class RunInProgress(RuntimeError):
    """A different run changes the files of this library now."""


def lock_path(base_dir: Path) -> Path:
    """The lock file (in the state folder of the library)."""
    return base_dir / ".emupipeline" / "run.lock"


def _holder(fd: int) -> str:
    """Who holds the lock, as it wrote itself (or a general text)."""
    try:
        text = os.pread(fd, 200, 0).decode("utf-8", "replace").strip()
    except OSError:
        text = ""  # pragma: no mutate — None also goes to the general text below
    return text or "a different process"


@contextmanager
def hold(base_dir: Path, what: str) -> Iterator[None]:
    """
    Hold the lock of this library while the block runs.

    Raises:
        RunInProgress: a different process (or a different run of this one) holds it already.
    """
    path = lock_path(base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RunInProgress(
                f"a different run is changing the files of this library ({_holder(fd)}). Wait "
                "until it stops."
            ) from None
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"PID {os.getpid()}, {what}, since {datetime.now():%H:%M:%S}".encode(), 0)
        yield
    finally:
        os.close(fd)  # the close releases the flock
