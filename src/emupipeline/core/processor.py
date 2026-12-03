"""
BaseProcessor v5 — engine base para todos os steps.

Mudanças em relação à v4:
  - ExecutionMode injetado via construtor (não monkey-patch de classe)
  - AuditReport injetado opcionalmente
  - _executor_type por subclasse (THREAD vs PROCESS)
  - Controle de oversubscription CPU para ferramentas externas
  - dry_run permanece como atalho para DRY_RUN mode
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from concurrent.futures import Executor, ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.logger import setup_logger
from emupipeline.core.metrics import StepMetrics

if TYPE_CHECKING:
    from emupipeline.core.dat_manager import DatMaster


class ExecutorType(Enum):
    THREAD = auto()  # I/O-bound: subprocess, rede, disco
    PROCESS = auto()  # CPU-bound: PIL, numpy — contorna GIL


class BaseProcessor(ABC):
    """
    Engine base para processamento paralelo de arquivos.

    Subclasses implementam `process_file(path) -> str` e declaram
    `_executor_type` adequado ao tipo de tarefa.
    """

    _executor_type: ExecutorType = ExecutorType.THREAD

    def __init__(
        self,
        name: str,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        from emupipeline.core.config import cfg as _cfg

        self.name = name
        self.logger = setup_logger(name)
        self.config = _cfg
        self._mode = mode
        self._audit = audit

        self._stats: dict[str, int] = {}
        self._stats_lock = threading.Lock()
        self._metrics: StepMetrics | None = None
        self._dat: DatMaster | None = None

    # ------------------------------------------------------------------
    # Atalhos de modo
    # ------------------------------------------------------------------

    @property
    def dry_run(self) -> bool:
        return self._mode == ExecutionMode.DRY_RUN

    @dry_run.setter
    def dry_run(self, value: bool) -> None:
        self._mode = ExecutionMode.DRY_RUN if value else ExecutionMode.NORMAL

    @property
    def audit_mode(self) -> bool:
        return self._mode == ExecutionMode.AUDIT

    # ------------------------------------------------------------------
    # Interface de template
    # ------------------------------------------------------------------

    @abstractmethod
    def process_file(self, file_path: Path) -> str:
        """
        Processa um único arquivo. Retorna string de status.
        Valores padrão: "processed" | "skipped" | "error" | "dry_run" | "audit_recorded"
        """
        ...

    def run(self, **kwargs: Any) -> None:
        """Entry point do step — subclasses podem sobrescrever."""
        raise NotImplementedError(f"{self.__class__.__name__} deve implementar run()")

    # ------------------------------------------------------------------
    # Stats thread-safe
    # ------------------------------------------------------------------

    def update_stat(self, key: str, delta: int = 1) -> None:
        with self._stats_lock:
            self._stats[key] = self._stats.get(key, 0) + delta

    def get_stats(self) -> dict[str, int]:
        with self._stats_lock:
            return dict(self._stats)

    @property
    def last_metrics(self) -> StepMetrics | None:
        """Métricas da última execução de run_parallel()."""
        return self._metrics

    # ------------------------------------------------------------------
    # Varredura de diretório
    # ------------------------------------------------------------------

    def scan(
        self,
        directory: str | Path,
        extensions: set[str] | None = None,
        recursive: bool = True,
    ) -> list[Path]:
        directory = Path(directory).resolve()
        if not directory.exists():
            self.logger.error(f"Diretório não existe: {directory}")
            return []

        self.logger.info(f"Escaneando: {directory}")
        files: list[Path] = []
        walk = directory.rglob("*") if recursive else directory.glob("*")
        for p in walk:
            if not p.is_file():
                continue
            if any(part.startswith(".") or part == "__pycache__" for part in p.parts):
                continue
            if extensions is None or p.suffix.lower() in extensions:
                files.append(p)

        self.logger.info(f"Encontrados {len(files)} arquivo(s).")
        return files

    # ------------------------------------------------------------------
    # Runner paralelo com executor configurável
    # ------------------------------------------------------------------

    def _make_executor(self, n: int) -> Executor:
        if self._executor_type == ExecutorType.PROCESS:
            # Limita a cpu_count-1 para não afogar o sistema
            safe = min(n, max(1, (os.cpu_count() or 2) - 1))
            return ProcessPoolExecutor(max_workers=safe)
        return ThreadPoolExecutor(max_workers=n)

    def run_parallel(self, files: list[Path], threads: int | None = None) -> None:
        if not files:
            self.logger.warning("Nenhum arquivo para processar.")
            return

        n_threads = threads or self.threads
        total = len(files)
        self.logger.info(f"Processando {total} arquivo(s) com {n_threads} worker(s).")

        # Inicia métricas
        self._metrics = StepMetrics(step_name=self.name, files_total=total)

        start = time.monotonic()
        done = 0

        with self._make_executor(n_threads) as executor:
            future_map = {executor.submit(self._safe_process, f): f for f in files}
            for future in as_completed(future_map):
                status = future.result()
                self.update_stat(status)
                done += 1
                if done % max(1, total // 20) == 0:
                    pct = done / total * 100
                    self.logger.debug(f"{self.name}: {done}/{total} ({pct:.0f}%)")
        elapsed = time.monotonic() - start

        # Finaliza métricas
        if self._metrics:
            stats = self.get_stats()
            self._metrics.files_processed = stats.get("processed", 0) + stats.get("converted", 0)
            self._metrics.files_skipped = sum(v for k, v in stats.items() if "skip" in k)
            self._metrics.files_error = stats.get("error", 0)
            self._metrics.finish()

        self._log_summary(elapsed)

    def _safe_process(self, file_path: Path) -> str:
        try:
            return self.process_file(file_path)
        except Exception as exc:
            self.logger.error(f"Erro em {file_path.name}: {exc}", exc_info=True)
            return "error"

    def _log_summary(self, elapsed: float) -> None:
        stats = self.get_stats()
        self.logger.info(f"--- {self.name} concluído em {elapsed:.2f}s ---")
        for k, v in sorted(stats.items()):
            self.logger.info(f"  {k:<22}: {v}")

    # ------------------------------------------------------------------
    # Helpers de ExecutionMode — eliminam boilerplate nos steps
    # ------------------------------------------------------------------

    @property
    def threads(self) -> int:
        """Workers desta execução: `--threads` (contexto) ou global.threads do config."""
        from emupipeline.core.context import threads_override

        override = threads_override()
        return int(override or self.config.get("global", "threads", 4))

    @property
    def audit(self) -> AuditReport:
        """AuditReport injetado. Use só depois de `_require_audit()` devolver True."""
        assert self._audit is not None, "AUDIT mode requer AuditReport injetado"
        return self._audit

    @property
    def dat(self) -> DatMaster:
        """DatMaster em uso. Use só depois de `_resolve_dat()` devolver True."""
        assert self._dat is not None, "DatMaster não fornecido"
        return self._dat

    def _require_audit(self) -> bool:
        """Retorna False (com log de erro) se _audit não foi injetado."""
        if self._audit is None:
            self.logger.error("AUDIT mode requer AuditReport injetado no construtor.")
            return False
        return True

    def _audit_record(self, action: str, source: str, **kwargs: Any) -> str:
        """Guard + record + retorno de status em uma chamada.
        Retorna 'audit_recorded' ou 'error'."""
        if not self._require_audit():
            return "error"
        self.audit.record(step=self.name, action=action, source=source, **kwargs)
        return "audit_recorded"

    # ------------------------------------------------------------------
    # Helpers de validação de entrada
    # ------------------------------------------------------------------

    def _resolve_dir(self, path: Any, label: str = "Diretório") -> Path | None:
        """Retorna Path resolvido se existir; loga erro e retorna None caso contrário."""
        if not path:
            self.logger.error(f"{label} não configurado.")
            return None
        p = Path(str(path))
        if not p.exists():
            self.logger.error(f"{label} não encontrado: {p}")
            return None
        return p

    def _resolve_dat(self, dat: DatMaster | None) -> bool:
        """Mescla 'dat' com self._dat; retorna True se disponível, False caso contrário."""
        self._dat = dat or self._dat
        if self._dat is None:
            self.logger.error("DatMaster não fornecido.")
            return False
        return True

    def run_subprocess(
        self,
        cmd: list[str],
        *,
        timeout: int = 3600,
        src_name: str = "",
        dest: Path | None = None,
        stderr_tail: int = 400,
        retries: int = 0,
    ) -> bool:
        """Executa cmd externo com tratamento padronizado de erros e retry opcional.

        retries=0 (padrão): comportamento original sem retry.
        retries=N: tenta até N+1 vezes com back-off exponencial (2^attempt s).
        FileNotFoundError nunca é retentado (binário ausente = falha permanente).
        Retorna True em sucesso; False se todas as tentativas falharem.
        """
        for attempt in range(retries + 1):
            try:
                result = subprocess.run(
                    cmd,
                    timeout=timeout,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                if result.returncode == 0:
                    return True
                self.logger.error(
                    f"Comando falhou (código {result.returncode}) em {src_name}:\n"
                    f"{result.stderr[-stderr_tail:]}"
                )
                if dest and dest.exists():
                    dest.unlink()
            except subprocess.TimeoutExpired:
                self.logger.error(f"Timeout ao processar: {src_name}")
                if dest and dest.exists():
                    dest.unlink()
            except FileNotFoundError as exc:
                self.logger.error(f"Binário não encontrado: {exc}")
                return False  # falha permanente — sem retry

            if attempt < retries:
                wait = 2**attempt
                self.logger.info(
                    f"Tentativa {attempt + 1}/{retries + 1} falhou em {src_name}. "
                    f"Aguardando {wait}s…"
                )
                time.sleep(wait)

        return False

    # ------------------------------------------------------------------
    # Helpers de métricas para WholeRunStep
    # ------------------------------------------------------------------

    def _start_step_metrics(self, files_total: int = 1) -> None:
        """Inicializa StepMetrics para steps que não usam run_parallel()."""
        self._metrics = StepMetrics(step_name=self.name, files_total=files_total)

    def _finish_step_metrics(self) -> None:
        """Finaliza e preenche StepMetrics após run() de um WholeRunStep."""
        if self._metrics is None:
            return
        stats = self.get_stats()
        self._metrics.files_processed = sum(
            v
            for k, v in stats.items()
            if k in ("processed", "compressed", "converted", "success", "dats_created")
        )
        self._metrics.files_skipped = sum(v for k, v in stats.items() if "skip" in k)
        self._metrics.files_error = stats.get("error", 0)
        self._metrics.finish()


class WholeRunStep(BaseProcessor):
    """
    Mixin para steps que operam sobre diretórios completos via run().
    Não participam do pipeline de arquivos individuais.
    """

    def process_file(self, file_path: Path) -> str:
        return "not_applicable"
