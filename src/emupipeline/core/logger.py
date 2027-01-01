"""
Fábrica de loggers com duas saídas:

  Console → texto legível, nível configurável
  Arquivo → JSON estruturado (quando structured_logging=true no config)
             ou texto (fallback)

Separação técnico vs usuário via campo `user_facing=True` no extra.
"""

from __future__ import annotations

import json
import logging
import sys
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from emupipeline.core.progress import printable

# Correlation ID gerado lazily na primeira emissão de log estruturado
_RUN_ID: str = ""


def new_run_id() -> str:
    """Gera e armazena um novo UUID4 como run_id. Chame no início do pipeline."""
    global _RUN_ID
    _RUN_ID = str(uuid.uuid4())
    return _RUN_ID


def set_run_id(run_id: str) -> None:
    """Usa `run_id` (do RunContext) nas linhas de log desta execução."""
    global _RUN_ID
    _RUN_ID = run_id


def reset_run_id() -> None:
    """Limpa o run_id atual (útil em testes para isolar execuções)."""
    global _RUN_ID
    _RUN_ID = ""


class JsonFormatter(logging.Formatter):
    """Uma linha JSON por evento — ingestível por ELK/Grafana/Loki."""

    def format(self, record: logging.LogRecord) -> str:
        global _RUN_ID
        if not _RUN_ID:
            _RUN_ID = str(uuid.uuid4())

        data: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": printable(record.getMessage()),  # nome latin-1 aparece como \xe9
            "thread": record.thread,
            "run_id": _RUN_ID,
        }
        for field in ("step", "file", "duration_s", "stats"):
            if hasattr(record, field):
                data[field] = getattr(record, field)
        if record.exc_info:
            data["exc"] = printable(self.formatException(record.exc_info))
        return json.dumps(data, ensure_ascii=False)


class _PrintableFormatter(logging.Formatter):
    """Texto que qualquer saída UTF-8 aceita: nome latin-1 (surrogate) vira `\xe9`."""

    def format(self, record: logging.LogRecord) -> str:
        return printable(super().format(record))


_TEXT_FMT = _PrintableFormatter(
    "%(asctime)s | %(name)-20s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)

_configured: set[str] = set()
_no_file: set[Path] = set()  # arquivos de log que falharam (avisados uma vez)

# Handlers extras ligados a todos os loggers do pipeline (ex.: painel web).
# Os loggers usam propagate=False, então um handler no root não recebe nada.
_global_handlers: list[logging.Handler] = []


def add_global_handler(handler: logging.Handler) -> None:
    """Liga `handler` a todos os loggers já criados e aos que forem criados depois."""
    if handler in _global_handlers:
        return
    _global_handlers.append(handler)
    for name in _configured:
        logging.getLogger(name).addHandler(handler)


def remove_global_handler(handler: logging.Handler) -> None:
    """Desliga `handler` de todos os loggers do pipeline. Ignora se não estiver ligado."""
    if handler not in _global_handlers:
        return
    _global_handlers.remove(handler)
    for name in _configured:
        logging.getLogger(name).removeHandler(handler)


def reset_loggers(*, clear_global: bool = False) -> None:
    """
    Desfaz os handlers de console e de arquivo criados por `setup_logger`.

    O próximo `setup_logger(name)` lê o config de novo (ex.: depois de
    recarregar a configuração, ou entre testes). Arquivos de log são fechados.
    """
    for name in list(_configured):
        logger = logging.getLogger(name)
        for handler in list(logger.handlers):
            if handler in _global_handlers:
                continue
            logger.removeHandler(handler)
            handler.close()
    _configured.clear()
    _no_file.clear()
    if clear_global:
        for name in list(logging.root.manager.loggerDict):
            lg = logging.getLogger(name)
            for handler in list(lg.handlers):
                if handler in _global_handlers:
                    lg.removeHandler(handler)
        _global_handlers.clear()


def _warn_no_file(logger: logging.Logger, path: Path, exc: OSError) -> None:
    """Sem arquivo de log: diz uma vez (cada step tem o seu logger)."""
    if path not in _no_file:
        _no_file.add(path)
        logger.warning(
            f"cannot write the log file {path}: {exc}. The log is only on the screen (the "
            "folder is paths.output_logs)."
        )


def setup_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if name in _configured:
        return logger
    _configured.add(name)
    for handler in _global_handlers:
        logger.addHandler(handler)

    # Lê config de forma lazy para evitar import circular
    level = logging.INFO
    log_dir: Path | None = None
    use_json = False
    try:
        from emupipeline.core.config import get_config

        cfg = get_config()

        level_str = cfg.get("global", "logging_level", "INFO")
        level = getattr(logging, level_str.upper(), logging.INFO)
        log_dir_raw = cfg.get("paths", "output_logs")
        log_dir = Path(str(log_dir_raw)) if log_dir_raw else cfg.base_dir / "output" / "logs"
        use_json = bool(cfg.get("global", "structured_logging", False))
    except (FileNotFoundError, SystemExit, OSError, AttributeError, ValueError):
        # Sem config (ou config inválido): log só no console, nível INFO.
        log_dir = None

    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    # Console — sempre texto legível
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(_TEXT_FMT)
    ch.setLevel(level)
    logger.addHandler(ch)

    # Arquivo — JSON ou texto, rotação automática
    if log_dir:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            fh = RotatingFileHandler(
                log_dir / "pipeline.log",
                maxBytes=10 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
                errors="backslashreplace",  # nada se perde, mesmo com outro formatador
            )
            fh.setFormatter(JsonFormatter() if use_json else _TEXT_FMT)
            fh.setLevel(logging.DEBUG)
            logger.addHandler(fh)
        except OSError as exc:
            _warn_no_file(logger, log_dir / "pipeline.log", exc)

    return logger
