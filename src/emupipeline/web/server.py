"""
Web panel of EmuPipeline (Control Center).

Local FastAPI server that replaces the old TUI. It has no pipeline logic: it reads the
configuration, lists the steps, and gives the run to the `JobManager` (web/runner.py). The progress
gets to the browser with Server-Sent Events in /api/events.

Install the extras and run::

    pip install "emupipeline[web]"
    emupipeline --web

Security: the server is for local use. By default it listens only on 127.0.0.1 and refuses requests
with a Host header that is not localhost (protection against DNS rebinding). There is no login.
"""

from __future__ import annotations

import asyncio
import errno
import fcntl
import ipaddress
import json
import os
import secrets
import socket
import sqlite3
import struct
import threading
import time
import webbrowser
from dataclasses import asdict
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.responses import JSONResponse as _JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from emupipeline.core import favorites
from emupipeline.core import presets as preset_mod
from emupipeline.core.exec import spawn
from emupipeline.core.needs import missing_inputs
from emupipeline.core.settings import SettingsError
from emupipeline.tools.locate import binary_or_name
from emupipeline.web import originals_api, preview, settings_api, triage_view
from emupipeline.web.command_jobs import CommandError, CommandJobs
from emupipeline.web.runner import (
    JobBusyError,
    JobManager,
    JobRequestError,
)
from emupipeline.web.security import SecurityMiddleware
from emupipeline.web.tools_jobs import ToolJobError, ToolJobs

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

UI_DIR = Path(__file__).resolve().parent / "ui"

# Folders of the config that the panel shows. (key, label, type)
PATH_FIELDS: list[tuple[str, str, str]] = [
    ("dat_file", "Master DAT", "file"),
    ("catver_ini", "catver.ini", "file"),
    ("input_roms", "ROMs (input)", "dir"),
    ("images", "Pictures", "dir"),
    ("images_inbox", "Pictures (inbox)", "dir"),
    ("videos", "Videos", "dir"),
    ("output_roms", "ROMs (output)", "dir"),
    ("output_dats", "Generated DATs", "dir"),
    ("output_xml", "gamelist.xml", "file"),
    ("output_reports", "Reports", "dir"),
    ("output_logs", "Logs", "dir"),
]

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

# Types that the folder of reports serves (all others give 404): extension → Content-Type.
REPORT_TYPES = {
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json",
    ".html": "text/html; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
}


def _app_version() -> str:
    from emupipeline import __version__

    return __version__


def _load_cfg() -> tuple[Any, str | None]:
    """Return (cfg, error). It never raises: the panel must open also without a config."""
    from emupipeline.core.settings import SettingsError

    try:
        from emupipeline.core.config import get_config

        cfg = get_config()

        return cfg, None
    except (FileNotFoundError, SystemExit, OSError, ValueError, SettingsError) as exc:
        return None, str(exc).strip()


def _missing_tools(step_id: str, cfg: Any, found: dict[str, bool]) -> list[dict[str, str]]:
    """Tools that the step needs and that were not found."""
    from emupipeline.tools.manifest import TOOLS

    needed = [t for t in TOOLS if step_id in t.needed_by]
    if step_id == "rom_manager" and cfg is not None and not cfg.get("roms", "enable_igir", True):
        needed = [t for t in needed if t.id != "igir"]
    return [{"id": t.id, "label": t.label} for t in needed if not found.get(t.id, False)]


def _missing_paths(needs: tuple[str, ...], cfg: Any) -> list[dict[str, str]]:
    """Inputs of the step that do not exist (core.needs), for the tag "missing: …"."""
    if cfg is None:
        return []
    return [{"key": m.key, "label": m.label} for m in missing_inputs(needs, cfg)]


# /api/open-folder without xdg-open: what to install, and the folder to open by hand.
_NO_XDG_OPEN = (
    "Cannot find xdg-open, which opens the folder in the file manager. It is in the package "
    "xdg-utils: sudo dnf install xdg-utils (Fedora), sudo apt install xdg-utils "
    "(Debian/Ubuntu), or sudo pacman -S xdg-utils (Arch). The folder is: {path}"
)


# Steps that work in place (EVS-WO-005): the previous file goes to the folder of kept files.
IN_PLACE_STEPS = {
    "convert_webp", "upscale_images", "image_presets", "image_normalize", "optimize_videos",
}  # fmt: skip


def _step_warnings(step_id: str, cfg: Any) -> list[str]:
    """Risk warnings of a step, from the current configuration."""
    warnings: list[str] = []
    if step_id in IN_PLACE_STEPS:
        warnings.append(
            "Writes in place; the old file stays in .emupipeline-original (you can restore it)."
        )
    if step_id == "dat_split":
        warnings.append(
            "Writes the DATs again. Those that change stay in .emupipeline-original (you can "
            "restore them); the master DAT does not change."
        )
    if step_id == "rom_manager":
        warnings.append(
            "Copies to ROMs (output); the input folder is only read. An incorrect or damaged "
            "ROM in the output is replaced, and the old one stays in .emupipeline-original "
            "(you can restore it)."
        )
    if cfg is None:
        return warnings
    if step_id == "compress_roms" and cfg.get("compress", "delete_original", False):
        warnings.append(
            "After the check, moves the original disc image; it stays in "
            ".emupipeline-original (you can restore it)."
        )
    return warnings


