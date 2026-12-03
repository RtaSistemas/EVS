"""
Painel web do EmuPipeline (Control Center).

Servidor FastAPI local que substitui a antiga TUI. Ele não tem lógica de
pipeline: lê a configuração, lista os steps e entrega a execução ao
`JobManager` (web/runner.py). O andamento chega ao navegador por
Server-Sent Events em /api/events.

Instale os extras e rode::

    pip install "emupipeline[web]"
    emupipeline --web

Segurança: o servidor é feito para uso local. Por padrão escuta só em
127.0.0.1 e recusa pedidos com cabeçalho Host diferente de localhost
(proteção contra DNS rebinding). Não existe login.
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import subprocess
import time
import webbrowser
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from emupipeline.web.runner import (
    DELETE_CONFIRMATION,
    JobBusyError,
    JobManager,
    JobRequestError,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

UI_DIR = Path(__file__).resolve().parent / "ui"

# Pastas do config mostradas no painel. (chave, rótulo, tipo)
PATH_FIELDS: list[tuple[str, str, str]] = [
    ("dat_file", "DAT mestre", "file"),
    ("catver_ini", "catver.ini", "file"),
    ("input_roms", "ROMs (entrada)", "dir"),
    ("input_imgs", "Imagens (entrada)", "dir"),
    ("videos_dir", "Vídeos", "dir"),
    ("output_roms", "ROMs (saída)", "dir"),
    ("output_imgs", "Imagens (saída)", "dir"),
    ("output_dats", "DATs gerados", "dir"),
    ("output_xml", "gamelist.xml", "file"),
    ("output_reports", "Relatórios", "dir"),
    ("output_logs", "Logs", "dir"),
]

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _app_version() -> str:
    try:
        return _pkg_version("emupipeline")
    except PackageNotFoundError:
        return "dev"


def _load_cfg() -> tuple[Any, str | None]:
    """Devolve (cfg, erro). Nunca levanta: o painel precisa abrir mesmo sem config."""
    try:
        from emupipeline.core.config import cfg

        return cfg, None
    except (FileNotFoundError, SystemExit, OSError, ValueError) as exc:
        return None, str(exc).strip()


def _step_warnings(step_id: str, cfg: Any) -> list[str]:
    """Avisos de risco de um step, de acordo com a configuração atual."""
    warnings: list[str] = []
    if step_id == "clean_originals":
        warnings.append("Apaga PNG/JPG que já têm WebP. Irreversível.")
    if cfg is None:
        return warnings
    if step_id == "optimize_videos" and cfg.get("videos", "delete_original", False):
        warnings.append("videos.delete_original = true: apaga o vídeo original.")
    if step_id == "compress_roms" and cfg.get("compress", "delete_original", False):
        warnings.append("compress.delete_original = true: apaga a imagem de disco original.")
    if step_id == "compare_folders" and cfg.get("compare", "copy_common", False):
        warnings.append("Apaga e recria compare.output_dir a cada execução.")
    return warnings


# ---------------------------------------------------------------------------
# Modelos dos pedidos
# ---------------------------------------------------------------------------


class RunRequest(BaseModel):
    """Pedido de execução vindo do painel."""

    steps: list[str] = Field(..., min_length=1, description="IDs dos steps")
    mode: Literal["normal", "dry-run", "audit"] = "dry-run"
    stop_on_error: bool = True
    threads: int | None = Field(None, ge=1, le=64)
    confirm: str = Field("", max_length=32, description=f"'{DELETE_CONFIRMATION}' para limpar")


class OpenFolderRequest(BaseModel):
    """Pedido para abrir uma pasta conhecida do config no gerenciador de arquivos."""

    key: str = Field(..., description="Chave em paths (ex.: output_reports)")


# ---------------------------------------------------------------------------
# Fábrica da aplicação
# ---------------------------------------------------------------------------


def create_app(
    manager: JobManager | None = None, allowed_hosts: list[str] | None = None
) -> FastAPI:
    """
    Cria a aplicação FastAPI.

    Args:
        manager: JobManager a usar (injetável em testes).
        allowed_hosts: valores aceitos no cabeçalho Host. Padrão: só loopback.
    """
    app = FastAPI(
        title="EmuPipeline Control Center",
        version=_app_version(),
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=allowed_hosts or ["127.0.0.1", "localhost", "[::1]", "testserver"],
    )
    jobs = manager or JobManager()
    app.state.jobs = jobs

    # ── informação ─────────────────────────────────────────────────────────

    @app.get("/api/info")
    def info() -> dict[str, Any]:
        """Versão, arquivo de config e situação de cada pasta configurada."""
        cfg, error = _load_cfg()
        data: dict[str, Any] = {
            "version": _app_version(),
            "config_error": error,
            "config_path": None,
            "base_dir": None,
            "paths": [],
            "threads": None,
        }
        if cfg is None:
            return data
        data["config_path"] = str(cfg.path)
        data["base_dir"] = str(cfg.base_dir)
        data["threads"] = cfg.get("global", "threads")
        for key, label, kind in PATH_FIELDS:
            raw = cfg.get("paths", key)
            path = Path(str(raw)).expanduser() if raw else None
            if path is None:
                status = "unset"
            elif kind == "dir":
                status = "ok" if path.is_dir() else "missing"
            else:
                status = (
                    "ok"
                    if path.is_file()
                    else ("pending" if key == "output_xml" and path.parent.is_dir() else "missing")
                )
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
        """Relê o config.yaml do disco."""
        if jobs.running:
            return JSONResponse({"detail": "Espere a execução terminar."}, status_code=409)
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": error}, status_code=500)
        try:
            cfg.reload()
        except (FileNotFoundError, SystemExit, OSError, ValueError) as exc:
            return JSONResponse({"detail": str(exc).strip()}, status_code=500)
        return JSONResponse({"reloaded": True, "config_path": str(cfg.path)})

    @app.get("/api/steps")
    def steps() -> dict[str, Any]:
        """Todos os steps registrados, com grupo, ordem e avisos de risco."""
        from emupipeline.core.registry import autodiscover, get_all_steps

        autodiscover()
        cfg, _ = _load_cfg()
        items = []
        for cls in sorted(get_all_steps().values(), key=lambda c: c.meta.menu_number):
            meta = cls.meta
            items.append(
                {
                    "id": meta.id,
                    "menu_number": meta.menu_number,
                    "label": meta.label,
                    "group": meta.group,
                    "description": meta.description,
                    "requires_dat": meta.requires_dat,
                    "pipeline_order": meta.pipeline_order,
                    "in_pipeline": meta.pipeline_order < 999,
                    "warnings": _step_warnings(meta.id, cfg),
                }
            )
        return {"steps": items, "delete_confirmation": DELETE_CONFIRMATION}

    @app.get("/api/env")
    def env() -> JSONResponse:
        """Verifica as ferramentas externas (ffmpeg, igir, upscalers…)."""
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

    # ── execução ───────────────────────────────────────────────────────────

    @app.post("/api/run")
    def run(payload: RunRequest) -> JSONResponse:
        """Inicia uma execução. Responde 409 se já existe uma em andamento."""
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": f"Config não carregado: {error}"}, status_code=400)
        try:
            job = jobs.start(
                payload.steps,
                payload.mode,
                stop_on_error=payload.stop_on_error,
                threads=payload.threads,
                confirm=payload.confirm,
            )
        except JobBusyError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=409)
        except JobRequestError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        return JSONResponse({"started": True, "job": job.to_dict()}, status_code=202)

    @app.post("/api/cancel")
    def cancel() -> dict[str, Any]:
        """Pede o cancelamento da execução atual."""
        return {"cancelled": jobs.cancel()}

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        """Estado da execução atual ou da última."""
        return jobs.snapshot()

    @app.get("/api/events")
    async def events(request: Request, since: int = 0, follow: bool = True) -> StreamingResponse:
        """
        Server-Sent Events com log e andamento.

        `since` (ou o cabeçalho Last-Event-ID) evita repetir eventos já recebidos.
        `follow=false` devolve os eventos atuais e fecha (útil em testes).
        """
        last_id = request.headers.get("last-event-id")
        start = int(last_id) if last_id and last_id.isdigit() else since

        async def _stream() -> AsyncIterator[str]:
            cursor = start
            last_beat = time.monotonic()
            yield "retry: 2000\n\n"
            while True:
                batch = jobs.events.since(cursor)
                for event in batch:
                    cursor = event["seq"]
                    yield f"id: {cursor}\nevent: {event['type']}\ndata: {json.dumps(event)}\n\n"
                if not follow:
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

    # ── relatórios e pastas ────────────────────────────────────────────────

    def _reports_dir() -> Path | None:
        cfg, _ = _load_cfg()
        raw = cfg.get("paths", "output_reports") if cfg is not None else None
        return Path(str(raw)).expanduser() if raw else None

    @app.get("/api/reports")
    def reports() -> dict[str, Any]:
        """Arquivos na pasta de relatórios, do mais novo para o mais velho."""
        folder = _reports_dir()
        if folder is None or not folder.is_dir():
            return {"folder": str(folder) if folder else None, "files": []}
        files = [p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")]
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
        """Entrega um arquivo da pasta de relatórios. Só aceita o nome, sem caminho."""
        folder = _reports_dir()
        safe = Path(name).name
        if folder is None or safe != name or safe.startswith("."):
            return JSONResponse({"detail": "Arquivo inválido."}, status_code=404)
        target = folder / safe
        if not target.is_file():
            return JSONResponse({"detail": "Arquivo não encontrado."}, status_code=404)
        return FileResponse(target)

    @app.post("/api/open-folder")
    def open_folder(payload: OpenFolderRequest) -> JSONResponse:
        """Abre no gerenciador de arquivos uma pasta conhecida do config (não um caminho livre)."""
        known = {key for key, _, _ in PATH_FIELDS}
        if payload.key not in known:
            return JSONResponse({"opened": False, "detail": "Pasta desconhecida."}, status_code=400)
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"opened": False, "detail": error}, status_code=400)
        raw = cfg.get("paths", payload.key)
        target = Path(str(raw)).expanduser() if raw else None
        if target is not None and not target.is_dir():
            target = target.parent
        if target is None or not target.is_dir():
            return JSONResponse({"opened": False, "detail": "A pasta não existe."})
        try:
            if platform.system() == "Windows":
                os.startfile(str(target))  # type: ignore[attr-defined]  # noqa: S606
            elif platform.system() == "Darwin":
                subprocess.Popen(["open", str(target)])  # noqa: S603, S607
            else:
                subprocess.Popen(["xdg-open", str(target)])  # noqa: S603, S607
        except OSError as exc:
            return JSONResponse({"opened": False, "detail": str(exc)})
        return JSONResponse({"opened": True, "path": str(target)})

    # Interface: montada por último para as rotas /api/* terem prioridade.
    if UI_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(UI_DIR), html=True), name="ui")

    return app


def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    """Inicia o servidor (bloqueia até Ctrl+C)."""
    import uvicorn

    allowed = ["127.0.0.1", "localhost", "[::1]"]
    if host not in LOOPBACK_HOSTS:
        # Escutar na rede local é escolha explícita do usuário: aceita qualquer Host.
        allowed = ["*"]
    app = create_app(allowed_hosts=allowed)
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{shown}:{port}/"
    print(f"\n  EmuPipeline Control Center: {url}")
    print("  Pare com Ctrl+C.\n")
    if host not in LOOPBACK_HOSTS:
        print("  ATENÇÃO: o painel não tem login. Qualquer pessoa na rede pode usá-lo.\n")
    if open_browser:
        import threading

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
