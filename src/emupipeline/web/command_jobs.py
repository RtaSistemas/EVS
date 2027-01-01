"""
Upscale benchmark and catalog scan from the panel (EVS-WO-007 T2/T4).

As for the installation of tools (`tools_jobs.py`), the panel does not do the work in its own
process. It runs the same command as the terminal as a subprocess, and gives each line of the output
to the browser (event `cmd`). Only five commands, with parameters that are validated here. No text
of the browser becomes an argument without these rules.
"""

from __future__ import annotations

import re
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.exec import lines as output_lines
from emupipeline.web import idle
from emupipeline.web.idle import IdleGuard, stop_gently

if TYPE_CHECKING:
    from emupipeline.web.runner import EventLog

KINDS = ("upscale-bench", "catalog-scan", "catalog-import-dat", "dats-fetch", "archive-pack")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_DEVICE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
_MIN_TILE = 32
_DAT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ().,'&+_\[\]!~-]{0,199}\.(dat|xml)$", re.IGNORECASE)
_MATCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ().,'&+_\[\]!~-]{0,99}$")
_MAX_NAMES = 10


class CommandError(ValueError):
    """Incorrect request (a parameter that does not obey the rules)."""


def self_command(*args: str) -> list[str]:
    """
    `emupipeline <args>` as a subprocess, with the same program that runs the panel.

    In the binary of PyInstaller (`sys.frozen`) the binary itself is the command; installed as a
    package, it is the interpreter with `-m emupipeline`.
    """
    if getattr(sys, "frozen", False):  # pragma: no mutate — None and False are false
        return [sys.executable, *args]
    return [sys.executable, "-m", "emupipeline", *args]


