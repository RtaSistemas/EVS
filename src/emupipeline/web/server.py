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

# Pastas do config mostradas no painel. (chave, rótulo, tipo)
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

# Tipos que a pasta de relatórios serve (o resto dá 404): extensão → Content-Type.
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
    """Devolve (cfg, erro). Nunca levanta: o painel precisa abrir mesmo sem config."""
    from emupipeline.core.settings import SettingsError

    try:
        from emupipeline.core.config import get_config

        cfg = get_config()

        return cfg, None
    except (FileNotFoundError, SystemExit, OSError, ValueError, SettingsError) as exc:
        return None, str(exc).strip()


def _missing_tools(step_id: str, cfg: Any, found: dict[str, bool]) -> list[dict[str, str]]:
    """Ferramentas sem as quais o step não funciona e que não foram achadas."""
    from emupipeline.tools.manifest import TOOLS

    needed = [t for t in TOOLS if step_id in t.needed_by]
    if step_id == "rom_manager" and cfg is not None and not cfg.get("roms", "enable_igir", True):
        needed = [t for t in needed if t.id != "igir"]
    return [{"id": t.id, "label": t.label} for t in needed if not found.get(t.id, False)]


def _missing_paths(needs: tuple[str, ...], cfg: Any) -> list[dict[str, str]]:
    """Entradas do step que não existem (core.needs), para a etiqueta "falta: …"."""
    if cfg is None:
        return []
    return [{"key": m.key, "label": m.label} for m in missing_inputs(needs, cfg)]


# /api/open-folder sem o xdg-open: o que instalar, e a pasta para abrir à mão.
_NO_XDG_OPEN = (
    "Cannot find xdg-open, which opens the folder in the file manager. It is in the package "
    "xdg-utils: sudo dnf install xdg-utils (Fedora), sudo apt install xdg-utils "
    "(Debian/Ubuntu), or sudo pacman -S xdg-utils (Arch). The folder is: {path}"
)


# Steps que trabalham no lugar (EVS-WO-005): o anterior vai para a pasta de originais.
IN_PLACE_STEPS = {
    "convert_webp", "upscale_images", "image_presets", "image_normalize", "optimize_videos",
}  # fmt: skip


def _step_warnings(step_id: str, cfg: Any) -> list[str]:
    """Avisos de risco de um step, de acordo com a configuração atual."""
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
# Modelos dos pedidos
# ---------------------------------------------------------------------------


class RunRequest(BaseModel):
    """Pedido de execução vindo do painel."""

    steps: list[str] = Field(..., min_length=1, description="IDs of the steps")
    mode: Literal["normal", "dry-run", "audit"] = "dry-run"
    stop_on_error: bool = True
    threads: int | None = Field(None, ge=1, le=64)
    reverify: bool = False  # confere o que já existe e refaz o que falhar (--reverify)
    keep_order: bool = False  # na ordem de `steps`, e não na recomendada


class FavoriteRequest(BaseModel):
    """Favorito a gravar; core.favorites confere e diz o que recusou."""

    name: str = Field(max_length=200)
    steps: list[str] = Field(max_length=100)
    mode: str = Field("dry-run", max_length=20)
    threads: int | None = None
    stop_on_error: bool = True
    reverify: bool = False
    replace: bool = False  # troca o que já tem este nome


class FavoriteName(BaseModel):
    """Favorito a apagar."""

    name: str = Field(max_length=200)


class ToolsRequest(BaseModel):
    """Pedido de plano ou de instalação de ferramentas."""

    action: Literal["install", "update", "remove"] = "install"
    tools: list[str] = Field(default_factory=list, max_length=20)
    prefix: Literal["auto", "user", "system"] = "auto"
    force: bool = False
    latest: bool = False  # versão mais nova, não testada (o padrão é a testada)


class PreviewRequest(BaseModel):
    """Prévia de preset: pasta conhecida, imagem relativa a ela, nome do preset."""

    folder: str = Field(max_length=40)
    image: str = Field(max_length=1000)
    preset: str = Field(max_length=80)


