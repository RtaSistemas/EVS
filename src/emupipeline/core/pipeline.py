"""
Executor único de steps.

O terminal (`--pipeline`, `--step N`, menu) e o painel web usam esta classe.
Antes havia três cópias deste laço, e elas já se comportavam diferente.

Regras, iguais em todo lugar:
  - Steps rodam na ordem recomendada (StepMeta.place), ou na ordem dada com
    `keep_order=True` (painel, favoritos). Uma ordem que estraga o resultado gera aviso.
  - Um step termina com "error" se levantar exceção, se contar `error` nas
    estatísticas, ou se gravar uma linha ERROR no log.
  - Depois de um erro, `decide_continue(step)` decide se segue (o menu pergunta
    ao usuário). Sem essa função, vale `stop_on_error`.
  - Cancelamento (`cancel.set()`): o step em andamento recebe o pedido (RunContext.cancel),
    não começa arquivos novos e termina como "cancelled"; os seguintes não começam.
  - Steps que precisam do DAT recebem o mesmo DatMaster (carregado uma vez).
  - No fim, grava metrics.json (e o relatório de auditoria) em paths.output_reports.
  - Andamento por arquivo: `on_progress(step)` recebe o step com `progress`
    preenchido (no máximo ~1 vez por segundo).
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core import runlock
from emupipeline.core.context import run_overrides
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.progress import human_size, progress_sink, savings_line, stat_label
from emupipeline.core.run_context import RunContext, activate
from emupipeline.core.space import disk_full

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from emupipeline.core.config import AppConfig
    from emupipeline.core.step_interface import StepMeta


@dataclass
class StepRun:
    """Estado de um step dentro de uma execução."""

    id: str
    label: str
    menu_number: int
    state: str = "pending"  # pending | running | done | error | skipped | cancelled
    stats: dict[str, int] = field(default_factory=dict)
    started: float | None = None
    finished: float | None = None
    error: str | None = None
    # Último andamento por arquivo (ver core.progress.ProgressTracker.snapshot).
    progress: dict[str, Any] | None = None
    # Nome legível de cada chave de `stats`.
    labels: dict[str, str] = field(default_factory=dict)
    # Linha de economia de espaço ("Economia: 3.2 GB — …"), se o step mediu.
    savings: str | None = None
    # CSV com uma linha por arquivo, se o step gravou.
    file_report: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Representação para JSON (painel web)."""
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
            "progress": self.progress,
            "labels": dict(self.labels),
            "savings": self.savings,
            "file_report": self.file_report,
        }


@dataclass
class PipelineResult:
    """Resultado de uma execução."""

    status: str  # done | failed | cancelled
    steps: list[StepRun]
    reports: list[str] = field(default_factory=list)
    run_id: str = ""
    # Totais dos originais guardados nesta execução (core.trash.TrashSummary.to_dict()).
    trash: dict[str, Any] = field(default_factory=dict)


def trash_summary_line(files: int, size: int, run_id: str) -> str | None:
    """Uma linha para o fim da execução; None se nada foi descartado."""
    if not files:
        return None
    return (
        f"{files} arquivo(s) na pasta de originais ({human_size(size)}), em "
        f".emupipeline-original ao lado de cada arquivo. O espaço só é liberado com "
        f"emupipeline trash purge. Para desfazer: emupipeline trash restore {run_id} "
        "--replace-existing"
    )


class _ErrorCounter(logging.Handler):
    """Conta linhas ERROR do log; guarda a última mensagem."""

    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.count = 0
        self.last: str | None = None
        self._lock_count = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        with self._lock_count:
            self.count += 1
            self.last = record.getMessage().strip().splitlines()[0][:300] if record.msg else None


def sort_steps(classes: Sequence[type]) -> list[type]:
    """Ordem recomendada: o lugar de cada step, depois o número do menu. Remove repetidos."""
    unique = list(dict.fromkeys(classes))
    return sorted(unique, key=lambda c: (c.meta.place, c.meta.menu_number))  # type: ignore[attr-defined]  # — meta vem do @register (StepProtocol)


def order_warnings(classes: Sequence[type]) -> list[str]:
    """Uma linha para cada step que está antes de outro de que depende (StepMeta.after)."""
    metas: list[StepMeta] = [c.meta for c in classes]  # type: ignore[attr-defined]  # — meta vem do @register (StepProtocol)
    found = []
    for index, meta in enumerate(metas):
        later = {m.id: m for m in metas[index + 1 :]}
        for hint in meta.after:
            first = later.get(hint.step)
            if first is not None:
                found.append(
                    f"{first.menu_number}. {first.label} deve vir antes de "
                    f"{meta.menu_number}. {meta.label}: {hint.why}"
                )
    return found


