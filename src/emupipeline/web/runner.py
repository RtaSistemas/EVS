"""
Executor de jobs do painel web.

Roda uma lista de steps em uma thread separada e publica eventos (log, estado
de cada step, estado do job) em um log de eventos com número de sequência.
O servidor lê esse log e o envia ao navegador por Server-Sent Events.

Não depende de FastAPI: pode ser testado e usado sozinho.

Modelo de operação: um operador, um job por vez.
"""

from __future__ import annotations

import contextlib
import inspect
import logging
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode

# Quantos eventos ficam em memória. Um cliente que reconecta depois disso
# recebe o estado atual por /api/status, não o histórico completo.
MAX_EVENTS = 5000

# Palavra que o usuário deve digitar para liberar o step de limpeza.
DELETE_CONFIRMATION = "DELETAR"

MODES: dict[str, ExecutionMode] = {
    "normal": ExecutionMode.NORMAL,
    "dry-run": ExecutionMode.DRY_RUN,
    "audit": ExecutionMode.AUDIT,
}


class JobBusyError(RuntimeError):
    """Já existe um job em execução."""


class JobRequestError(ValueError):
    """O pedido de execução não é válido (step desconhecido, falta confirmação…)."""


# ---------------------------------------------------------------------------
# Log de eventos
# ---------------------------------------------------------------------------


class EventLog:
    """Log de eventos thread-safe com número de sequência crescente."""

    def __init__(self, maxlen: int = MAX_EVENTS) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self._seq = 0

    def publish(self, event_type: str, **data: Any) -> dict[str, Any]:
        """Adiciona um evento e devolve-o com `seq`, `type` e `ts` preenchidos."""
        with self._lock:
            self._seq += 1
            event = {"seq": self._seq, "type": event_type, "ts": time.time(), **data}
            self._events.append(event)
            return event

    def since(self, seq: int) -> list[dict[str, Any]]:
        """Eventos com número de sequência maior que `seq`, em ordem."""
        with self._lock:
            return [e for e in self._events if e["seq"] > seq]

    @property
    def last_seq(self) -> int:
        """Número do último evento publicado (0 se nenhum)."""
        with self._lock:
            return self._seq


class _EventLogHandler(logging.Handler):
    """Envia cada registro de log do pipeline para o EventLog."""

    def __init__(self, events: EventLog, job_id: str) -> None:
        super().__init__(level=logging.INFO)
        self._events = events
        self._job_id = job_id
        # Alguns steps registram ERROR e retornam sem levantar exceção
        # (ex.: igir ausente). O runner usa este contador para marcar o step.
        self.error_count = 0
        self.last_error: str | None = None

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if record.levelno >= logging.ERROR:
                self.error_count += 1
                self.last_error = record.getMessage().strip().splitlines()[0][:300]
            self._events.publish(
                "log",
                job=self._job_id,
                level=record.levelname,
                logger=record.name,
                msg=record.getMessage(),
            )
        except Exception:  # noqa: BLE001 — um log nunca pode derrubar o job
            self.handleError(record)


# ---------------------------------------------------------------------------
# Estado do job
# ---------------------------------------------------------------------------


@dataclass
class StepRun:
    """Estado de um step dentro de um job."""

    id: str
    label: str
    menu_number: int
    state: str = "pending"  # pending | running | done | error | skipped | cancelled
    stats: dict[str, int] = field(default_factory=dict)
    started: float | None = None
    finished: float | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        duration = None
        if self.started is not None:
            duration = round((self.finished or time.time()) - self.started, 2)
        return {
            "id": self.id,
            "label": self.label,
            "menu_number": self.menu_number,
            "state": self.state,
            "stats": dict(self.stats),
            "duration_s": duration,
            "error": self.error,
        }


@dataclass
class Job:
    """Um pedido de execução e o seu andamento."""

    id: str
    mode: str
    stop_on_error: bool
    threads: int | None
    steps: list[StepRun]
    status: str = "queued"  # queued | running | done | failed | cancelled
    started: float | None = None
    finished: float | None = None
    error: str | None = None
    reports: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "mode": self.mode,
            "stop_on_error": self.stop_on_error,
            "threads": self.threads,
            "status": self.status,
            "started": self.started,
            "finished": self.finished,
            "error": self.error,
            "reports": list(self.reports),
            "steps": [s.to_dict() for s in self.steps],
        }


# ---------------------------------------------------------------------------
# Gerenciador
# ---------------------------------------------------------------------------