class SettingsRequest(BaseModel):
    """Gravar a configuração: os valores e a versão que o painel leu (0 = nenhuma)."""

    values: dict[str, Any]
    expected: int | None = None


class RestoreRequest(BaseModel):
    """Voltar a uma versão antiga da configuração."""

    revision: int


class RestoreOriginalsRequest(BaseModel):
    """Restaurar os originais de uma execução."""

    run_id: str = Field(max_length=80)
    dry_run: bool = False
    replace_existing: bool = False


class PurgeOriginalsRequest(BaseModel):
    """Apagar de vez as execuções mais velhas que N dias (0 = tudo, com `everything`)."""

    older_than_days: float = Field(ge=0, le=36500)
    dry_run: bool = False
    everything: bool = False


class BenchRequest(BaseModel):
    """Benchmark de upscale (as mesmas opções de `emupipeline upscale-bench`)."""

    models: list[str] = Field(default_factory=list, max_length=20)
    tiles: list[int] = Field(default_factory=list, max_length=10)
    images: int | None = None
    scale: int | None = None


class CatalogScanRequest(BaseModel):
    """Varredura do catálogo (as mesmas opções de `emupipeline catalog scan`)."""

    path: str = Field(max_length=1000)
    device: str = Field(max_length=40)
    system: str | None = Field(None, max_length=40)
    full: bool = False
    rescan: bool = False
    threads: int | None = None
    dry_run: bool = False


class CatalogImportRequest(BaseModel):
    """Importar DATs no catálogo."""

    files: list[str] = Field(max_length=10)


class DatsFetchRequest(BaseModel):
    """Baixar DATs (as mesmas opções de `emupipeline dats fetch`)."""

    source: str = Field(max_length=40)
    names: list[str] = Field(default_factory=list, max_length=10)
    match: str | None = Field(None, max_length=100)


class ArchivePackRequest(BaseModel):
    """Empacotar o que foi baixado (`emupipeline archive pack`); nada é enviado."""

    dry_run: bool = False


class MakeDirRequest(BaseModel):
    """Criar uma pasta nova dentro de outra, no seletor de pasta."""

    parent: str = Field(max_length=1000)
    name: str = Field(max_length=300)


class OpenFolderRequest(BaseModel):
    """Pedido para abrir uma pasta conhecida do config no gerenciador de arquivos."""

    key: str = Field(..., description="Key in paths (example: output_reports)")


# ---------------------------------------------------------------------------
# Fábrica da aplicação
# ---------------------------------------------------------------------------


class JSONResponse(_JSONResponse):
    """JSON em ASCII: um nome de arquivo que não é UTF-8 vira escape (a padrão levantava)."""

    def render(self, content: Any) -> bytes:
        """O corpo da resposta."""
        return json.dumps(content, ensure_ascii=True, allow_nan=False).encode("ascii")


