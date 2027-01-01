"""
Factory of loggers with two outputs:

  Console → readable text, configurable level
  File    → structured JSON (when structured_logging=true in the config) or text

The field `user_facing=True` in extra separates technical lines from lines for the user.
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

# Correlation ID, made at the first structured log line
_RUN_ID: str = ""


def new_run_id() -> str:
    """Make and keep a new UUID4 as the run_id. Call it at the start of the pipeline."""
    global _RUN_ID
    _RUN_ID = str(uuid.uuid4())
    return _RUN_ID


def set_run_id(run_id: str) -> None:
    """Use `run_id` (of the RunContext) in the log lines of this run."""
    global _RUN_ID
    _RUN_ID = run_id


def reset_run_id() -> None:
    """Clear the current run_id (to isolate runs in tests)."""
    global _RUN_ID
    _RUN_ID = ""


class JsonFormatter(logging.Formatter):
    """One JSON line for each event, for ELK/Grafana/Loki."""

    def format(self, record: logging.LogRecord) -> str:
        global _RUN_ID
        if not _RUN_ID:
            _RUN_ID = str(uuid.uuid4())

        data: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": printable(record.getMessage()),  # a latin-1 name is shown as \xe9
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
    """Text that any UTF-8 output accepts: a latin-1 name (surrogate) becomes `\xe9`."""

    def format(self, record: logging.LogRecord) -> str:
        return printable(super().format(record))


_TEXT_FMT = _PrintableFormatter(
    "%(asctime)s | %(name)-20s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)

_configured: set[str] = set()
_no_file: set[Path] = set()  # log files that failed (one warning for each)

# More handlers, connected to all the loggers of the pipeline (example: web panel).
# The loggers use propagate=False, thus a handler at the root gets nothing.
_global_handlers: list[logging.Handler] = []


def add_global_handler(handler: logging.Handler) -> None:
    """Connect `handler` to all the loggers that exist and to the ones that will be made."""
    if handler in _global_handlers:
        return
    _global_handlers.append(handler)
    for name in _configured:
        logging.getLogger(name).addHandler(handler)


def remove_global_handler(handler: logging.Handler) -> None:
    """Disconnect `handler` from all the loggers of the pipeline. Ignore it if it is not connected."""
    if handler not in _global_handlers:
        return
    _global_handlers.remove(handler)
    for name in _configured:
        logging.getLogger(name).removeHandler(handler)


def reset_loggers(*, clear_global: bool = False) -> None:
    """
    Remove the console and file handlers that `setup_logger` made.

    The next `setup_logger(name)` reads the config again (example: after a new load of the
    configuration, or between tests). The log files are closed.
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
    """No log file: tell it one time (each step has its own logger)."""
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

    # Read the config late, to prevent a circular import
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
        # Without a config (or with an incorrect one): log only to the console, level INFO.
        log_dir = None

    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    # Console — always readable text
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(_TEXT_FMT)
    ch.setLevel(level)
    logger.addHandler(ch)

    # File — JSON or text, automatic rotation
    if log_dir:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            fh = RotatingFileHandler(
                log_dir / "pipeline.log",
                maxBytes=10 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
                errors="backslashreplace",  # nothing is lost, also with a different formatter
            )
            fh.setFormatter(JsonFormatter() if use_json else _TEXT_FMT)
            fh.setLevel(logging.DEBUG)
            logger.addHandler(fh)
        except OSError as exc:
            _warn_no_file(logger, log_dir / "pipeline.log", exc)

    return logger