def make_step(
    cls: type,
    mode: ExecutionMode,
    audit: AuditReport | None,
    context: RunContext | None = None,
) -> Any:
    """Instancia o step passando só os argumentos que o construtor aceita."""
    params = inspect.signature(cls).parameters
    kwargs: dict[str, Any] = {}
    if "mode" in params:
        kwargs["mode"] = mode
    if "audit" in params:
        kwargs["audit"] = audit
    instance = cls(**kwargs)
    if context is not None and hasattr(instance, "bind_context"):
        instance.bind_context(context)
    return instance


def load_dat(log: logging.Logger, cfg: AppConfig | None = None) -> Any:
    """DatMaster de paths.dat_file, ou None (com aviso) se o arquivo não existir.

    `cfg`: o config da execução (sem ele, o do processo). Recarregar o config no meio
    de uma execução não troca o DAT que ela usa.
    """
    if cfg is None:
        from emupipeline.core.config import get_config

        cfg = get_config()
    from emupipeline.core.dat_manager import DatMaster

    dat_path = cfg.get("paths", "dat_file")
    if not dat_path or not Path(str(dat_path)).exists():
        log.warning(f"DAT não encontrado: {dat_path}. Steps que precisam dele serão pulados.")
        return None
    return DatMaster(dat_path, cache_dir=Path(cfg.base_dir) / ".cache")


