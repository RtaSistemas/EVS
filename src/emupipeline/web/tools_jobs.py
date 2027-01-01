"""
Installation of tools from the web panel.

The panel does not install in its own process. It runs the same command as the terminal (`python -m
emupipeline tools install … --json`) as a subprocess, and gives each JSON line to the browser as a
"tool" event. Thus:

  - the behavior is identical to the terminal;
  - for the destination of the system (/opt), the subprocess runs with `pkexec`, which shows the
    password window of the system. Only the installation gets root; the server continues as the
    user.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.exec import lines as output_lines
from emupipeline.tools.manifest import get_tool
from emupipeline.tools.prefix import privilege_helper, resolve_prefix
from emupipeline.web import idle
from emupipeline.web.command_jobs import self_command
from emupipeline.web.idle import IdleGuard, stop_gently

if TYPE_CHECKING:
    from emupipeline.web.runner import EventLog

ACTIONS = ("install", "update", "remove")
PKEXEC_CANCELLED = (126, 127)  # the user closed the password window or did not authorize


class ToolJobError(ValueError):
    """Incorrect or impossible request (example: it needs root and there is no pkexec)."""


def _unsafe_dir(path: Path) -> bool:
    """
    True if `path` exists and this user (or a user that is not root) can replace it.

    Writable by this user (also folders such as /tmp, with a sticky bit), or with an owner that is
    not root. A path that does not exist does not count: the folder above, which is also examined,
    decides who can make it.
    """
    try:
        owner = os.stat(path).st_uid  # noqa: PTH116 — os.stat, simulated in the tests together with os.access
    except OSError:
        return False
    return owner != 0 or os.access(path, os.W_OK)


def _search_path_ahead(package_parent: Path) -> list[Path]:
    """
    Entries of sys.path that the Python of root would read before the folder of the package.

    The one of the script or current folder is left out (`sys.path[0]`: the command with root runs
    with `-I`, which does not add it). The site-packages of this user is also left out (root uses
    its own, and `-I` also disables this one). Without the folder of the package in the sys.path
    (editable installation), the full sys.path is used.
    """
    import site

    entries = list(sys.path)
    if entries and not sys.flags.safe_path:
        entries = entries[1:]
    user_site = Path(site.getusersitepackages()).resolve()
    ahead: list[Path] = []
    for entry in entries:
        path = Path(entry or os.curdir).resolve()
        if path == package_parent:
            break
        if path != user_site:
            ahead.append(path)
    return ahead


def user_writable_code() -> list[Path]:
    """
    What pkexec would run as root and this user can change.

    Rule of the safe path: these must belong to root and not be writable by this user:
    - the program (frozen binary or interpreter, the link and the destination);
    - the folder of the package `emupipeline`, and each entry of sys.path that is read before it;
    - ALL the folders above each one, up to `/`.
    One writable folder above is sufficient (a venv of root in the home) to rename and replace the
    code that will get the administrator password.
    """
    exe = Path(sys.executable)
    roots = [exe, exe.resolve()]
    if not getattr(sys, "frozen", False):
        import emupipeline

        package = Path(emupipeline.__file__).resolve().parent
        roots += [package, *_search_path_ahead(package.parent)]
    candidates = [p for root in roots for p in (root, *root.parents)]
    unique = list(dict.fromkeys(candidates))
    return [p for p in unique if _unsafe_dir(p)]


def _root_helper(root: Path, action: str, tools: list[str]) -> str:
    """
    The pkexec to run the installation as root, or the refusal with the way to do it in the
    terminal.

    Raises:
        ToolJobError: no pkexec, or this user can write the code that would run as root.
    """
    terminal = f"sudo emupipeline tools {action} {' '.join(tools)} --prefix system"
    helper = privilege_helper()
    if helper is None:
        raise ToolJobError(
            f"To install in {root}, the administrator password is necessary, but pkexec is "
            f'not available. Select "This user" or run in the terminal: {terminal}'
        )
    writable = user_writable_code()
    if writable:
        raise ToolJobError(
            f"The panel does not install in {root} as administrator: this user can change the "
            f'code that would run as root ({", ".join(map(str, writable))}). Select "This '
            f'user" or run in the terminal: {terminal}'
        )
    return helper


class ToolJobs:
    """One installation (or removal) at a time, with events in the EventLog of the panel."""

    def __init__(self, events: EventLog) -> None:
        self.events = events
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._proc: Any = None  # subprocess.Popen of the current command (to cancel it)
        # Between start() and the Popen: a Cancel here is done when the process exists.
        self._launching = False
        self._cancelled = False
        self.last: dict[str, Any] | None = None

    @property
    def running(self) -> bool:
        """True while the subprocess of the installation runs."""
        return self._thread is not None and self._thread.is_alive()

    def build_command(
        self, action: str, tools: list[str], prefix: str, force: bool = False, latest: bool = False
    ) -> tuple[list[str], bool]:
        """
        Command to run, and if it will ask for a password.

        Raises:
            ToolJobError: unknown action or tool, or root is necessary and there is no pkexec.
        """
        if action not in ACTIONS:
            raise ToolJobError(f"Unknown action: {action}")
        if not tools and action != "update":
            raise ToolJobError("Select one tool or more.")
        try:
            for tool_id in tools:
                get_tool(tool_id)
            target = resolve_prefix(prefix)
        except (KeyError, ValueError) as exc:
            raise ToolJobError(str(exc.args[0] if exc.args else exc)) from exc

        cmd = self_command("tools", action, *tools, "--prefix", target.kind, "--json")
        if action != "remove":
            cmd.append("--yes")
        if force and action != "remove":
            cmd.append("--force")
        # The panel can ask for the newest version, but never for --allow-unverified (only
        # terminal).
        if latest and action != "remove":
            cmd.append("--latest")

        elevate = target.needs_root and os.geteuid() != 0
        if elevate:
            if not getattr(sys, "frozen", False):
                cmd.insert(
                    1, "-I"
                )  # root ignores PYTHON*, the current folder, and the site of the user
            cmd = [_root_helper(target.root, action, tools), *cmd]
        return cmd, elevate

    def start(
        self,
        action: str,
        tools: list[str],
        prefix: str = "auto",
        force: bool = False,
        latest: bool = False,
    ) -> dict[str, Any]:
        """
        Start the installation in the background.

        Raises:
            ToolJobError: incorrect request.
            RuntimeError: an installation is in progress already.
        """
        cmd, elevate = self.build_command(action, tools, prefix, force, latest)
        with self._lock:
            if self.running:
                raise RuntimeError("An installation is in progress already.")
            job = {
                "id": f"tools-{int(time.time() * 1000)}",
                "action": action,
                "tools": tools,
                "prefix": prefix,
                "elevate": elevate,
                "status": "running",
                "started": time.time(),
                "finished": None,
                "returncode": None,
            }
            self.last = job
            started = dict(job)  # before the thread: it can end and change the job
            self.events.publish("toolsjob", job=started)
            self._launching = True
            self._thread = threading.Thread(
                target=self._run, args=(job, cmd), name="emupipeline-tools", daemon=True
            )
            self._thread.start()
        return started

    def cancel(self) -> bool:
        """
        Stop the installation in progress (forgotten password, stopped download).

        Returns:
            True if there was a process and it got the request to end (or, if it is still at its
            start, if it will be stopped when it exists).
        """
        with self._lock:
            if self._launching:
                self._cancelled = True  # the process does not exist yet: _run stops it at its start
                return True
            proc = self._proc
            if proc is None or proc.poll() is not None:
                return False
            self._cancelled = True
        return self._stop(proc)

    def _stop(self, proc: Any) -> bool:
        if stop_gently(proc):
            return True
        # The signal could not be sent (an installation in /opt already runs as root).
        with self._lock:
            self._cancelled = False
        return False

    def wait(self, timeout: float | None = None) -> None:
        """Wait for the end of the current installation (used in tests)."""
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self, job: dict[str, Any], cmd: list[str]) -> None:
        if job["elevate"]:
            self.events.publish(
                "tool",
                event={
                    "type": "log",
                    "tool": "",
                    "level": "INFO",
                    "msg": "Waiting for the administrator password…",
                },
            )
        code = -1
        try:
            with output_lines(cmd) as proc, IdleGuard(proc, limit_s=idle.TOOLS_IDLE_S) as guard:
                with self._lock:
                    self._proc = proc
                    self._launching = False
                    stop_now = self._cancelled
                if stop_now:
                    self._stop(proc)
                if proc.stdout is None:
                    raise RuntimeError("invalid internal state: proc.stdout is None")
                for line in proc.stdout:
                    guard.touch()
                    self._relay(line)
            code = proc.returncode
            if guard.expired:
                self.events.publish(
                    "tool", event={"type": "error", "tool": "", "msg": guard.message()}
                )
        except OSError as exc:
            self.events.publish(
                "tool",
                event={"type": "error", "tool": "", "msg": f"Cannot start: {exc}"},
            )
        if job["elevate"] and code in PKEXEC_CANCELLED:
            self.events.publish(
                "tool",
                event={
                    "type": "error",
                    "tool": "",
                    "msg": ("The password was cancelled or was not accepted."),
                },
            )
        with self._lock:
            self._proc = None
            self._launching = False
            cancelled, self._cancelled = self._cancelled, False
        job["returncode"] = code
        job["status"] = "cancelled" if cancelled else "done" if code == 0 else "failed"
        job["finished"] = time.time()
        self.events.publish("toolsjob", job=dict(job))

    def _relay(self, line: str) -> None:
        text = line.strip()
        if not text:
            return
        try:
            event = json.loads(text)
            if not isinstance(event, dict):
                raise ValueError
        except ValueError:
            event = {"type": "log", "tool": "", "level": "INFO", "msg": text}
        self.events.publish("tool", event=event)