def create_app(  # noqa: C901, PLR0915 — função longa já existente; dividir pede testes por ramo (pendente)
    manager: JobManager | None = None,
    allowed_hosts: list[str] | None = None,
    token: str | None = None,
) -> FastAPI:
    """
    Cria a aplicação FastAPI.

    Args:
        manager: JobManager a usar (injetável em testes).
        allowed_hosts: valores aceitos no cabeçalho Host. Padrão: só loopback.
        token: segredo desta execução, exigido em /api (só na rede; None = loopback).
    """
    app = FastAPI(
        default_response_class=JSONResponse,
        title="EmuPipeline Control Center",
        version=_app_version(),
        # Sem Swagger UI: ele carrega scripts de uma CDN, o que a CSP proíbe (T15).
        docs_url=None,
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        """422 como o do FastAPI; um texto que não é UTF-8 ganha uma frase que se entende."""
        errors = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
        if any(e["type"] == "string_unicode" for e in errors):
            told = "The name of the file is not UTF-8 (it is from an old disk). Change its name."
            return JSONResponse({"detail": told}, status_code=422)
        return JSONResponse({"detail": errors}, status_code=422)

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=allowed_hosts or ["127.0.0.1", "localhost", "[::1]", "testserver"],
    )
    # Por fora de tudo: Origin (CSRF) e CSP/nosniff em toda resposta (WO-001 T15).
    app.add_middleware(SecurityMiddleware, token=token)
    jobs = manager or JobManager()
    app.state.jobs = jobs
    # Ligado quando o servidor vai parar: fecha os fluxos SSE, que senão
    # prenderiam o uvicorn esperando conexões que nunca terminam.
    stopping = threading.Event()
    app.state.stopping = stopping
    tool_jobs = ToolJobs(jobs.events)
    app.state.tool_jobs = tool_jobs
    command_jobs = CommandJobs(jobs.events)
    app.state.command_jobs = command_jobs
    # Uma tarefa por vez (steps, ferramentas, comando): conferir e iniciar sob a mesma
    # trava, senão duas abas podem passar pela conferência ao mesmo tempo.
    start_lock = threading.Lock()
    app.state.start_lock = start_lock
    # Restaurar ou apagar originais em andamento ("restore"/"purge"); muda sob start_lock.
    originals_task: dict[str, str | None] = {"running": None}

    def _busy() -> JSONResponse | None:
        """409 se alguma tarefa está rodando; None se o painel está livre."""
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

    # ── informação ─────────────────────────────────────────────────────────

    @app.get("/api/info")
    def info() -> dict[str, Any]:
        """Versão, arquivo de config e situação de cada pasta configurada."""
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
            else:  # a saída é criada pelo step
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
        """Relê a configuração do banco (gravada por outro lugar: terminal, outra aba)."""
        # Sob start_lock: uma tarefa que começasse agora teria os handlers de log fechados.
        with start_lock:
            if jobs.running:
                return JSONResponse({"detail": "Wait until the run stops."}, status_code=409)
            cfg, error = _load_cfg()
            if cfg is None:
                return JSONResponse({"detail": error}, status_code=500)
            try:
                from emupipeline.core.config import reload_config

                # Config novo para as próximas execuções; uma execução em andamento
                # (não há: 409 acima) continuaria com o dela.
                cfg = reload_config()
            except (FileNotFoundError, SystemExit, OSError, ValueError) as exc:
                return JSONResponse({"detail": str(exc).strip()}, status_code=500)
            # O log passa a ir para a pasta do config novo (paths.output_logs).
            from emupipeline.core.logger import reset_loggers

            reset_loggers()
        return JSONResponse({"reloaded": True, "config_origin": cfg.origin})

    # ── configurações (EVS-WO-006) ─────────────────────────────────────

    @app.get("/api/settings")
    def settings_read() -> dict[str, Any]:
        """Versão atual: o que está gravado, o que vale (com padrões) e o schema da tela."""
        return settings_api.read()

    @app.post("/api/settings")
    def settings_save(payload: SettingsRequest) -> JSONResponse:
        """Grava uma versão nova. Nada inválido é gravado (422, campo a campo)."""
        status, body = settings_api.save(payload.values, payload.expected)
        if status == 200:
            body["applied"] = _apply_new_config()
        return JSONResponse(body, status_code=status)

    @app.get("/api/settings/history")
    def settings_history() -> dict[str, Any]:
        """Versões gravadas, da mais nova para a mais antiga."""
        return settings_api.history()

    @app.get("/api/settings/revision/{revision}")
    def settings_revision(revision: int) -> JSONResponse:
        """Os valores de uma versão (para mostrar o que mudou)."""
        status, body = settings_api.revision(revision)
        return JSONResponse(body, status_code=status)

    @app.post("/api/settings/restore")
    def settings_restore(payload: RestoreRequest) -> JSONResponse:
        """Volta a uma versão antiga (vira uma versão nova)."""
        status, body = settings_api.restore(payload.revision)
        if status == 200:
            body["applied"] = _apply_new_config()
        return JSONResponse(body, status_code=status)

    # ── benchmark e catálogo (EVS-WO-007 T2/T4) ───────────────────────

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
        """Mede tempo e erro de cada modelo de upscale nesta máquina."""
        return _start_command("upscale-bench", payload.model_dump(exclude_none=True))

    @app.post("/api/catalog/scan")
    def catalog_scan(payload: CatalogScanRequest) -> JSONResponse:
        """Varre uma pasta de ROMs de um dispositivo (só lê; grava no catalog.db)."""
        return _start_command("catalog-scan", payload.model_dump(exclude_none=True))

    @app.post("/api/catalog/import-dat")
    def catalog_import(payload: CatalogImportRequest) -> JSONResponse:
        """Importa DATs no catálogo."""
        return _start_command("catalog-import-dat", payload.model_dump())

    @app.post("/api/dats/fetch")
    def dats_fetch(payload: DatsFetchRequest) -> JSONResponse:
        """Baixa DATs de uma fonte (FBNeo, libretro, MAME)."""
        return _start_command("dats-fetch", payload.model_dump(exclude_none=True))

    @app.post("/api/archive/pack")
    def archive_pack(payload: ArchivePackRequest) -> JSONResponse:
        """Empacota ferramentas e DATs baixados numa pasta de backup. Não envia nada."""
        return _start_command("archive-pack", payload.model_dump())

    @app.get("/api/dats", response_model=None)
    def dats_view() -> dict[str, Any] | JSONResponse:
        """As fontes de DAT e o que já foi baixado, com o estado de cada arquivo."""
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
        """O último comando (benchmark ou catálogo) e se há um rodando."""
        return {"running": command_jobs.running, "last": command_jobs.last}

    @app.get("/api/catalog", response_model=None)
    def catalog_view() -> dict[str, Any] | JSONResponse:
        """Resumo do catálogo: DATs, volumes e identificação por sistema."""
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

    # ── originais guardados (EVS-WO-007 T0) ───────────────────────────

    def _base_or_error() -> tuple[Path | None, JSONResponse | None]:
        cfg, error = _load_cfg()
        if cfg is None:
            return None, JSONResponse({"detail": error}, status_code=500)
        return Path(cfg.base_dir), None

    def _originals_change(
        task: str, change: Callable[[Path], tuple[int, dict[str, Any]]]
    ) -> JSONResponse:
        """Restaura ou apaga originais com o painel marcado ocupado (nada começa no meio)."""
        with start_lock:
            if (busy := _busy()) is not None:
                return busy
            base, error = _base_or_error()
            if base is None:
                return error  # type: ignore[return-value]  # — error existe quando base é None
            originals_task["running"] = task
        try:
            status, body = change(base)
        finally:
            with start_lock:
                originals_task["running"] = None
        return JSONResponse(body, status_code=status)

    @app.get("/api/originals", response_model=None)
    def originals() -> dict[str, Any] | JSONResponse:
        """Execuções com originais guardados (em `.emupipeline-original`) e os totais."""
        base, error = _base_or_error()
        if base is None:
            return error  # type: ignore[return-value]  # — error existe quando base é None
        return originals_api.listing(base)

    @app.post("/api/originals/restore")
    def originals_restore(payload: RestoreOriginalsRequest) -> JSONResponse:
        """Devolve os arquivos de uma execução (nunca sobrescreve sem `replace_existing`)."""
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
        """Apaga de vez as execuções com mais de N dias (libera o espaço)."""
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
        """Subpastas (e arquivos, com `files`) para escolher um caminho nas Configurações."""
        status, body = settings_api.list_dirs(path, files=files, hidden=hidden)
        return JSONResponse(body, status_code=status)

    @app.post("/api/fs/mkdir")
    def fs_mkdir(payload: MakeDirRequest) -> JSONResponse:
        """Cria uma pasta nova no seletor (só criar)."""
        status, body = settings_api.make_dir(payload.parent, payload.name)
        return JSONResponse(body, status_code=status)

    @app.get("/api/fs/shortcuts")
    def fs_shortcuts() -> dict[str, Any]:
        """A home e os discos ou cartões montados."""
        return {"shortcuts": settings_api.shortcuts()}

    def _apply_new_config() -> str:
        """Config novo para as próximas execuções. "now" ou "next_run" (há uma rodando)."""
        from emupipeline.core.config import reset_config

        # Sob start_lock: uma tarefa que começasse entre a conferência e o reset_loggers()
        # teria os handlers de log fechados no meio.
        with start_lock:
            if jobs.running:
                reset_config()  # a execução atual continua com o config dela (RunContext)
                return "next_run"
            reset_config()
            cfg, _error = _load_cfg()
            if cfg is not None:
                from emupipeline.core.logger import reset_loggers

                reset_loggers()  # o log passa a ir para a pasta do config novo
            return "now"

    @app.get("/api/steps")
    def steps() -> dict[str, Any]:
        """Todos os steps registrados, com grupo, ordem e avisos de risco."""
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

    # ── execução ───────────────────────────────────────────────────────────

    @app.post("/api/run")
    def run(payload: RunRequest) -> JSONResponse:
        """Inicia uma execução. Responde 409 se já existe uma em andamento."""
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

    # ── favoritos ──────────────────────────────────────────────────────────

    def _favorites(action: Callable[[], dict[str, Any]], *, refused: int = 400) -> JSONResponse:
        """Roda `action`; recusa vira 409 (nome repetido) ou `refused`, com o motivo."""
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
        """Os favoritos, por nome."""
        return _favorites(lambda: {"favorites": [f.to_dict() for f in favorites.all_favorites()]})

    @app.post("/api/favorites")
    def favorites_save(payload: FavoriteRequest) -> JSONResponse:
        """Grava um favorito. 409: o nome existe e `replace` não veio."""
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
        """Apaga um favorito."""

        def drop() -> dict[str, Any]:
            favorites.delete(payload.name)
            return {"deleted": True}

        return _favorites(drop, refused=404)

    # ── ferramentas ────────────────────────────────────────────────────────

    @app.get("/api/tools")
    def tools() -> dict[str, Any]:
        """Situação de cada ferramenta, destinos possíveis e se a senha pode ser pedida."""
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
        """Versão, URL, tamanho e destino de cada ferramenta pedida, sem baixar nada."""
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
        """Instala, atualiza ou remove ferramentas (em segundo plano)."""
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
        """FUSE, Vulkan, PATH, permissões e espaço livre."""
        from emupipeline.tools.cli import doctor_report

        return {"items": [{"item": i, "state": s, "detail": d} for i, s, d in doctor_report()]}

    @app.post("/api/cancel")
    def cancel() -> dict[str, Any]:
        """Cancela o que estiver rodando: steps, instalação ou comando."""
        stopped = jobs.cancel()
        stopped = tool_jobs.cancel() or stopped
        stopped = command_jobs.cancel() or stopped
        return {"cancelled": stopped}

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        """Estado da execução atual ou da última."""
        return jobs.snapshot()

    @app.get("/api/events")
    async def events(
        request: Request, since: int = 0, follow: bool = True, instance: str = ""
    ) -> StreamingResponse:
        """
        Server-Sent Events com log e andamento.

        `since` (ou o cabeçalho Last-Event-ID) evita repetir eventos já recebidos.
        O primeiro evento (`hello`) traz o `instance` do servidor: se ele mudou,
        o servidor reiniciou e o cliente deve recarregar o estado.
        `follow=false` devolve os eventos atuais e fecha (útil em testes).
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
        """Entrega um arquivo da pasta de relatórios. Só aceita o nome, sem caminho."""
        folder = _reports_dir()
        safe = Path(name).name
        if folder is None or safe != name or safe.startswith("."):
            return JSONResponse({"detail": "The file is not valid."}, status_code=404)
        media = REPORT_TYPES.get(Path(safe).suffix.lower())
        if media is None:  # um .js ou .svg ao lado não vira recurso do painel
            return JSONResponse({"detail": "This type of file is not available."}, status_code=404)
        target = folder / safe
        if not target.is_file():
            return JSONResponse({"detail": "Cannot find the file."}, status_code=404)
        return FileResponse(target, media_type=media)

    @app.get("/api/imaging/presets")
    def imaging_presets() -> dict[str, Any]:
        """Presets disponíveis (embutidos e do config)."""
        cfg, error = _load_cfg()
        user = cfg.schema.imaging.presets if cfg is not None else {}
        return {"presets": sorted({*preset_mod.BUILTIN, *user}), "error": error}

    @app.get("/api/imaging/images", response_model=None)
    def imaging_images(folder: str, q: str = "") -> dict[str, Any] | JSONResponse:
        """Imagens de uma pasta conhecida do config (caminhos relativos)."""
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
        """Gera antes/depois de um preset numa imagem; os arquivos ficam só no cache."""
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": error}, status_code=400)
        try:
            return preview.make_preview(cfg, payload.folder, payload.image, payload.preset)
        except preview.PreviewError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.get("/api/triage", response_model=None)
    def triage() -> dict[str, Any] | JSONResponse:
        """O relatório de triagem mais novo (classes, duplicadas) para a tela."""
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": error}, status_code=500)
        return triage_view.summary(cfg)

    @app.get("/api/triage/thumb", response_model=None)
    def triage_thumb(path: str = "") -> FileResponse | JSONResponse:
        """Miniatura de uma imagem de paths.images (gerada pelo ImageMagick, em cache)."""
        cfg, error = _load_cfg()
        if cfg is None:
            return JSONResponse({"detail": error}, status_code=500)
        try:
            return FileResponse(triage_view.thumbnail(cfg, path))
        except preview.PreviewError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.get("/api/imaging/preview/{name}", response_model=None)
    def imaging_preview_file(name: str) -> FileResponse | JSONResponse:
        """Entrega um arquivo do cache de prévias, só pelo nome gerado."""
        cfg, _ = _load_cfg()
        path = preview.cached_file(cfg, name) if cfg is not None else None
        if path is None:
            return JSONResponse({"detail": "Cannot find the preview."}, status_code=404)
        return FileResponse(path)

    @app.post("/api/open-folder")
    def open_folder(payload: OpenFolderRequest) -> JSONResponse:
        """Abre no gerenciador de arquivos uma pasta conhecida do config (não um caminho livre)."""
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
            # Só Linux (escopo do projeto): xdg-open, sem alternativa (D13).
            spawn([binary_or_name("xdg-open"), str(target)])
        except FileNotFoundError:
            return JSONResponse({"opened": False, "detail": _NO_XDG_OPEN.format(path=target)})
        except OSError as exc:
            detail = f"Cannot open the folder {target}: {exc.strerror or exc}"
            return JSONResponse({"opened": False, "detail": detail})
        return JSONResponse({"opened": True, "path": str(target)})

    # Interface: montada por último para as rotas /api/* terem prioridade.
    if UI_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(UI_DIR), html=True), name="ui")

    return app


def _primary_address() -> str | None:
    """O IPv4 de saída desta máquina (UDP sem enviar nada), ou None sem rede."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # TEST-NET: connect() em UDP não manda pacote
            return str(probe.getsockname()[0])
    except OSError:
        return None


