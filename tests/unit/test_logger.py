"""
Testes para emupipeline.core.logger.

Cobertura: JsonFormatter.format() (linhas 24-36), OSError no file handler (89-90),
setup_logger com structured_logging=True.
"""

from __future__ import annotations

import json
import logging
import sys
from logging.handlers import RotatingFileHandler
from unittest.mock import patch

import pytest

# ---------------------------------------------------------------------------
# JsonFormatter
# ---------------------------------------------------------------------------


class TestJsonFormatter:
    def _make_record(
        self,
        name: str = "test",
        level: int = logging.INFO,
        msg: str = "hello",
        exc_info: object = None,
    ) -> logging.LogRecord:
        return logging.LogRecord(
            name=name,
            level=level,
            pathname="",
            lineno=0,
            msg=msg,
            args=(),
            exc_info=exc_info,
        )

    def test_format_returns_valid_json(self):
        from emupipeline.core.logger import JsonFormatter

        fmt = JsonFormatter()
        record = self._make_record()
        result = fmt.format(record)
        data = json.loads(result)
        assert data["level"] == "INFO"
        assert data["msg"] == "hello"
        assert data["logger"] == "test"
        assert "ts" in data
        assert "thread" in data

    def test_format_includes_optional_step_field(self):
        from emupipeline.core.logger import JsonFormatter

        fmt = JsonFormatter()
        record = self._make_record()
        record.step = "DatSplitter"
        result = fmt.format(record)
        data = json.loads(result)
        assert data["step"] == "DatSplitter"

    def test_format_includes_optional_duration_field(self):
        from emupipeline.core.logger import JsonFormatter

        fmt = JsonFormatter()
        record = self._make_record()
        record.duration_s = 3.14
        result = fmt.format(record)
        data = json.loads(result)
        assert data["duration_s"] == pytest.approx(3.14)

    def test_format_includes_exc_info(self):
        from emupipeline.core.logger import JsonFormatter

        fmt = JsonFormatter()
        try:
            raise ValueError("boom")
        except ValueError:
            exc_info = sys.exc_info()
        record = self._make_record(level=logging.ERROR, exc_info=exc_info)
        result = fmt.format(record)
        data = json.loads(result)
        assert "exc" in data
        assert "ValueError" in data["exc"]
        assert "boom" in data["exc"]

    def test_format_skips_absent_optional_fields(self):
        from emupipeline.core.logger import JsonFormatter, reset_run_id

        reset_run_id()
        fmt = JsonFormatter()
        record = self._make_record()
        result = fmt.format(record)
        data = json.loads(result)
        # run_id é gerado automaticamente ao primeiro log estruturado — deve existir
        assert "run_id" in data
        # campos opcionais que dependem de atributos no record não devem estar presentes
        for field in ("step", "file", "duration_s", "stats"):
            assert field not in data


# ---------------------------------------------------------------------------
# setup_logger
# ---------------------------------------------------------------------------


class TestSetupLogger:
    def _unique_name(self, suffix: str) -> str:
        """Gera nome único para evitar colisão com loggers já configurados."""
        import random

        return f"_test_{suffix}_{random.randint(100000, 999999)}"  # noqa: S311 — nome aleatório de teste, sem uso criptográfico

    def test_returns_logger_instance(self, config_factory):
        config_factory()
        from emupipeline.core.logger import setup_logger

        name = self._unique_name("basic")
        logger = setup_logger(name)
        assert isinstance(logger, logging.Logger)

    def test_idempotent_second_call_returns_same(self, config_factory):
        config_factory()
        from emupipeline.core.logger import setup_logger

        name = self._unique_name("idem")
        l1 = setup_logger(name)
        l2 = setup_logger(name)
        assert l1 is l2

    def test_logger_has_console_handler(self, config_factory):
        config_factory()
        from emupipeline.core.logger import setup_logger

        name = self._unique_name("console")
        logger = setup_logger(name)
        assert any(isinstance(h, logging.StreamHandler) for h in logger.handlers)

    def test_logger_has_file_handler_when_log_dir_set(self, config_factory):
        config_factory()
        from emupipeline.core.logger import setup_logger

        name = self._unique_name("file")
        logger = setup_logger(name)
        assert any(isinstance(h, RotatingFileHandler) for h in logger.handlers)

    def test_oserror_on_file_handler_does_not_crash(self, config_factory):
        """OSError ao criar RotatingFileHandler é silenciada — logger ainda é retornado."""
        config_factory()
        from emupipeline.core.logger import _configured, setup_logger

        name = self._unique_name("oserr")
        _configured.discard(name)

        with patch("emupipeline.core.logger.RotatingFileHandler", side_effect=OSError("disk full")):
            logger = setup_logger(name)

        assert isinstance(logger, logging.Logger)
        # Apenas o console handler deve estar presente
        assert all(not isinstance(h, RotatingFileHandler) for h in logger.handlers)

    def test_unwritable_log_is_told_once(self, config_factory, capsys):
        """Antes: o programa seguia sem arquivo de log, sem dizer."""
        from emupipeline.core.logger import setup_logger

        config_factory()
        with patch("emupipeline.core.logger.RotatingFileHandler", side_effect=OSError("cheio")):
            setup_logger(self._unique_name("a"))
            setup_logger(self._unique_name("b"))
        out = capsys.readouterr().out
        assert out.count("não consigo gravar o arquivo de log") == 1
        assert "pipeline.log" in out and "cheio" in out and "paths.output_logs" in out

    def test_structured_logging_uses_json_formatter(self, config_factory):
        """structured_logging=True deve usar JsonFormatter no handler de arquivo."""
        config_factory({"global": {"structured_logging": True}})
        from emupipeline.core.logger import JsonFormatter, _configured, setup_logger

        name = self._unique_name("json")
        _configured.discard(name)

        logger = setup_logger(name)

        json_handlers = [
            h
            for h in logger.handlers
            if isinstance(h, RotatingFileHandler) and isinstance(h.formatter, JsonFormatter)
        ]
        assert len(json_handlers) >= 1