def _int(value: Any, name: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise CommandError(f"{name} must be an integer from {low} to {high}.")
    return value


def _existing(value: Any, name: str, *, folder: bool) -> str:
    path = Path(str(value or ""))  # pragma: no mutate — any text that is not absolute is refused in the same way  # fmt: skip
    if not path.is_absolute():
        raise CommandError(f"{name}: use an absolute path.")
    if not (path.is_dir() if folder else path.is_file()):
        found = "cannot find the folder" if folder else "cannot find the file"
        raise CommandError(f"{name}: {found}: {path}")
    return str(path)


def _bench_args(params: dict[str, Any]) -> list[str]:
    args: list[str] = []
    if params.get("models"):
        models = params["models"]
        if not isinstance(models, list) or not all(
            isinstance(m, str) and _NAME.match(m) for m in models
        ):
            raise CommandError("models: the model names are not valid.")
        args.extend(["--models", ",".join(models)])
    if params.get("tiles"):
        tiles = [_int(t, "tiles", 0, 4096) for t in params["tiles"]]
        if any(0 < t < _MIN_TILE for t in tiles):
            raise CommandError(f"tiles: 0 (automatic) or {_MIN_TILE} or more.")
        args += ["--tiles", ",".join(str(t) for t in tiles)]
    if params.get("images") is not None:
        args += ["--images", str(_int(params["images"], "images", 1, 50))]
    if params.get("scale") is not None:
        args += ["--scale", str(_int(params["scale"], "scale", 2, 4))]
    return args


def _scan_args(params: dict[str, Any]) -> list[str]:
    path = _existing(params.get("path"), "path", folder=True)
    device = str(params.get("device") or "")
    if not _DEVICE.match(device):
        raise CommandError(
            "device: use letters, numbers, periods, hyphens, or underscores (up to 40)."
        )
    args = [path, "--device", device]
    if params.get("system"):
        system = str(params["system"])
        if not _DEVICE.match(system):
            raise CommandError("system: the name is not valid.")
        args += ["--system", system]
    for flag, key in (("--full", "full"), ("--rescan", "rescan")):
        if params.get(key):
            args.append(flag)
    if params.get("threads") is not None:
        args += ["--threads", str(_int(params["threads"], "threads", 1, 16))]
    if params.get("dry_run"):
        args.append("--dry-run")
    return args


def _dat_args(params: dict[str, Any]) -> list[str]:
    files = params.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= 10:  # noqa: PLR2004 — limit of the panel
        raise CommandError("files: from 1 to 10 DAT files.")
    return [_existing(f, "files", folder=False) for f in files]  # pragma: no mutate — None is also false  # fmt: skip


def _dats_args(params: dict[str, Any]) -> list[str]:
    from emupipeline.dats.manifest import SOURCES

    source = params.get("source")
    if source not in [s.id for s in SOURCES]:
        raise CommandError("source: unknown DAT source.")
    names = params.get("names") or []
    if (
        not isinstance(names, list)
        or len(names) > _MAX_NAMES
        or not all(isinstance(n, str) and _DAT_NAME.match(n) for n in names)
    ):
        raise CommandError("names: up to 10 valid names of DAT files.")
    args = [str(source), *names]
    match = params.get("match")
    if match:
        if not isinstance(match, str) or not _MATCH.match(match):
            raise CommandError("match: simple text of up to 100 characters.")
        args += ["--match", match]
    return args


class CommandJobs:
    """One command at a time, with events in the EventLog of the panel."""

    def __init__(self, events: EventLog) -> None:
        self.events = events
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._proc: Any = None  # subprocess.Popen of the current command (to cancel it)
        # Between start() and the Popen: a Cancel here is done when the process exists.
        self._launching = False  # pragma: no mutate — None and False give the same (false)
        self._cancelled = False  # pragma: no mutate — None and False give the same (false)
        self.last: dict[str, Any] | None = None

    @property
    def running(self) -> bool:
        """True while the subprocess runs."""
        return self._thread is not None and self._thread.is_alive()

    def build_command(self, kind: str, params: dict[str, Any]) -> list[str]:
        """
        The command of the terminal for this request.

        Raises:
            CommandError: unknown command or incorrect parameter.
        """
        if kind == "upscale-bench":
            return self_command("upscale-bench", *_bench_args(params))
        if kind == "catalog-scan":
            return self_command("catalog", "scan", *_scan_args(params))
        if kind == "catalog-import-dat":
            return self_command("catalog", "import-dat", *_dat_args(params))
        if kind == "dats-fetch":
            return self_command("dats", "fetch", *_dats_args(params))
        if kind == "archive-pack":
            return self_command(
                "archive", "pack", *(["--dry-run"] if params.get("dry_run") else [])
            )
        raise CommandError(f"Unknown command: {kind}")

    def start(self, kind: str, params: dict[str, Any]) -> dict[str, Any]:
        """
        Start the command in the background.

        Raises:
            CommandError: incorrect request.
            RuntimeError: a command is in progress already.
        """
        cmd = self.build_command(kind, params)
        with self._lock:
            if self.running:
                raise RuntimeError("A command is in progress already.")
            job = {
                "id": f"cmd-{int(time.time() * 1000)}",
                "kind": kind,
                "status": "running",
                "started": time.time(),
                "finished": None,
                "returncode": None,
            }
            self.last = job
            started = dict(job)  # before the thread: it can end and change the job
            self.events.publish("cmdjob", job=started)
            self._launching = True
            self._thread = threading.Thread(
                target=self._run, args=(job, cmd), name="emupipeline-command", daemon=True
            )
            self._thread.start()
        return started

    def cancel(self) -> bool:
        """
        Stop the command in progress (forgotten password, stopped download).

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
            self._cancelled = False  # pragma: no mutate — None and False give the same (false)
        return False

    def wait(self, timeout: float | None = None) -> None:
        """Wait for the end of the current command (used in tests)."""
        if self._thread is not None:
            self._thread.join(timeout)  # pragma: no mutate — None: only if the command hangs

    def _run(self, job: dict[str, Any], cmd: list[str]) -> None:
        code = -1
        try:
            # No buffer: in a pipe the print of Python comes out only at the end, and the guard of
            # silence would think that a long benchmark that works is stopped.
            with (
                output_lines(cmd, env={"PYTHONUNBUFFERED": "1"}) as proc,
                IdleGuard(proc, limit_s=idle.COMMAND_IDLE_S) as guard,
            ):
                with self._lock:
                    self._proc = proc
                    self._launching = False  # pragma: no mutate — only read as a boolean
                    stop_now = self._cancelled
                if stop_now:
                    self._stop(proc)
                if proc.stdout is None:  # pragma: no cover — stdout=PIPE: it only narrows the type
                    raise RuntimeError("invalid internal state: proc.stdout is None")  # pragma: no mutate — unreachable  # fmt: skip
                for line in proc.stdout:
                    guard.touch()
                    text = line.rstrip()
                    if text:
                        self.events.publish("cmd", job=job["id"], line=text)
            code = proc.returncode
            if guard.expired:
                self.events.publish("cmd", job=job["id"], line=guard.message())
        except OSError as exc:
            self.events.publish("cmd", job=job["id"], line=f"Cannot start: {exc}")
        with self._lock:
            self._proc = None
            self._launching = False  # pragma: no mutate — only read as a boolean
            cancelled, self._cancelled = self._cancelled, False
        job["returncode"] = code
        job["status"] = "cancelled" if cancelled else "done" if code == 0 else "failed"
        job["finished"] = time.time()
        self.events.publish("cmdjob", job=dict(job))