SIOCGIFADDR = 0x8915  # ioctl do Linux: endereço IPv4 de uma interface
IF_INET6 = Path("/proc/net/if_inet6")  # Linux: um IPv6 por linha, de todas as interfaces


def _interface_addresses() -> list[str]:
    """
    Os endereços de todas as interfaces (cabo, Wi-Fi, VPN…), não só o da rota padrão.

    IPv4 pelo ioctl SIOCGIFADDR de cada nome de `socket.if_nameindex()`; IPv6 de
    /proc/net/if_inet6, entre colchetes como no cabeçalho Host. Só biblioteca padrão.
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
                continue  # interface sem IPv4
            found.append(socket.inet_ntoa(answer[20:24]))
    try:
        table = IF_INET6.read_text(encoding="ascii")
    except OSError:
        table = ""
    for line in table.splitlines():
        found.append(f"[{ipaddress.IPv6Address(int(line.split()[0], 16))}]")
    return found


def machine_addresses() -> list[str]:
    """Os endereços desta máquina (como aparecem no cabeçalho Host; IPv6 entre colchetes)."""
    found: list[str] = []
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None)
    except OSError:
        infos = []
    for family, *_rest, sockaddr in infos:
        addr = str(sockaddr[0]).split("%")[0]  # sem a zona (fe80::1%eth0)
        found.append(f"[{addr}]" if family == socket.AF_INET6 else addr)
    found += _interface_addresses()
    primary = _primary_address()
    if primary is not None:
        found.append(primary)
    return list(dict.fromkeys(found))


def network_hosts(bind: str) -> list[str]:
    """
    Hosts aceitos quando o painel escuta na rede: loopback, o endereço pedido e os desta máquina.

    Tudo em minúsculas (o navegador manda o Host assim e o Starlette compara o texto exato),
    com o nome da máquina também em `<nome>.local` (mDNS). Nunca "*": um site que reaponta o
    próprio nome para esta máquina (DNS rebinding) manda o nome dele no Host e é recusado.
    """
    name = socket.gethostname().lower()
    names = [name] if name.endswith(".local") else [name, f"{name}.local"]
    hosts = ["127.0.0.1", "localhost", "[::1]", *names, *machine_addresses()]
    if bind not in ("0.0.0.0", "::"):  # noqa: S104 — só compara o texto do host; não abre socket
        hosts.append(f"[{bind}]" if ":" in bind else bind)
    return list(dict.fromkeys(h.lower() for h in hosts))


def _bind(host: str, port: int) -> socket.socket:
    """
    Abre a porta do painel (como o uvicorn faria), antes de mostrar o endereço.

    O socket vai pronto para o uvicorn: entre conferir e escutar não há janela para
    outro programa pegar a porta.
    """
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        # Escutar já: com SO_REUSEADDR, dois binds sem listen passam (dois painéis
        # juntos). O uvicorn chamar listen de novo não faz mal.
        sock.listen(socket.SOMAXCONN)
    except OSError:
        sock.close()
        raise
    sock.set_inheritable(True)
    return sock


def _bind_or_exit(host: str, port: int, announce: Callable[[str], object] | None) -> socket.socket:
    """`_bind`, ou sai com 2 e uma frase (sem endereço, sem token, sem abrir o navegador)."""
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
    """Inicia o servidor (bloqueia até Ctrl+C). `announce` mostra o endereço (o cli passa print)."""
    import uvicorn

    sock = _bind_or_exit(host, port, announce)
    port = sock.getsockname()[1]  # a porta de verdade (0 = o sistema escolhe)
    wildcard = host in ("0.0.0.0", "::")  # noqa: S104 — só compara o texto do host; não abre socket
    shown = "127.0.0.1" if wildcard else host
    url = f"http://{shown}:{port}/"
    if host in LOOPBACK_HOSTS:
        app = create_app(allowed_hosts=["127.0.0.1", "localhost", "[::1]"], token=None)
        urls = [url]
    else:
        # Na rede: Host só desta máquina e um token novo a cada execução (WO-001 T15).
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
    """uvicorn.Server que avisa os fluxos SSE quando recebe Ctrl+C ou SIGTERM."""
    import uvicorn

    class _Server(uvicorn.Server):
        def handle_exit(self, sig: int, frame: Any) -> None:
            stopping.set()
            super().handle_exit(sig, frame)

    return _Server(config)