class TestNonUtf8Names:
    """Nome latin-1 (surrogate) dava "--- Logging error ---" e a linha se perdia."""

    NAME = b"caf\xe9.png".decode("utf-8", "surrogateescape")

    def _logger(self, monkeypatch, config_factory, overrides=None):
        import io
        import random

        config_factory(overrides or {})
        from emupipeline.core.logger import setup_logger

        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", errors="strict")
        err = io.StringIO()
        monkeypatch.setattr(sys, "stdout", out)
        monkeypatch.setattr(sys, "stderr", err)
        name = f"_test_latin1_{random.randint(100000, 999999)}"  # noqa: S311 — nome de teste
        logger = setup_logger(name)
        return logger, out, err

    @staticmethod
    def _file(logger):
        (fh,) = [h for h in logger.handlers if isinstance(h, RotatingFileHandler)]
        fh.flush()
        return fh

    def test_console_and_text_file(self, monkeypatch, config_factory):
        logger, out, err = self._logger(monkeypatch, config_factory)
        logger.info("Processando " + self.NAME)
        out.flush()
        assert err.getvalue() == ""  # sem "--- Logging error ---"
        assert out.buffer.getvalue().decode("utf-8").endswith("Processando caf\\xe9.png\n")
        fh = self._file(logger)
        assert fh.errors == "backslashreplace"
        from pathlib import Path

        data = Path(fh.baseFilename).read_bytes()
        assert data.endswith(b"Processando caf\\xe9.png\n")

    def test_json_file(self, monkeypatch, config_factory):
        logger, _out, err = self._logger(
            monkeypatch, config_factory, {"global": {"structured_logging": True}}
        )
        logger.info("Processando " + self.NAME)
        fh = self._file(logger)
        from pathlib import Path

        line = Path(fh.baseFilename).read_text(encoding="utf-8").splitlines()[-1]
        assert json.loads(line)["msg"] == "Processando caf\\xe9.png"
        assert err.getvalue() == ""

    def test_utf8_text_is_unchanged(self, monkeypatch, config_factory):
        logger, out, _err = self._logger(monkeypatch, config_factory)
        logger.info("ação ok")
        out.flush()
        assert out.buffer.getvalue().decode("utf-8").endswith("| ação ok\n")


# ---------------------------------------------------------------------------
# Handlers globais (usados pelo painel web)
# ---------------------------------------------------------------------------


class TestGlobalHandlers:
    def _unique_name(self, suffix: str) -> str:
        import random

        return f"_test_global_{suffix}_{random.randint(100000, 999999)}"  # noqa: S311 — nome aleatório de teste, sem uso criptográfico

    def test_handler_reaches_existing_and_new_loggers(self, config_factory):
        config_factory()
        from emupipeline.core.logger import (
            add_global_handler,
            remove_global_handler,
            setup_logger,
        )

        existing = setup_logger(self._unique_name("old"))
        handler = logging.NullHandler()
        add_global_handler(handler)
        try:
            created_later = setup_logger(self._unique_name("new"))
            assert handler in existing.handlers
            assert handler in created_later.handlers
        finally:
            remove_global_handler(handler)
        assert handler not in existing.handlers
        assert handler not in created_later.handlers

    def test_add_twice_and_remove_unknown_are_noops(self, config_factory):
        config_factory()
        from emupipeline.core import logger as logger_mod

        handler = logging.NullHandler()
        logger_mod.add_global_handler(handler)
        logger_mod.add_global_handler(handler)
        assert logger_mod._global_handlers.count(handler) == 1
        logger_mod.remove_global_handler(handler)
        logger_mod.remove_global_handler(handler)  # não levanta
        assert handler not in logger_mod._global_handlers


class TestResetLoggers:
    """reset_loggers fecha os arquivos de log e o próximo setup relê o config (WO-001 T6)."""

    def test_log_follows_new_config_after_reset(self, config_factory, tmp_project):
        from emupipeline.core.logger import reset_loggers, setup_logger

        config_factory()
        log = setup_logger("ResetProbe")
        log.info("primeiro")
        first = tmp_project / "output" / "logs" / "pipeline.log"
        assert "primeiro" in first.read_text(encoding="utf-8")

        new_logs = tmp_project / "outros-logs"
        config_factory({"paths": {"output_logs": str(new_logs)}})
        reset_loggers()
        setup_logger("ResetProbe").info("segundo")
        assert "segundo" in (new_logs / "pipeline.log").read_text(encoding="utf-8")
        assert "segundo" not in first.read_text(encoding="utf-8")

    def test_global_handlers_survive_plain_reset(self, config_factory):
        import logging

        from emupipeline.core.logger import (
            add_global_handler,
            remove_global_handler,
            reset_loggers,
            setup_logger,
        )

        config_factory()
        seen: list[str] = []

        class H(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                seen.append(record.getMessage())

        h = H()
        add_global_handler(h)
        try:
            reset_loggers()
            setup_logger("ResetProbe2").info("oi")
        finally:
            remove_global_handler(h)
        assert seen == ["oi"]