# ---------------------------------------------------------------------------
# Models of the requests
# ---------------------------------------------------------------------------


class RunRequest(BaseModel):
    """Request for a run from the panel."""

    steps: list[str] = Field(..., min_length=1, description="IDs of the steps")
    mode: Literal["normal", "dry-run", "audit"] = "dry-run"
    stop_on_error: bool = True
    threads: int | None = Field(None, ge=1, le=64)
    reverify: bool = False  # checks what exists and makes again what fails (--reverify)
    keep_order: bool = False  # in the sequence of `steps`, and not in the recommended one


class FavoriteRequest(BaseModel):
    """Favorite to save; core.favorites checks it and tells what it refused."""

    name: str = Field(max_length=200)
    steps: list[str] = Field(max_length=100)
    mode: str = Field("dry-run", max_length=20)
    threads: int | None = None
    stop_on_error: bool = True
    reverify: bool = False
    replace: bool = False  # replaces the one that has this name


class FavoriteName(BaseModel):
    """Favorite to delete."""

    name: str = Field(max_length=200)


class ToolsRequest(BaseModel):
    """Request for a plan or for an installation of tools."""

    action: Literal["install", "update", "remove"] = "install"
    tools: list[str] = Field(default_factory=list, max_length=20)
    prefix: Literal["auto", "user", "system"] = "auto"
    force: bool = False
    latest: bool = False  # newest version, not tested (the default is the tested one)


class PreviewRequest(BaseModel):
    """Preview of a preset: known folder, picture relative to it, name of the preset."""

    folder: str = Field(max_length=40)
    image: str = Field(max_length=1000)
    preset: str = Field(max_length=80)


class SettingsRequest(BaseModel):
    """Save the configuration: the values and the version that the panel read (0 = none)."""

    values: dict[str, Any]
    expected: int | None = None


class RestoreRequest(BaseModel):
    """Go back to an old version of the configuration."""

    revision: int


class RestoreOriginalsRequest(BaseModel):
    """Restore the kept files of a run."""

    run_id: str = Field(max_length=80)
    dry_run: bool = False
    replace_existing: bool = False


class PurgeOriginalsRequest(BaseModel):
    """Delete permanently the runs older than N days (0 = all, with `everything`)."""

    older_than_days: float = Field(ge=0, le=36500)
    dry_run: bool = False
    everything: bool = False


class BenchRequest(BaseModel):
    """Upscale benchmark (the same options as `emupipeline upscale-bench`)."""

    models: list[str] = Field(default_factory=list, max_length=20)
    tiles: list[int] = Field(default_factory=list, max_length=10)
    images: int | None = None
    scale: int | None = None


class CatalogScanRequest(BaseModel):
    """Catalog scan (the same options as `emupipeline catalog scan`)."""

    path: str = Field(max_length=1000)
    device: str = Field(max_length=40)
    system: str | None = Field(None, max_length=40)
    full: bool = False
    rescan: bool = False
    threads: int | None = None
    dry_run: bool = False


class CatalogImportRequest(BaseModel):
    """Import DATs into the catalog."""

    files: list[str] = Field(max_length=10)


class DatsFetchRequest(BaseModel):
    """Download DATs (the same options as `emupipeline dats fetch`)."""

    source: str = Field(max_length=40)
    names: list[str] = Field(default_factory=list, max_length=10)
    match: str | None = Field(None, max_length=100)


class ArchivePackRequest(BaseModel):
    """Pack what was downloaded (`emupipeline archive pack`); nothing is sent."""

    dry_run: bool = False


class MakeDirRequest(BaseModel):
    """Make a new folder in another one, in the folder selector."""

    parent: str = Field(max_length=1000)
    name: str = Field(max_length=300)


class OpenFolderRequest(BaseModel):
    """Request to open a known folder of the config in the file manager."""

    key: str = Field(..., description="Key in paths (example: output_reports)")


# ---------------------------------------------------------------------------
# Factory of the application
# ---------------------------------------------------------------------------


class JSONResponse(_JSONResponse):
    """JSON in ASCII: a file name that is not UTF-8 becomes an escape (the default one raised an
    exception)."""

    def render(self, content: Any) -> bytes:
        """The body of the response."""
        return json.dumps(content, ensure_ascii=True, allow_nan=False).encode("ascii")