class Pipeline:
    """Uma execução de um ou mais steps."""

    def __init__(  # noqa: PLR0913 — opções nomeadas; um objeto de opções não deixaria mais claro
        self,
        classes: Sequence[type],
        mode: ExecutionMode = ExecutionMode.NORMAL,
        *,
        audit: AuditReport | None = None,
        stop_on_error: bool = True,
        threads: int | None = None,
        reverify: bool = False,
        keep_order: bool = False,
        config: AppConfig | None = None,
        dat: Any = None,
        cancel: threading.Event | None = None,
        on_step: Callable[[StepRun], None] | None = None,
        on_progress: Callable[[StepRun], None] | None = None,
        decide_continue: Callable[[StepRun], bool] | None = None,
        export_reports: bool = True,
        logger: logging.Logger | None = None,
    ) -> None:
        self.classes = list(dict.fromkeys(classes)) if keep_order else sort_steps(classes)
        self.mode = mode
        self.audit = audit if audit is not None or mode != ExecutionMode.AUDIT else AuditReport()
        self.stop_on_error = stop_on_error
        self.threads = threads
        self.reverify = reverify
        # Config desta execução; None = o do processo no momento do run().
        self.app_config = config
        self.dat = dat
        self.cancel = cancel or threading.Event()
        self.on_step = on_step
        self.on_progress = on_progress
        self._file_reports: list[str] = []
        # Criado no início de run(): um run_id e um config por execução.
        self.context: RunContext | None = None
        self.decide_continue = decide_continue
        self.export_reports = export_reports
        if logger is None:
            from emupipeline.core.logger import setup_logger

            logger = setup_logger("Pipeline")
        self.log = logger
        self.steps = [
            StepRun(c.meta.id, c.meta.label, c.meta.menu_number)  # type: ignore[attr-defined]  # — meta vem do @register (StepProtocol)
            for c in self.classes
        ]

    def _emit(self, step: StepRun) -> None:
        if self.on_step is not None:
            self.on_step(step)

    def run(self) -> PipelineResult:
        """
        Executa os steps. Nunca levanta exceção de step: elas viram estado "error".

        Raises:
            RunInProgress: modo normal, e outra execução já muda os arquivos desta biblioteca.
        """
        self.context = RunContext.from_current_config(app=self.app_config, cancel=self.cancel)
        if self.mode != ExecutionMode.NORMAL:
            return self._run_locked()  # simular e auditar não mudam arquivos
        with runlock.hold(self.context.base_dir, "execução de steps"):
            return self._run_locked()

    def _run_locked(self) -> PipelineResult:
        from emupipeline.core.logger import add_global_handler, remove_global_handler, set_run_id
        from emupipeline.core.metrics import MetricsCollector

        assert self.context is not None  # noqa: S101 — run() criou o contexto antes
        set_run_id(self.context.run_id)
        counter = _ErrorCounter()
        add_global_handler(counter)
        collector = MetricsCollector(run_id=self.context.run_id)
        stopped = False  # parou por erro (não pelo usuário)
        for warning in order_warnings(self.classes):
            self.log.warning(f"Ordem: {warning}")
        try:
            with (
                run_overrides(threads=self.threads, reverify=self.reverify),
                activate(self.context),
            ):
                for cls, step in zip(self.classes, self.steps, strict=True):
                    if stopped or self.cancel.is_set():
                        step.state = "cancelled"
                        self._emit(step)
                        continue
                    self._run_one(cls, step, counter, collector)
                    if step.state == "error" and not self._should_continue(step):
                        stopped = True
        finally:
            remove_global_handler(counter)

        reports = self._export(collector) if self.export_reports else []
        reports += self._file_reports
        has_error = any(s.state == "error" for s in self.steps)
        nothing_ran = bool(self.steps) and all(s.state == "skipped" for s in self.steps)
        if has_error or nothing_ran:
            status = "failed"
        elif self.cancel.is_set():
            status = "cancelled"
        else:
            status = "done"
        trash = self.context.trash.summary
        line = trash_summary_line(trash.files, trash.bytes, self.context.run_id)
        if line:
            self.log.info(line)
        return PipelineResult(
            status=status,
            steps=self.steps,
            reports=reports,
            run_id=self.context.run_id,
            trash=trash.to_dict(),
        )

    def _should_continue(self, step: StepRun) -> bool:
        if self.decide_continue is not None:
            return bool(self.decide_continue(step))
        return not self.stop_on_error

    def _run_one(self, cls: type, step: StepRun, counter: _ErrorCounter, collector: Any) -> None:
        step.state = "running"
        step.started = time.time()
        self._emit(step)
        errors_before = counter.count
        try:
            instance = make_step(cls, self.mode, self.audit, self.context)
            if cls.meta.requires_dat:  # type: ignore[attr-defined]  # — meta vem do @register (StepProtocol)
                if self.dat is None:
                    self.dat = load_dat(self.log, self.context.app if self.context else None)
                if self.dat is None:
                    step.state = "skipped"
                    step.error = "DAT não encontrado (paths.dat_file)."
                    return
                with progress_sink(lambda snap: self._progress(step, snap)):
                    instance.run(dat=self.dat)
            else:
                with progress_sink(lambda snap: self._progress(step, snap)):
                    instance.run()
            step.stats = instance.get_stats() if hasattr(instance, "get_stats") else {}
            self._describe(instance, step)
            logged_error = counter.count > errors_before
            if step.stats.get("error") or logged_error:
                step.state = "error"
                if logged_error:
                    step.error = counter.last
            elif getattr(instance, "stopped_by_cancel", False) is True:
                step.state = "cancelled"  # parou no meio, a pedido (o que terminou fica)
            else:
                step.state = "done"
            metrics = getattr(instance, "last_metrics", None)
            if metrics is not None:
                collector.register(metrics)
        except Exception as exc:  # noqa: BLE001 — o erro vira estado do step
            step.state = "error"
            step.error = disk_full(exc) or f"{type(exc).__name__}: {exc}"
            self.log.error(f"Erro em '{step.label}': {step.error}")
        finally:
            step.finished = time.time()
            self._emit(step)

    def _progress(self, step: StepRun, snap: dict[str, Any]) -> None:
        step.progress = snap
        if self.on_progress is not None:
            self.on_progress(step)

    def _describe(self, instance: Any, step: StepRun) -> None:
        """Nomes legíveis, economia de espaço e relatório por arquivo do step."""
        label = getattr(instance, "stat_label", None)
        step.labels = {k: (label(k) if callable(label) else stat_label(k)) for k in step.stats}
        step.savings = savings_line(step.stats)
        trashed = int(getattr(instance, "trashed_bytes", 0) or 0)
        if step.savings and trashed:
            step.savings += f" · originais guardados ({human_size(trashed)}) até o purge"
        report = getattr(instance, "last_file_report", None)
        if isinstance(report, Path):
            step.file_report = report.name
            self._file_reports.append(report.name)

    def _export(self, collector: Any) -> list[str]:
        """Grava metrics.json (e o relatório de auditoria) em paths.output_reports."""
        if self.context is not None:
            cfg = self.context.app  # o config desta execução, mesmo se recarregaram no meio
        else:
            from emupipeline.core.config import get_config

            cfg = get_config()

        reports_raw = cfg.get("paths", "output_reports")
        if not reports_raw:
            return []
        reports = Path(str(reports_raw))
        written: list[str] = []
        identity = getattr(self.dat, "identity", None)
        if identity:  # qual DAT foi usado (T10)
            collector.meta["dat"] = identity
            if self.audit is not None:
                self.audit.meta["dat"] = identity
        try:
            collector.export_json(reports / "metrics.json")
            written.append("metrics.json")
            if self.mode == ExecutionMode.AUDIT and self.audit is not None:
                self.audit.export_json(reports / "audit_report.json")
                self.audit.export_html(reports / "audit_report.html")
                written += ["audit_report.json", "audit_report.html"]
        except (OSError, ValueError) as exc:  # ValueError: texto que não codifica
            self.log.warning(f"Não foi possível gravar relatórios em {reports}: {exc}")
        return written