class JobManager:
    """Inicia jobs, guarda o job atual e publica eventos."""

    def __init__(self, events: EventLog | None = None) -> None:
        self.events = events or EventLog()
        self._lock = threading.Lock()
        self._job: Job | None = None
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()

    # ── consulta ───────────────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        """True enquanto a thread do job atual está viva."""
        return self._thread is not None and self._thread.is_alive()

    def snapshot(self) -> dict[str, Any]:
        """Estado atual para /api/status (e para clientes que reconectam)."""
        with self._lock:
            job = self._job.to_dict() if self._job else None
        return {"running": self.running, "job": job, "last_seq": self.events.last_seq}

    # ── controle ───────────────────────────────────────────────────────────

    def start(
        self,
        step_ids: list[str],
        mode: str = "normal",
        *,
        stop_on_error: bool = True,
        threads: int | None = None,
        confirm: str = "",
        wait: bool = False,
    ) -> Job:
        """
        Valida o pedido e inicia o job em uma thread.

        Raises:
            JobBusyError: já existe um job em execução.
            JobRequestError: pedido inválido.
        """
        from emupipeline.core.registry import get_all_steps

        if mode not in MODES:
            raise JobRequestError(f"Modo desconhecido: {mode!r}. Use: {', '.join(MODES)}.")
        if not step_ids:
            raise JobRequestError("Escolha pelo menos um step.")
        if threads is not None and not 1 <= threads <= 64:
            raise JobRequestError("threads deve estar entre 1 e 64.")

        registry = get_all_steps()
        unknown = [s for s in step_ids if s not in registry]
        if unknown:
            raise JobRequestError(f"Step desconhecido: {', '.join(unknown)}.")

        if (
            "clean_originals" in step_ids
            and mode == "normal"
            and confirm.strip() != DELETE_CONFIRMATION
        ):
            raise JobRequestError(
                f"O step 'Limpar originais' apaga arquivos. "
                f"Digite {DELETE_CONFIRMATION} para confirmar."
            )

        classes = sorted(
            (registry[s] for s in dict.fromkeys(step_ids)),
            key=lambda c: (c.meta.pipeline_order, c.meta.menu_number),
        )
        job = Job(
            id=uuid.uuid4().hex[:12],
            mode=mode,
            stop_on_error=stop_on_error,
            threads=threads,
            steps=[StepRun(c.meta.id, c.meta.label, c.meta.menu_number) for c in classes],
        )

        with self._lock:
            if self.running:
                raise JobBusyError("Já existe uma execução em andamento.")
            self._job = job
            self._cancel.clear()
            self._thread = threading.Thread(
                target=self._run,
                args=(job, classes, confirm.strip() == DELETE_CONFIRMATION),
                name=f"emupipeline-job-{job.id}",
                daemon=True,
            )
            self._thread.start()

        if wait:
            self.wait()
        return job

    def cancel(self) -> bool:
        """Pede o cancelamento. O step atual termina; os seguintes não começam."""
        if not self.running:
            return False
        self._cancel.set()
        self.events.publish(
            "log",
            job=self._job.id if self._job else None,
            level="WARNING",
            logger="Web",
            msg="Cancelamento pedido. O step atual vai terminar antes.",
        )
        return True

    def wait(self, timeout: float | None = None) -> None:
        """Espera a thread do job atual terminar (usado em testes)."""
        if self._thread is not None:
            self._thread.join(timeout)

    # ── execução ───────────────────────────────────────────────────────────

    def _publish_step(self, job: Job, step: StepRun) -> None:
        self.events.publish("step", job=job.id, step=step.to_dict())

    def _publish_job(self, job: Job) -> None:
        self.events.publish("job", job=job.to_dict())

    def _run(self, job: Job, classes: list[Any], confirmed: bool) -> None:
        from emupipeline.core.logger import add_global_handler, new_run_id, remove_global_handler
        from emupipeline.core.metrics import MetricsCollector

        handler = _EventLogHandler(self.events, job.id)
        add_global_handler(handler)
        log = logging.getLogger("Web")
        if handler not in log.handlers:
            log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False

        exec_mode = MODES[job.mode]
        audit = AuditReport() if exec_mode == ExecutionMode.AUDIT else None
        collector = MetricsCollector(run_id=new_run_id())
        restore_threads = self._override_threads(job.threads)
        dat: Any = None

        job.status = "running"
        job.started = time.time()
        self._publish_job(job)
        log.info(f"Execução {job.id} iniciada no modo {job.mode} com {len(classes)} step(s).")

        try:
            for cls, step in zip(classes, job.steps, strict=True):
                if self._cancel.is_set():
                    step.state = "cancelled"
                    self._publish_step(job, step)
                    continue

                step.state = "running"
                step.started = time.time()
                self._publish_step(job, step)
                errors_before = handler.error_count
                try:
                    instance = self._make_step(cls, exec_mode, audit, confirmed)
                    if cls.meta.requires_dat:
                        if dat is None:
                            dat = self._load_dat(log)
                        if dat is None:
                            step.state = "skipped"
                            step.error = "DAT não encontrado (paths.dat_file)."
                            continue
                        instance.run(dat=dat)
                    else:
                        instance.run()
                    step.stats = instance.get_stats() if hasattr(instance, "get_stats") else {}
                    if step.stats.get("error") or handler.error_count > errors_before:
                        step.state = "error"
                        if handler.error_count > errors_before:
                            step.error = handler.last_error
                        if job.stop_on_error:
                            self._cancel.set()
                    else:
                        step.state = "done"
                    metrics = getattr(instance, "last_metrics", None)
                    if metrics is not None:
                        collector.register(metrics)
                except Exception as exc:  # noqa: BLE001 — o erro vai para a interface
                    step.state = "error"
                    step.error = f"{type(exc).__name__}: {exc}"
                    log.error(f"Erro em '{step.label}': {step.error}")
                    if job.stop_on_error:
                        self._cancel.set()
                finally:
                    step.finished = time.time()
                    self._publish_step(job, step)

            job.reports = self._export_reports(collector, audit, log)
            if self._cancel.is_set():
                job.status = (
                    "cancelled" if not any(s.state == "error" for s in job.steps) else "failed"
                )
            else:
                job.status = "failed" if any(s.state == "error" for s in job.steps) else "done"
        except Exception as exc:  # noqa: BLE001
            job.status = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
            log.error(f"Falha geral na execução: {job.error}")
        finally:
            restore_threads()
            job.finished = time.time()
            log.info(f"Execução {job.id} terminou: {job.status}.")
            self._publish_job(job)
            remove_global_handler(handler)
            log.removeHandler(handler)

    @staticmethod
    def _make_step(
        cls: Any, mode: ExecutionMode, audit: AuditReport | None, confirmed: bool
    ) -> Any:
        """Instancia o step passando só os argumentos que o construtor aceita."""
        params = inspect.signature(cls.__init__).parameters
        kwargs: dict[str, Any] = {}
        if "mode" in params:
            kwargs["mode"] = mode
        if "audit" in params:
            kwargs["audit"] = audit
        if "confirmed" in params:
            kwargs["confirmed"] = confirmed
        return cls(**kwargs)

    @staticmethod
    def _load_dat(log: logging.Logger) -> Any:
        from emupipeline.core.config import cfg
        from emupipeline.core.dat_manager import DatMaster

        dat_path = cfg.get("paths", "dat_file")
        if not dat_path or not Path(str(dat_path)).exists():
            log.warning(f"DAT não encontrado: {dat_path}. Steps que precisam dele serão pulados.")
            return None
        return DatMaster(dat_path)

    @staticmethod
    def _override_threads(threads: int | None) -> Any:
        """Troca global.threads durante o job. Devolve uma função que restaura o valor."""
        if threads is None:
            return lambda: None
        from emupipeline.core.config import cfg

        section = cfg.get("global")
        old = getattr(section, "threads", None)
        try:
            section.threads = threads
        except (AttributeError, TypeError, ValueError):
            return lambda: None

        def _restore() -> None:
            with contextlib.suppress(AttributeError, TypeError, ValueError):
                section.threads = old

        return _restore

    @staticmethod
    def _export_reports(
        collector: Any, audit: AuditReport | None, log: logging.Logger
    ) -> list[str]:
        """Grava metrics.json (e o relatório de auditoria) em paths.output_reports."""
        from emupipeline.core.config import cfg

        reports_raw = cfg.get("paths", "output_reports")
        if not reports_raw:
            return []
        reports = Path(str(reports_raw))
        written: list[str] = []
        try:
            collector.export_json(reports / "metrics.json")
            written.append("metrics.json")
            if audit is not None:
                audit.export_json(reports / "audit_report.json")
                audit.export_html(reports / "audit_report.html")
                written += ["audit_report.json", "audit_report.html"]
        except OSError as exc:
            log.warning(f"Não foi possível gravar relatórios em {reports}: {exc}")
        return written