def create_app(  # noqa: C901, PLR0915 — long function that existed; a split needs tests for each branch (pending)
    manager: JobManager | None = None,
    allowed_hosts: list[str] | None = None,
    token: str | None = None,
) -> FastAPI:
    """
    Make the FastAPI application.

    Args:
        manager: JobManager to use (tests can give their own).
        allowed_hosts: accepted values in the Host header. Default: only loopback.
        token: secret of this run, necessary in /api (only on the network; None = loopback).
    """
    app = FastAPI(
        default_response_class=JSONResponse,
        title="EmuPipeline Control Center",
        version=_app_version(),
        # No Swagger UI: it loads scripts from a CDN, which the CSP prohibits (T15).
        docs_url=None,
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        """422 as the one of FastAPI; a text that is not UTF-8 gets a sentence that a person can
        understand."""
        errors = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
        if any(e["type"] == "string_unicode" for e in errors):
            told = "The name of the file is not UTF-8 (it is from an old disk). Change its name."
            return JSONResponse({"detail": told}, status_code=422)
        return JSONResponse({"detail": errors}, status_code=422)

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=allowed_hosts or ["127.0.0.1", "localhost", "[::1]", "testserver"],
    )
    # Outside all the others: Origin (CSRF) and CSP/nosniff in each response (WO-001 T15).
    app.add_middleware(SecurityMiddleware, token=token)
    jobs = manager or JobManager()
    app.state.jobs = jobs
    # Set when the server is about to stop: it closes the SSE streams. If not, uvicorn would wait
    # for connections that never end.
    stopping = threading.Event()
    app.state.stopping = stopping
    tool_jobs = ToolJobs(jobs.events)
    app.state.tool_jobs = tool_jobs
    command_jobs = CommandJobs(jobs.events)
    app.state.command_jobs = command_jobs
    # One task at a time (steps, tools, command): the check and the start are under the same lock.
    # If not, two tabs can pass the check at the same time.
    start_lock = threading.Lock()
    app.state.start_lock = start_lock
    # Restore or delete of kept files in progress ("restore"/"purge"); changes under start_lock.
    originals_task: dict[str, str | None] = {"running": None}

    def _busy() -> JSONResponse | None:
        """409 if a task is in progress; None if the panel is free."""
        if jobs.running:
            detail = "Wait until the run of steps stops."
        elif tool_jobs.running:
            detail = "Wait until the installation of tools stops."
        elif command_jobs.running:
            detail = "Wait until the current command stops."
        elif originals_task["running"] == "restore":
            detail = "Wait until the restore of kept files stops."
        elif originals_task["running"] == "purge":
            detail = "Wait until the deletion of kept files stops."
        else:
            return None
        return JSONResponse({"detail": detail}, status_code=409)

    # ── information ───────────────────────────────────────────────────────

    @app.get("/api/info")
    def info() -> dict[str, Any]:
        """Version, config file, and status of each configured folder."""
        cfg, error = _load_cfg()
        data: dict[str, Any] = {
            "version": _app_version(),
            "config_error": error,
            "configured": cfg is not None,
            "config_origin": None,
            "base_dir": None,
            "paths": [],
            "threads": None,
        }
        if cfg is None:
            return data
        data["config_origin"] = cfg.origin
        data["base_dir"] = str(cfg.base_dir)
        data["threads"] = cfg.get("global", "threads")
        for key, label, kind in PATH_FIELDS:
            raw = cfg.get("paths", key)
            path = Path(str(raw)).expanduser() if raw else None
            if path is None:
                status = "unset"
            elif path.is_dir() if kind == "dir" else path.is_file():
                status = "ok"
            else:  # the step makes the output
                status = "pending" if key.startswith("output_") else "missing"
            data["paths"].append(
                {
                    "key": key,
                    "label": label,
                    "kind": kind,
                    "path": str(path) if path else None,
                    "status": status,
                }
            )
        return data

    @app.post("/api/config/reload")
    def reload_config() -> JSONResponse:
        """Read the configuration of the database again (saved by the terminal or a different tab)."""
        # Under start_lock: a task that starts now would have its log handlers closed.
        with start_lock:
            if jobs.running:
                return JSONResponse({"detail": "Wait until the run stops."}, status_code=409)
            cfg, error = _load_cfg()
            if cfg is None:
                return JSONResponse({"detail": error}, status_code=500)
            try:
                from emupipeline.core.config import reload_config

                # New config for the next runs; a run in progress (there is none: 409 above) would
                # continue with its own.
                cfg = reload_config()
            except (FileNotFoundError, SystemExit, OSError, ValueError) as exc:
                return JSONResponse({"detail": str(exc).strip()}, status_code=500)
            # The log now goes to the folder of the new config (paths.output_logs).
            from emupipeline.core.logger import reset_loggers

            reset_loggers()
        return JSONResponse({"reloaded": True, "config_origin": cfg.origin})

    # ── settings (EVS-WO-006) ──────────────────────────────────────────

    @app.get("/api/settings")
    def settings_read() -> dict[str, Any]:
        """Current version: what is saved, what is valid (with defaults), and the schema of the
        screen."""
        return settings_api.read()

    @app.post("/api/settings")
    def settings_save(payload: SettingsRequest) -> JSONResponse:
        """Save a new version. Nothing incorrect is saved (422, field by field)."""
        status, body = settings_api.save(payload.values, payload.expected)
        if status == 200:
            body["applied"] = _apply_new_config()
        return JSONResponse(body, status_code=status)

    @app.get("/api/settings/history")
    def settings_history() -> dict[str, Any]:
        """Saved versions, from the newest to the oldest."""
        return settings_api.history()

    @app.get("/api/settings/revision/{revision}")
    def settings_revision(revision: int) -> JSONResponse:
        """The values of a version (to show what changed)."""
        status, body = settings_api.revision(revision)
        return JSONResponse(body, status_code=status)

    @app.post("/api/settings/restore")
    def settings_restore(payload: RestoreRequest) -> JSONResponse:
        """Go back to an old version (it becomes a new version)."""
        status, body = settings_api.restore(payload.revision)
        if status == 200:
            body["applied"] = _apply_new_config()
        return JSONResponse(body, status_code=status)

    # ── benchmark and catalog (EVS-WO-007 T2/T4) ──────────────────────

    def _start_command(kind: str, params: dict[str, Any]) -> JSONResponse:
        try:
            with start_lock:
                if (busy := _busy()) is not None:
                    return busy
                job = command_jobs.start(kind, params)
        except CommandError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        except RuntimeError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=409)
        return JSONResponse({"started": True, "job": job}, status_code=202)

    @app.post("/api/bench")
    def bench(payload: BenchRequest) -> JSONResponse:
        """Measure the time and the error of each upscale model on this computer."""
        return _start_command("upscale-bench", payload.model_dump(exclude_none=True))

    @app.post("/api/catalog/scan")
    def catalog_scan(payload: CatalogScanRequest) -> JSONResponse:
        """Scan a folder of ROMs of a device (only reads; writes to catalog.db)."""
        return _start_command("catalog-scan", payload.model_dump(exclude_none=True))

    @app.post("/api/catalog/import-dat")
    def catalog_import(payload: CatalogImportRequest) -> JSONResponse:
        """Import DATs into the catalog."""
        return _start_command("catalog-import-dat", payload.model_dump())

    @app.post("/api/dats/fetch")
    def dats_fetch(payload: DatsFetchRequest) -> JSONResponse:
        """Download DATs from a source (FBNeo, libretro, MAME)."""
        return _start_command("dats-fetch", payload.model_dump(exclude_none=True))

    @app.post("/api/archive/pack")
    def archive_pack(payload: ArchivePackRequest) -> JSONResponse:
        """Pack the downloaded tools and DATs in a backup folder. It sends nothing."""
        return _start_command("archive-pack", payload.model_dump())

    @app.get("/api/dats", response_model=None)
    def dats_view() -> dict[str, Any] | JSONResponse:
        """The sources of DATs and what was downloaded, with the status of each file."""
        from emupipeline.dats.manifest import SOURCES
        from emupipeline.dats.store import DatStore, dats_root

        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": error}, status_code=500)
        root = dats_root(cfg)
        return {
            "root": str(root),
            "sources": [
                {
                    "id": s.id,
                    "label": s.label,
                    "kind": s.kind,
                    "note": s.note,
                    "default_names": list(s.default_names),
                }
                for s in SOURCES
            ],
            "downloaded": [asdict(r) | {"path": str(r.path)} for r in DatStore(root).status()],
        }

    @app.get("/api/commands")
    def commands() -> dict[str, Any]:
        """The last command (benchmark or catalog), and if one is in progress."""
        return {"running": command_jobs.running, "last": command_jobs.last}

    @app.get("/api/catalog", response_model=None)
    def catalog_view() -> dict[str, Any] | JSONResponse:
        """Summary of the catalog: DATs, volumes, and identification for each system."""
        from emupipeline.catalog import status as catalog_status
        from emupipeline.catalog.db import CatalogError, configured_db_path, connect

        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": error}, status_code=500)
        db_path = configured_db_path(cfg)
        body: dict[str, Any] = {
            "db": str(db_path),
            "exists": db_path.is_file(),
            "volumes": [],
            "dats": [],
            "systems": [],
        }
        if not body["exists"]:
            return body
        try:
            conn = connect(db_path, create=False)
        except CatalogError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=500)
        try:
            body["volumes"] = [asdict(v) for v in catalog_status.volumes(conn)]
            body["dats"] = [asdict(d) for d in catalog_status.dats(conn)]
            body["systems"] = [
                {**asdict(s), "unidentified": s.unidentified}
                for s in catalog_status.system_summary(conn)
            ]
        finally:
            conn.close()
        return body

    # ── kept files (EVS-WO-007 T0) ───────────────────────────

    def _base_or_error() -> tuple[Path | None, JSONResponse | None]:
        cfg, error = _load_cfg()
        if cfg is None:
            return None, JSONResponse({"detail": error}, status_code=500)
        return Path(cfg.base_dir), None

    def _originals_change(
        task: str, change: Callable[[Path], tuple[int, dict[str, Any]]]
    ) -> JSONResponse:
        """Restore or delete kept files with the panel marked as busy (nothing starts in the
        middle)."""
        with start_lock:
            if (busy := _busy()) is not None:
                return busy
            base, error = _base_or_error()
            if base is None:
                return error  # type: ignore[return-value]  # — error exists when base is None
            originals_task["running"] = task
        try:
            status, body = change(base)
        finally:
            with start_lock:
                originals_task["running"] = None
        return JSONResponse(body, status_code=status)

    @app.get("/api/originals", response_model=None)
    def originals() -> dict[str, Any] | JSONResponse:
        """Runs with kept files (in `.emupipeline-original`) and the totals."""
        base, error = _base_or_error()
        if base is None:
            return error  # type: ignore[return-value]  # — error exists when base is None
        return originals_api.listing(base)

    @app.post("/api/originals/restore")
    def originals_restore(payload: RestoreOriginalsRequest) -> JSONResponse:
        """Put the files of a run back (it never overwrites without `replace_existing`)."""
        return _originals_change(
            "restore",
            lambda base: originals_api.restore(
                base,
                payload.run_id,
                dry_run=payload.dry_run,
                replace_existing=payload.replace_existing,
            ),
        )

    @app.post("/api/originals/purge")
    def originals_purge(payload: PurgeOriginalsRequest) -> JSONResponse:
        """Delete permanently the runs older than N days (frees the space)."""
        return _originals_change(
            "purge",
            lambda base: originals_api.purge(
                base,
                payload.older_than_days,
                dry_run=payload.dry_run,
                everything=payload.everything,
            ),
        )

    @app.get("/api/fs/dirs")
    def fs_dirs(path: str = "", files: bool = False, hidden: bool = False) -> JSONResponse:
        """Subfolders (and files, with `files`) to select a path in the Settings."""
        status, body = settings_api.list_dirs(path, files=files, hidden=hidden)
        return JSONResponse(body, status_code=status)

    @app.post("/api/fs/mkdir")
    def fs_mkdir(payload: MakeDirRequest) -> JSONResponse:
        """Make a new folder in the selector (only make)."""
        status, body = settings_api.make_dir(payload.parent, payload.name)
        return JSONResponse(body, status_code=status)

    @app.get("/api/fs/shortcuts")
    def fs_shortcuts() -> dict[str, Any]:
        """The home and the mounted disks or cards."""
        return {"shortcuts": settings_api.shortcuts()}

    def _apply_new_config() -> str:
        """New config for the next runs. "now" or "next_run" (one is in progress)."""
        from emupipeline.core.config import reset_config

        # Under start_lock: a task that starts between the check and the reset_loggers() would have
        # its log handlers closed in the middle.
        with start_lock:
            if jobs.running:
                reset_config()  # the current run continues with its own config (RunContext)
                return "next_run"
            reset_config()
            cfg, _error = _load_cfg()
            if cfg is not None:
                from emupipeline.core.logger import reset_loggers

                reset_loggers()  # the log now goes to the folder of the new config
            return "now"

    @app.get("/api/steps")
    def steps() -> dict[str, Any]:
        """All the registered steps, with group, sequence, and risk warnings."""
        from emupipeline.core.registry import autodiscover, steps_by_group
        from emupipeline.tools.locate import all_status

        autodiscover()
        cfg, _ = _load_cfg()
        found = {st.tool.id: st.found for st in all_status(with_version=False)}
        items = []
        for cls in chain.from_iterable(steps_by_group().values()):
            meta = cls.meta
            items.append(
                {
                    "id": meta.id,
                    "label": meta.label,
                    "group": meta.group,
                    "description": meta.description,
                    "requires_dat": meta.requires_dat,
                    "pipeline_order": meta.pipeline_order,
                    "in_pipeline": meta.pipeline_order < 999,
                    "place": meta.place,
                    "after": [{"step": a.step, "why": a.why} for a in meta.after],
                    "warnings": _step_warnings(meta.id, cfg),
                    "missing_tools": _missing_tools(meta.id, cfg, found),
                    "missing_paths": _missing_paths(meta.needs, cfg),
                }
            )
        return {"steps": items}

    @app.get("/api/env")
    def env() -> JSONResponse:
        """Checks the external tools (ffmpeg, igir, upscalers…)."""
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": error}, status_code=500)
        from emupipeline.core.env_checker import EnvironmentChecker

        checker = EnvironmentChecker(cfg.schema)
        results = checker.check_all()
        return JSONResponse(
            {
                "critical": checker.has_critical_failures(),
                "tools": [
                    {
                        "name": r.name,
                        "required": r.required,
                        "needed_for": r.needed_for,
                        "found": r.found,
                        "version": r.version,
                        "min_version": r.min_version,
                        "version_ok": r.version_ok,
                        "hint": r.hint,
                    }
                    for r in results
                ],
            }
        )

    # ── run ───────────────────────────────────────────────────────────────

    @app.post("/api/run")
    def run(payload: RunRequest) -> JSONResponse:
        """Start a run. Answers 409 if one is in progress already."""
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse(
                {"detail": f"The configuration is not loaded: {error}"}, status_code=400
            )
        try:
            with start_lock:
                if (busy := _busy()) is not None:
                    return busy
                job = jobs.start(
                    payload.steps,
                    payload.mode,
                    stop_on_error=payload.stop_on_error,
                    threads=payload.threads,
                    reverify=payload.reverify,
                    keep_order=payload.keep_order,
                )
        except JobBusyError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=409)
        except JobRequestError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        return JSONResponse({"started": True, "job": job.to_dict()}, status_code=202)

    # ── favorites ─────────────────────────────────────────────────────────

    def _favorites(action: Callable[[], dict[str, Any]], *, refused: int = 400) -> JSONResponse:
        """Run `action`; a refusal becomes 409 (repeated name) or `refused`, with the reason."""
        try:
            return JSONResponse(action())
        except favorites.FavoriteExists as exc:
            return JSONResponse({"detail": str(exc)}, status_code=409)
        except favorites.FavoriteError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=refused)
        except (SettingsError, sqlite3.Error) as exc:
            return JSONResponse({"detail": str(exc)}, status_code=500)

    @app.get("/api/favorites")
    def favorites_list() -> JSONResponse:
        """The favorites, by name."""
        return _favorites(lambda: {"favorites": [f.to_dict() for f in favorites.all_favorites()]})

    @app.post("/api/favorites")
    def favorites_save(payload: FavoriteRequest) -> JSONResponse:
        """Save a favorite. 409: the name exists and there is no `replace`."""
        fav = favorites.Favorite(
            payload.name,
            tuple(payload.steps),
            payload.mode,
            payload.threads,
            payload.stop_on_error,
            payload.reverify,
        )
        return _favorites(
            lambda: {"favorite": favorites.save(fav, replace=payload.replace).to_dict()}
        )

    @app.post("/api/favorites/delete")
    def favorites_delete(payload: FavoriteName) -> JSONResponse:
        """Delete a favorite."""

        def drop() -> dict[str, Any]:
            favorites.delete(payload.name)
            return {"deleted": True}

        return _favorites(drop, refused=404)

    # ── tools ────────────────────────────────────────────────────────

    @app.get("/api/tools")
    def tools() -> dict[str, Any]:
        """Status of each tool, possible destinations, and if the password can be requested."""
        from emupipeline.tools.cli import status_dict
        from emupipeline.tools.locate import all_status
        from emupipeline.tools.prefix import default_kind, os_info, privilege_helper, resolve_prefix

        info = os_info()
        return {
            "tools": [status_dict(st) for st in all_status()],
            "os": {"name": info.name, "id": info.id, "family": info.family, "atomic": info.atomic},
            "prefix": {
                "default": default_kind(info),
                "options": {k: resolve_prefix(k, info).to_dict() for k in ("user", "system")},
                "pkexec": privilege_helper() is not None,
                "is_root": os.geteuid() == 0,
            },
            "running": tool_jobs.running,
            "last_job": tool_jobs.last,
        }

    @app.post("/api/tools/plan")
    def tools_plan(payload: ToolsRequest) -> JSONResponse:
        """Version, URL, size, and destination of each requested tool, without a download."""
        from emupipeline.tools.installer import Installer
        from emupipeline.tools.manifest import get_tool
        from emupipeline.tools.prefix import resolve_prefix
        from emupipeline.tools.sources import SourceError

        prefix = resolve_prefix(payload.prefix)
        installer = Installer(prefix, latest=payload.latest)
        plans, errors = [], []
        for tool_id in payload.tools:
            try:
                if not get_tool(tool_id).installable:
                    raise SourceError("no automatic download; install it with the system.")
                plans.append(installer.plan(tool_id).to_dict())
            except (KeyError, SourceError) as exc:
                errors.append({"tool": tool_id, "msg": str(exc.args[0] if exc.args else exc)})
        return JSONResponse({"prefix": prefix.to_dict(), "plans": plans, "errors": errors})

    @app.post("/api/tools/run")
    def tools_run(payload: ToolsRequest) -> JSONResponse:
        """Install, update, or remove tools (in the background)."""
        try:
            with start_lock:
                if (busy := _busy()) is not None:
                    return busy
                job = tool_jobs.start(
                    payload.action, payload.tools, payload.prefix, payload.force, payload.latest
                )
        except ToolJobError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        except RuntimeError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=409)
        return JSONResponse({"started": True, "job": job}, status_code=202)

    @app.get("/api/tools/doctor")
    def tools_doctor() -> dict[str, Any]:
        """FUSE, Vulkan, PATH, permissions, and free space."""
        from emupipeline.tools.cli import doctor_report

        return {"items": [{"item": i, "state": s, "detail": d} for i, s, d in doctor_report()]}

    @app.post("/api/cancel")
    def cancel() -> dict[str, Any]:
        """Cancel what is in progress: steps, installation, or command."""
        stopped = jobs.cancel()
        stopped = tool_jobs.cancel() or stopped
        stopped = command_jobs.cancel() or stopped
        return {"cancelled": stopped}

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        """Status of the current run or of the last one."""
        return jobs.snapshot()

    @app.get("/api/events")
    async def events(
        request: Request, since: int = 0, follow: bool = True, instance: str = ""
    ) -> StreamingResponse:
        """
        Server-Sent Events with the log and the progress.

        `since` (or the header Last-Event-ID) prevents events that the client already has. The first
        event (`hello`) has the `instance` of the server: if it changed, the server started again
        and the client must load the state again. `follow=false` returns the current events and
        closes (for tests).
        """
        log = jobs.events
        start = log.resume_point(request.headers.get("last-event-id"), since, instance or None)

        async def _stream() -> AsyncIterator[str]:
            cursor = start
            last_beat = time.monotonic()
            hello = {"instance": log.instance, "last_seq": log.last_seq, "from": start}
            yield f"retry: 2000\nevent: hello\ndata: {json.dumps(hello)}\n\n"
            while True:
                batch = log.since(cursor)
                for event in batch:
                    cursor = event["seq"]
                    yield (
                        f"id: {log.instance}:{cursor}\nevent: {event['type']}\n"
                        f"data: {json.dumps(event)}\n\n"
                    )
                if not follow or stopping.is_set():
                    return
                if await request.is_disconnected():
                    return
                if time.monotonic() - last_beat > 15:
                    last_beat = time.monotonic()
                    yield ": keep-alive\n\n"
                await asyncio.sleep(0.25)

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ── reports and folders ───────────────────────────────────────────────

    def _reports_dir() -> Path | None:
        cfg, _ = _load_cfg()
        raw = cfg.get("paths", "output_reports") if cfg is not None else None
        return Path(str(raw)).expanduser() if raw else None

    @app.get("/api/reports")
    def reports() -> dict[str, Any]:
        """Files in the folder of reports, from the newest to the oldest."""
        folder = _reports_dir()
        if folder is None or not folder.is_dir():
            return {"folder": str(folder) if folder else None, "files": []}
        files = [
            p
            for p in folder.iterdir()
            if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in REPORT_TYPES
        ]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return {
            "folder": str(folder),
            "files": [
                {"name": p.name, "size": p.stat().st_size, "mtime": p.stat().st_mtime}
                for p in files
            ],
        }

    @app.get("/api/reports/{name}", response_model=None)
    def report_file(name: str) -> FileResponse | JSONResponse:
        """Give a file of the folder of reports. Only the name is accepted, without a path."""
        folder = _reports_dir()
        safe = Path(name).name
        if folder is None or safe != name or safe.startswith("."):
            return JSONResponse({"detail": "The file is not valid."}, status_code=404)
        media = REPORT_TYPES.get(Path(safe).suffix.lower())
        if media is None:  # a .js or .svg next to it does not become a resource of the panel
            return JSONResponse({"detail": "This type of file is not available."}, status_code=404)
        target = folder / safe
        if not target.is_file():
            return JSONResponse({"detail": "Cannot find the file."}, status_code=404)
        return FileResponse(target, media_type=media)

    @app.get("/api/imaging/presets")
    def imaging_presets() -> dict[str, Any]:
        """Available presets (of the program and of the config)."""
        cfg, error = _load_cfg()
        user = cfg.schema.imaging.presets if cfg is not None else {}
        return {"presets": sorted({*preset_mod.BUILTIN, *user}), "error": error}

    @app.get("/api/imaging/images", response_model=None)
    def imaging_images(folder: str, q: str = "") -> dict[str, Any] | JSONResponse:
        """Pictures of a known folder of the config (relative paths)."""
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": error}, status_code=400)
        try:
            images, total = preview.list_images(cfg, folder, q)
            return {"folder": folder, "images": images, "total": total}
        except preview.PreviewError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.post("/api/imaging/preview", response_model=None)
    def imaging_preview(payload: PreviewRequest) -> dict[str, str] | JSONResponse:
        """Make before/after of a preset on a picture; the files stay only in the cache."""
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": error}, status_code=400)
        try:
            return preview.make_preview(cfg, payload.folder, payload.image, payload.preset)
        except preview.PreviewError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.get("/api/triage", response_model=None)
    def triage() -> dict[str, Any] | JSONResponse:
        """The newest triage report (classes, duplicates) for the screen."""
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": error}, status_code=500)
        return triage_view.summary(cfg)

    @app.get("/api/triage/thumb", response_model=None)
    def triage_thumb(path: str = "") -> FileResponse | JSONResponse:
        """Thumbnail of a picture of paths.images (made by ImageMagick, in a cache)."""
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": error}, status_code=500)
        try:
            return FileResponse(triage_view.thumbnail(cfg, path))
        except preview.PreviewError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.get("/api/imaging/preview/{name}", response_model=None)
    def imaging_preview_file(name: str) -> FileResponse | JSONResponse:
        """Give a file of the cache of previews, only by the generated name."""
        cfg, _ = _load_cfg()
        path = preview.cached_file(cfg, name) if cfg is not None else None
        if path is None:
            return JSONResponse({"detail": "Cannot find the preview."}, status_code=404)
        return FileResponse(path)

    @app.post("/api/open-folder")
    def open_folder(payload: OpenFolderRequest) -> JSONResponse:
        """Open a known folder of the config in the file manager (not any path)."""
        known = {key for key, _, _ in PATH_FIELDS}
        if payload.key not in known:
            return JSONResponse({"opened": False, "detail": "Unknown folder."}, status_code=400)
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"opened": False, "detail": error}, status_code=400)
        raw = cfg.get("paths", payload.key)
        target = Path(str(raw)).expanduser() if raw else None
        if target is not None and not target.is_dir():
            target = target.parent
        if target is None or not target.is_dir():
            return JSONResponse({"opened": False, "detail": "The folder does not exist."})
        try:
            # Linux only (scope of the project): xdg-open, without an alternative (D13).
            spawn([binary_or_name("xdg-open"), str(target)])
        except FileNotFoundError:
            return JSONResponse({"opened": False, "detail": _NO_XDG_OPEN.format(path=target)})
        except OSError as exc:
            detail = f"Cannot open the folder {target}: {exc.strerror or exc}"
            return JSONResponse({"opened": False, "detail": detail})
        return JSONResponse({"opened": True, "path": str(target)})

    # Interface: mounted last, thus the routes /api/* come first.
    if UI_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(UI_DIR), html=True), name="ui")

    return app


