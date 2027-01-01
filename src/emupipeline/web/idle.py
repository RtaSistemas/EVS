"""
A process of the panel without output for too long is stopped.

The installation of tools and the commands (benchmark, catalog, DATs, pack) run as a subprocess and
write the progress line by line. One that writes nothing for `limit_s` seconds hangs (forgotten
password window, stopped download). The guard stops it, and the panel accepts other tasks again. The
limit is for the silence, not for the total time: a long scan that continues to write is never cut.

A stop (guard or Cancel button) sends SIGINT first: the Python command gets a KeyboardInterrupt and
does its cleanup (temporary files of the benchmark, partial downloads). Only if it does not end in
`grace_s` comes the SIGTERM, and then the SIGKILL. The panel cannot stop a process that became root
(pkexec after the password): `stop_gently` returns False, and the caller tells this to the user.
"""

from __future__ import annotations

import signal
import threading
import time
from typing import Any

# Minutes without a line of output until the stop.
COMMAND_IDLE_S = 60 * 60
TOOLS_IDLE_S = 20 * 60
# Seconds between the SIGINT and the SIGTERM (and between the SIGTERM and the SIGKILL).
GRACE_S = 10.0


def stop_gently(proc: Any, *, grace_s: float = GRACE_S) -> bool:
    """
    Ask `proc` to stop: SIGINT now; SIGTERM and SIGKILL later, if it does not end.

    Returns:
        False if the signal could not be sent (process of root, or already ended).
    """
    try:
        proc.send_signal(signal.SIGINT)
    except (PermissionError, ProcessLookupError):
        return False

    def escalate() -> None:
        for last in (proc.terminate, proc.kill):
            deadline = time.monotonic() + grace_s
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    return
                time.sleep(min(0.1, grace_s / 4))
            try:
                last()
            except (PermissionError, ProcessLookupError):
                return

    threading.Thread(target=escalate, name="emupipeline-stop", daemon=True).start()
    return True


class IdleGuard:
    """Stop `proc` if there is no `touch()` for `limit_s` seconds (use it with `with`)."""

    def __init__(self, proc: Any, *, limit_s: float, check_s: float | None = None) -> None:
        self.proc = proc
        self.limit_s = limit_s
        self.check_s = check_s if check_s is not None else min(1.0, limit_s / 4)
        self.expired = False
        self._last = time.monotonic()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def touch(self) -> None:
        """The process wrote something: the clock starts again."""
        self._last = time.monotonic()

    def message(self) -> str:
        """What the panel shows when the guard stops the process."""
        minutes = round(self.limit_s / 60)
        return f"Stopped: {minutes} min with no output. The process was stopped."

    def __enter__(self) -> IdleGuard:
        self._last = time.monotonic()
        self._thread = threading.Thread(target=self._watch, name="emupipeline-idle", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()

    def _watch(self) -> None:
        while not self._stop.wait(self.check_s):
            if self.proc.poll() is not None:
                return
            if time.monotonic() - self._last > self.limit_s:
                # It tells "stopped" only if the signal could be sent (root: it cannot).
                self.expired = stop_gently(self.proc)
                return
