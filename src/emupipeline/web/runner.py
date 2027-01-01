"""
Executor de jobs do painel web.

Roda uma lista de steps em uma thread separada e publica eventos (log, estado
de cada step, estado do job) em um log de eventos com número de sequência.
O servidor lê esse log e o envia ao navegador por Server-Sent Events.

Não depende de FastAPI: pode ser testado e usado sozinho.

Modelo de operação: um operador, um job por vez.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from emupipeline.core.execution_mode import ExecutionMode
from emupipeline.core.pipeline import StepRun, sort_steps

# Quantos eventos ficam em memória. Um cliente que reconecta depois disso
# recebe o estado atual por /api/status, não o histórico completo.
MAX_EVENTS = 5000
# O log do painel fala com o usuário: nada de "dry-run" e "failed".
_MODE_WORDS = {"dry-run": "Simulação", "audit": "Auditoria", "normal": "Execução"}
_STATUS_WORDS = {"done": "concluída", "failed": "terminou com erro", "cancelled": "cancelada"}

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
    """
    Log de eventos thread-safe com número de sequência crescente.

    `instance` identifica este processo. A sequência recomeça em 1 a cada
    início do servidor; com `instance` o navegador percebe que o servidor
    reiniciou e não pula os eventos novos.
    """

    def __init__(self, maxlen: int = MAX_EVENTS) -> None:
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self._seq = 0
        self.instance = uuid.uuid4().hex[:8]

    def publish(self, event_type: str, **data: Any) -> dict[str, Any]:
        """Adiciona um evento e devolve-o com `seq`, `type` e `ts` preenchidos."""
        with self._lock:
            self._seq += 1
            event = {"seq": self._seq, "type": event_type, "ts": time.time(), **data}
            self._events.append(event)
            return event

    def since(self, seq: int) -> list[dict[str, Any]]:
        """
        Eventos com número de sequência maior que `seq`, em ordem.

        Anda de trás para frente e para no primeiro já visto: cada cliente SSE pergunta
        a cada 250 ms, e quase sempre não há nada novo (custo O(novos), não O(buffer)).
        """
        fresh: list[dict[str, Any]] = []
        with self._lock:
            for event in reversed(self._events):
                if event["seq"] <= seq:
                    break
                fresh.append(event)
        fresh.reverse()
        return fresh

    def resume_point(self, last_event_id: str | None, since: int, instance: str | None) -> int:
        """
        Sequência a partir da qual um cliente deve receber eventos.

        Um cursor de outra instância (servidor reiniciado) ou maior que o último
        evento vale 0: o cliente recebe tudo o que esta instância já publicou.

        Args:
            last_event_id: cabeçalho Last-Event-ID (formato ``<instance>:<seq>``).
            since: parâmetro ``since`` da URL.
            instance: parâmetro ``instance`` da URL (opcional).
        """
        if last_event_id:
            inst, _, seq = last_event_id.partition(":")
            cursor = int(seq) if inst == self.instance and seq.isdigit() else 0
        elif instance and instance != self.instance:
            cursor = 0
        else:
            cursor = max(since, 0)
        return cursor if cursor <= self.last_seq else 0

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

    def emit(self, record: logging.LogRecord) -> None:
        try:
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
class Job:
    """Um pedido de execução e o seu andamento."""

    id: str
    mode: str
    stop_on_error: bool
    threads: int | None
    steps: list[StepRun]
    reverify: bool = False
    status: str = "queued"  # queued | running | done | failed | cancelled
    started: float | None = None
    finished: float | None = None
    error: str | None = None
    reports: list[str] = field(default_factory=list)
    run_id: str = ""
    trash: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "mode": self.mode,
            "stop_on_error": self.stop_on_error,
            "threads": self.threads,
            "reverify": self.reverify,
            "status": self.status,
            "started": self.started,
            "finished": self.finished,
            "error": self.error,
            "reports": list(self.reports),
            "run_id": self.run_id,
            "trash": dict(self.trash),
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
        return {
            "running": self.running,
            "job": job,
            "last_seq": self.events.last_seq,
            "instance": self.events.instance,
        }

    # ── controle ───────────────────────────────────────────────────────────

    def start(  # noqa: PLR0913 — opções nomeadas; um objeto de opções não deixaria mais claro
        self,
        step_ids: list[str],
        mode: str = "normal",
        *,
        stop_on_error: bool = True,
        threads: int | None = None,
        reverify: bool = False,
        keep_order: bool = False,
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

        classes: list[type] = [registry[s] for s in dict.fromkeys(step_ids)]
        if not keep_order:
            classes = sort_steps(classes)
        job = Job(
            id=uuid.uuid4().hex[:12],
            mode=mode,
            stop_on_error=stop_on_error,
            threads=threads,
            reverify=reverify,
            steps=[
                StepRun(c.meta.id, c.meta.label, c.meta.menu_number)  # type: ignore[attr-defined]  # — meta vem do @register (StepProtocol)
                for c in classes
            ],
        )

        with self._lock:
            if self.running:
                raise JobBusyError("Já existe uma execução em andamento.")
            self._job = job
            self._cancel.clear()
            self._thread = threading.Thread(
                target=self._run,
                args=(job, classes),
                name=f"emupipeline-job-{job.id}",
                daemon=True,
            )
            self._thread.start()

        if wait:
            self.wait()
        return job

    def cancel(self) -> bool:
        """Pede o cancelamento: o step atual não começa arquivos novos; os seguintes não começam."""
        if not self.running:
            return False
        self._cancel.set()
        self.events.publish(
            "log",
            job=self._job.id if self._job else None,
            level="WARNING",
            logger="Web",
            msg="Cancelamento pedido. Os arquivos em andamento terminam; nenhum outro começa.",
        )
        return True

    def wait(self, timeout: float | None = None) -> None:
        """Espera a thread do job atual terminar (usado em testes)."""
        if self._thread is not None:
            self._thread.join(timeout)

    # ── execução ───────────────────────────────────────────────────────────

    def _publish_step(self, job: Job, step: StepRun) -> None:
        self.events.publish("step", job=job.id, step=step.to_dict())

    def _publish_progress(self, job: Job, step: StepRun) -> None:
        self.events.publish("progress", job=job.id, step=step.id, progress=step.progress)

    def _publish_job(self, job: Job) -> None:
        self.events.publish("job", job=job.to_dict())

    def _run(self, job: Job, classes: list[Any]) -> None:
        from emupipeline.core.logger import add_global_handler, remove_global_handler, setup_logger
        from emupipeline.core.pipeline import Pipeline

        handler = _EventLogHandler(self.events, job.id)
        add_global_handler(handler)
        log = setup_logger("Web")
        pipeline = Pipeline(
            classes,
            MODES[job.mode],
            stop_on_error=job.stop_on_error,
            threads=job.threads,
            reverify=job.reverify,
            keep_order=True,  # `classes` já está na ordem certa
            cancel=self._cancel,
            on_step=lambda step: self._publish_step(job, step),
            on_progress=lambda step: self._publish_progress(job, step),
        )
        job.steps = pipeline.steps
        job.status = "running"
        job.started = time.time()
        self._publish_job(job)
        log.info(f"{_MODE_WORDS[job.mode]} iniciada: {len(classes)} step(s).")
        try:
            result = pipeline.run()
            job.status = result.status
            job.reports = result.reports
            job.run_id = result.run_id
            job.trash = result.trash
        except Exception as exc:  # noqa: BLE001 — erro de um job nunca derruba o servidor
            job.status = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
            log.error(f"Falha geral na execução: {job.error}")
        finally:
            job.finished = time.time()
            log.info(f"{_MODE_WORDS[job.mode]} {_STATUS_WORDS.get(job.status, job.status)}.")
            self._publish_job(job)
            remove_global_handler(handler)