def _primary_address() -> str | None:
    """The output IPv4 of this computer (UDP that sends nothing), or None without a network."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # TEST-NET: connect() in UDP sends no packet
            return str(probe.getsockname()[0])
    except OSError:
        return None


SIOCGIFADDR = 0x8915  # ioctl of Linux: IPv4 address of an interface
IF_INET6 = Path("/proc/net/if_inet6")  # Linux: one IPv6 in each line, of all the interfaces


def _interface_addresses() -> list[str]:
    """
    The addresses of all the interfaces (cable, Wi-Fi, VPN…), not only the one of the default route.

    IPv4 from the ioctl SIOCGIFADDR of each name of `socket.if_nameindex()`; IPv6 from
    /proc/net/if_inet6, in brackets as in the Host header. Only the standard library.
    """
    found: list[str] = []
    try:
        names = [name for _index, name in socket.if_nameindex()]
    except OSError:
        names = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        for name in names:
            request = struct.pack("256s", name.encode()[:15])
            try:
                answer = fcntl.ioctl(probe.fileno(), SIOCGIFADDR, request)
            except OSError:
                continue  # interface without an IPv4
            found.append(socket.inet_ntoa(answer[20:24]))
    try:
        table = IF_INET6.read_text(encoding="ascii")
    except OSError:
        table = ""
    for line in table.splitlines():
        found.append(f"[{ipaddress.IPv6Address(int(line.split()[0], 16))}]")
    return found


def machine_addresses() -> list[str]:
    """The addresses of this computer (as they are in the Host header; IPv6 in brackets)."""
    found: list[str] = []
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None)
    except OSError:
        infos = []
    for family, *_rest, sockaddr in infos:
        addr = str(sockaddr[0]).split("%")[0]  # without the zone (fe80::1%eth0)
        found.append(f"[{addr}]" if family == socket.AF_INET6 else addr)
    found += _interface_addresses()
    primary = _primary_address()
    if primary is not None:
        found.append(primary)
    return list(dict.fromkeys(found))


def network_hosts(bind: str) -> list[str]:
    """
    Accepted hosts when the panel listens on the network: loopback, the given address, this
    computer.

    All in lowercase (the browser sends the Host in this way, and Starlette compares the exact
    text), with the name of the computer also as `<name>.local` (mDNS). Never "*": a site that
    points its own name to this computer (DNS rebinding) sends its name in the Host and is refused.
    """
    name = socket.gethostname().lower()
    names = [name] if name.endswith(".local") else [name, f"{name}.local"]
    hosts = ["127.0.0.1", "localhost", "[::1]", *names, *machine_addresses()]
    if bind not in ("0.0.0.0", "::"):  # noqa: S104 — it only compares the text of the host; it opens no socket
        hosts.append(f"[{bind}]" if ":" in bind else bind)
    return list(dict.fromkeys(h.lower() for h in hosts))


def _bind(host: str, port: int) -> socket.socket:
    """
    Open the port of the panel (as uvicorn would), before the address is shown.

    The socket goes ready to uvicorn: between the check and the listen no other program can take the
    port.
    """
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        # Listen now: with SO_REUSEADDR, two binds without a listen pass (two panels together). A
        # second listen by uvicorn has no effect.
        sock.listen(socket.SOMAXCONN)
    except OSError:
        sock.close()
        raise
    sock.set_inheritable(True)
    return sock


def _bind_or_exit(host: str, port: int, announce: Callable[[str], object] | None) -> socket.socket:
    """`_bind`, or end with 2 and a sentence (no address, no token, and the browser does not open)."""
    try:
        return _bind(host, port)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            message = f"the port {port} is in use; use --port {port + 1} (or a different free port)"
        else:
            message = f"cannot open the port {port} on {host}: {exc.strerror or exc}"
        if announce is not None:
            announce(f"❌  {message}")
        raise SystemExit(2) from None


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    announce: Callable[[str], object] | None = None,
) -> None:
    """Start the server (blocks until Ctrl+C). `announce` shows the address (the cli gives print)."""
    import uvicorn

    sock = _bind_or_exit(host, port, announce)
    port = sock.getsockname()[1]  # the real port (0 = the system selects)
    wildcard = host in ("0.0.0.0", "::")  # noqa: S104 — it only compares the text of the host; it opens no socket
    shown = "127.0.0.1" if wildcard else host
    url = f"http://{shown}:{port}/"
    if host in LOOPBACK_HOSTS:
        app = create_app(allowed_hosts=["127.0.0.1", "localhost", "[::1]"], token=None)
        urls = [url]
    else:
        # On the network: Host only of this computer, and a new token for each run (WO-001 T15).
        token = secrets.token_urlsafe(32)
        app = create_app(allowed_hosts=network_hosts(host), token=token)
        lan = [a for a in machine_addresses() if not a.startswith(("127.", "["))] if wildcard else []  # fmt: skip
        url = f"{url}?token={token}"
        urls = [url] + [f"http://{a}:{port}/?token={token}" for a in lan]
    if announce is not None:
        announce(f"\n  EmuPipeline Control Center: {urls[0]}")
        for other in urls[1:]:
            announce(f"                    on the network: {other}")
        announce("  Press Ctrl+C to stop.\n")
        if host not in LOOPBACK_HOSTS:
            announce(
                "  CAUTION: a person who has the address with the token can use the panel "
                "(there is no other password). Do not share it; the token changes in each "
                "run.\n"
            )
    if open_browser:
        import threading

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    config = uvicorn.Config(
        app, host=host, port=port, log_level="warning", timeout_graceful_shutdown=3
    )
    _make_server(config, app.state.stopping).run(sockets=[sock])


def _make_server(config: Any, stopping: threading.Event) -> Any:
    """uvicorn.Server that tells the SSE streams when it gets Ctrl+C or SIGTERM."""
    import uvicorn

    class _Server(uvicorn.Server):
        def handle_exit(self, sig: int, frame: Any) -> None:
            stopping.set()
            super().handle_exit(sig, frame)

    return _Server(config)
