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

import contextvars
import itertools
import logging
import os
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from collections import Counter
from concurrent.futures import (
    FIRST_COMPLETED,
    Executor,
    Future,
    ProcessPoolExecutor,
    ThreadPoolExecutor,
    wait,
)
from contextlib import contextmanager
from enum import Enum, auto
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from emupipeline.core import done, hashing, space
from emupipeline.core.exec import run as run_program
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.limits import exceeded
from emupipeline.core.logger import setup_logger
from emupipeline.core.metrics import StepMetrics
from emupipeline.core.paths import walk_files
from emupipeline.core.progress import (
    NOTHING_TO_DO,
    SIZE_AFTER,
    SIZE_BEFORE,
    SIZE_KEYS,
    BreakerLimits,
    FileRecord,
    ProgressTracker,
    human_duration,
    human_size,
    is_skip,
    savings_line,
    stat_label,
    write_file_report,
)
from emupipeline.core.transaction import atomic_write, remove_stale_partials
from emupipeline.core.trash import RUN_PARENTS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from emupipeline.core.dat_manager import DatMaster
    from emupipeline.core.run_context import RunContext


# Detalhes do arquivo em processamento nesta thread (ou processo). `note()` grava
# aqui; `_safe_process()` devolve junto com o resultado. Funciona também com
# ProcessPoolExecutor, porque cada worker tem a sua cópia.
_file_note = threading.local()

# Resultados que não contam como arquivo processado nas métricas.
_NOT_PROCESSED = frozenset({"error", "dry_run", "audit_recorded", "not_applicable"})
# Pulados porque o resultado que o step daria já existe: não é motivo de aviso.
_ALREADY_FINE = NOTHING_TO_DO | {"skipped_exists", "skipped_codec"}
_MAX_FOLDERS = 10  # pastas não lidas citadas no resumo
_MAX_NAMES = 15  # nomes citados no resumo (o relatório tem todos)
# Resultado interno de run_parallel: o arquivo nem começou (cancelamento); não é contado.
# Arquivos na fila do executor por worker: nenhum worker espera, e a fila fica curta.
_QUEUE_PER_WORKER = 4
_NOT_STARTED = "_not_started"


def _kind_order(item: tuple[str, int]) -> tuple[bool, str]:
    """Extensões em ordem; "sem extensão" por último."""
    return not item[0].startswith("."), item[0]


@contextmanager
def _drops_the_queue(executor: Executor) -> Iterator[None]:
    """Ctrl+C: espera só os arquivos em andamento; os que estão na fila nem começam."""
    try:
        yield
    except KeyboardInterrupt:
        executor.shutdown(wait=False, cancel_futures=True)
        raise


class ExecutorType(Enum):
    THREAD = auto()  # I/O-bound: subprocess, rede, disco
    PROCESS = auto()  # CPU-bound em Python puro — contorna o GIL


class BaseProcessor(ABC):
    """
    Engine base para processamento paralelo de arquivos.

    Subclasses implementam `process_file(path) -> str` e declaram
    `_executor_type` adequado ao tipo de tarefa.
    """

    _executor_type: ExecutorType = ExecutorType.THREAD
    # Nomes legíveis próprios do step (ex.: {"skipped_codec": "pulados — já em H.265"}).
    # Os gerais ficam em core.progress.STAT_LABELS. Cada instância copia para
    # `self.stat_labels`, que o step pode completar no __init__.
    default_stat_labels: ClassVar[dict[str, str]] = {}
    # Resultado pulado → por que e qual opção muda isso (vai no resumo do log).
    default_skip_hints: ClassVar[dict[str, str]] = {}

    def __init__(
        self,
        name: str,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        from emupipeline.core.config import get_config
        from emupipeline.core.run_context import active_context

        # Config da execução (RunContext ativo, criado pelo Pipeline); fora de uma
        # execução, o config do processo. Nunca muda no meio da execução (T13b).
        context = active_context()
        self.name = name
        self.logger = setup_logger(name)
        self.config = context.app if context is not None else get_config()
        self._mode = mode
        self._audit = audit

        self._stats: dict[str, int] = {}
        self._stats_lock = threading.Lock()
        self._metrics: StepMetrics | None = None
        self._dat: DatMaster | None = None
        self.stat_labels: dict[str, str] = dict(type(self).default_stat_labels)
        self.skip_hints: dict[str, str] = dict(type(self).default_skip_hints)
        # O que a varredura viu e não leu (formatos, pastas): sai no resumo.
        self.notes: list[str] = []
        self._context: RunContext | None = context
        # Bytes que este step guardou na pasta de originais (o espaço ainda está ocupado).
        self.trashed_bytes = 0
        # Motivo, se o disjuntor parou o último lote (WO-001 T8).
        self.aborted_by_breaker: str | None = None
        # Motivo, se faltou espaço e o lote parou (relatório de falhas, item 3).
        self.aborted_no_space: str | None = None
        # True se um cancelamento (painel) parou o último lote antes do fim.
        self.stopped_by_cancel = False
        self._tracker: ProgressTracker | None = None
        self._records: list[FileRecord] = []
        self._records_lock = threading.Lock()
        self._files_started = 0.0
        # CSV com uma linha por arquivo da última execução (None se não houve).
        self.last_file_report: Path | None = None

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

    def reset_stats(self) -> None:
        """Zera os contadores (para um step que pode rodar mais de uma vez)."""
        with self._stats_lock:
            self._stats.clear()

    def get_stats(self) -> dict[str, int]:
        with self._stats_lock:
            return dict(self._stats)

    # ------------------------------------------------------------------
    # Contexto da execução (WO-001 T13a)
    # ------------------------------------------------------------------

    def bind_context(self, context: RunContext) -> None:
        """Liga o step ao contexto da execução (chamado pelo Pipeline)."""
        self._context = context

    @property
    def context(self) -> RunContext:
        """Contexto da execução; fora do Pipeline, um contexto do config atual."""
        if self._context is None:
            from emupipeline.core.run_context import RunContext

            self._context = RunContext.from_current_config()
        return self._context

    def discard(
        self,
        path: Path,
        reason: str,
        *,
        replaced_by: Path | None = None,
        written: Path | None = None,
    ) -> Path | None:
        """
        Descarta um arquivo do usuário: vai para a pasta de originais (WO-001 T2, WO-004).

        Único jeito de um step apagar ou substituir um arquivo do usuário.
        Arquivos temporários criados pelo próprio step não passam por aqui.
        `replaced_by`: a saída com outro nome que tomou o lugar; `written`: o temporário
        que toma o lugar com o mesmo nome (ver `Trash.discard`).
        """
        size = Path(path).lstat().st_size
        held = self.context.trash.discard(
            path, step=self.name, reason=reason, replaced_by=replaced_by, written=written
        )
        if held is not None:
            with self._stats_lock:
                self.trashed_bytes += size
        return held

    # ------------------------------------------------------------------
    # Trabalho no lugar (EVS-WO-005): uma pasta por mídia
    # ------------------------------------------------------------------

    def replace_in_place(
        self,
        src: Path,
        dest: Path,
        write: Callable[[Path], object],
        *,
        reason: str,
        done_key: str | None = None,
    ) -> None:
        """
        Grava `dest` por `write(tmp)` e guarda o anterior na pasta de originais.

        `dest` pode ser o próprio `src` ou ele com outra extensão (sf2.png →
        sf2.webp); nesse caso `src` também é guardado. Se `write` levantar, nada
        muda. Conferir a saída (decodificar) é dentro de `write`.

        Registro do que já foi feito (core.done), antes de a saída tomar o lugar:
        o conteúdo novo herda os registros do anterior (o upscale não amplia de
        novo uma imagem só porque um preset a mudou) e, com `done_key`, vira um
        resultado deste step. Um kill entre gravar e registrar fazia a próxima
        execução processar a saída de novo (2× virava 4×); agora, ou o registro
        falha e nada muda, ou o arquivo antigo continua no lugar (e é refeito).

        Antes de gravar, confere o espaço (`core.space`): o anterior fica guardado ao
        lado, então o novo arquivo é espaço a mais. Sem espaço (com a reserva), levanta
        `NotEnoughSpace` e o lote para.
        """
        need = int(src.stat().st_size * self.space_factor(src))
        base = Path(self.config.base_dir)
        parent = done.tracked_sha256(base, src)
        # Linhagem só quando o conteúdo anterior tem registros: hashear a saída custa
        # uma leitura inteira (um vídeo de GBs no optimize, que não usa core.done).
        if parent is not None and not done.has_records(base, parent):
            parent = None
        try:
            # Reservado enquanto grava: os outros arquivos do lote descontam (core.space).
            # O anterior sai com a identidade da saída nova (tamanho e data do temporário,
            # que o rename mantém): restaurar reconhece a saída intocada da execução.
            with (
                atomic_write(
                    dest,
                    discard_existing=lambda old: self.discard(old, reason=reason, written=tmp),
                ) as tmp,
                space.reserve(dest.parent, need, writing=tmp),
            ):
                write(tmp)
                if parent is not None:
                    done.inherit(base, parent, tmp)
                if done_key is not None:
                    done.mark_done(base, self._step_id(), tmp, done_key)
        except space.NotEnoughSpace as exc:
            self._stop_for_space(str(exc))
            raise
        if dest != src and (src.exists() or src.is_symlink()):
            # Restaurar precisa saber que `dest` tomou o lugar (senão ficam os dois).
            self.discard(src, reason=reason, replaced_by=dest)

    def space_factor(self, src: Path) -> float:
        """Quantas vezes o tamanho de `src` o resultado pode ocupar (estimativa conservadora)."""
        return 1.0

    def _stop_for_space(self, reason: str) -> None:
        """Faltou espaço: o primeiro motivo vale e o lote não começa mais nenhum arquivo."""
        with self._stats_lock:
            if self.aborted_no_space is None:
                self.aborted_no_space = reason
        if self._tracker is not None:
            self._tracker.stop(reason)

    def remove_leftovers(self, files: list[Path], *, dests: Iterable[Path] = ()) -> None:
        """
        Apaga, nas pastas de `files`, os restos ocultos de uma execução morta (kill, queda).

        Só na execução real, só nomes deste programa e com mais de 1 h. `dests`: as saídas
        do step, para achar também os restos com o nome da versão anterior.
        """
        if self._mode != ExecutionMode.NORMAL:
            return
        outs = list(dests)
        folders = sorted({f.parent for f in files})
        if n := sum(remove_stale_partials(d, legacy_dests=outs) for d in folders):
            self.logger.info(f"{n} temporário(s) antigo(s) de execuções interrompidas removido(s).")

    def announce_space(self, files: list[Path]) -> None:
        """
        Na simulação e na auditoria: quanto a execução real grava e quanto há livre.

        É um teto: o que um step já fez antes (core.done) não será gravado de novo.
        """
        if self._mode == ExecutionMode.NORMAL:
            return
        for need, where in space.estimate(files, self.space_factor).values():
            free = space.free_bytes(where)
            line = (
                f"Espaço: a execução real grava até {human_size(need)} em {where} "
                f"({human_size(free)} livres; o que já foi feito antes não conta)"
            )
            if free - need < space.RESERVE:
                self.logger.warning(
                    f"{line}. Pode parar por falta de espaço (reserva de "
                    f"{human_size(space.RESERVE)}): apague originais antigos "
                    "(emupipeline trash purge) ou libere espaço."
                )
            else:
                self.logger.info(line)

    def require_tools(self) -> bool:
        """
        As ferramentas sem as quais o step não funciona (`needed_by` no manifesto) existem?

        D13: chamado no início do `run()`, em todo modo e antes de qualquer arquivo.
        Faltou uma: uma linha ERROR com a instrução de instalação (o step termina com
        erro) e False; nunca uma tentativa por arquivo até o disjuntor.
        """
        from emupipeline.tools.locate import missing_tool
        from emupipeline.tools.manifest import TOOLS

        step_id = self._step_id()
        problems = [msg for t in TOOLS if step_id in t.needed_by if (msg := missing_tool(t.id))]
        for msg in problems:
            self.logger.error(msg)
        return not problems

    @property
    def cancelled(self) -> bool:
        """
        A execução pediu para parar (botão Cancelar do painel)?

        Laços próprios (`begin_files`/`record_file`) conferem entre um arquivo e outro;
        `run_parallel` já confere. Num processo filho é sempre False (quem cancela é o pai).
        """
        context = self._context
        return context is not None and context.cancel.is_set()

    def _step_id(self) -> str:
        meta = getattr(type(self), "meta", None)
        return getattr(meta, "id", None) or self.name.lower()

    def already_done(self, path: Path, key: str | None = None) -> bool:
        """`path` já é um resultado deste step com estas configurações (sem `key`: com qualquer)?"""
        return done.is_done(Path(self.config.base_dir), self._step_id(), path, key)

    def mark_done(self, path: Path, key: str) -> None:
        """Registra `path` como resultado deste step (a próxima execução pula)."""
        done.mark_done(Path(self.config.base_dir), self._step_id(), path, key)

    # ------------------------------------------------------------------
    # Envio para processos filhos (ExecutorType.PROCESS)
    # ------------------------------------------------------------------

    # Atributos que não atravessam processos: locks, andamento, contexto (com a
    # pasta de originais) e a auditoria. São refeitos no processo filho; o contexto,
    # com o mesmo run_id e config (`_CONTEXT_SEED`).
    _NOT_PICKLED = ("_stats_lock", "_records_lock", "_tracker", "_context", "_audit")
    _CONTEXT_SEED = "_context_seed"

    def __getstate__(self) -> dict[str, Any]:
        """Estado enviado ao processo filho, sem os objetos que não serializam."""
        state = self.__dict__.copy()
        for key in self._NOT_PICKLED:
            state.pop(key, None)
        context = self._context
        if context is not None:
            # Sem isto, cada arquivo do filho criava uma execução nova (outro run_id e o
            # config lido de novo): `trash restore <run_id>` não achava os originais.
            state[self._CONTEXT_SEED] = (
                context.run_id,
                context.app,
                context.base_dir,
            )
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        """Refaz no processo filho o que __getstate__ deixou de fora."""
        seed = state.pop(self._CONTEXT_SEED, None)
        self.__dict__.update(state)
        self._stats_lock = threading.Lock()
        self._records_lock = threading.Lock()
        self._tracker = None
        self._context = None if seed is None else _rebuild_context(*seed)
        self._audit = None

    def stat_label(self, key: str) -> str:
        """Nome legível de uma estatística deste step."""
        return stat_label(key, self.stat_labels)

    @property
    def last_metrics(self) -> StepMetrics | None:
        """Métricas da última execução de run_parallel()."""
        return self._metrics

    # ------------------------------------------------------------------
    # Varredura de diretório
    # ------------------------------------------------------------------

    def walk(
        self,
        directory: Path,
        *,
        recursive: bool = True,
        include_links: bool = False,
        on_skip: Callable[[Path], None] | None = None,
    ) -> Iterator[Path]:
        """
        Arquivos de uma pasta do usuário, conforme scan.recursive e scan.max_depth.

        `include_links` e `on_skip` (as pastas em que a varredura não entra): ver `walk_files`.
        """
        cfg = self.config.get("scan")
        return walk_files(
            Path(directory),
            recursive=recursive and bool(getattr(cfg, "recursive", True)),
            max_depth=getattr(cfg, "max_depth", None),
            include_links=include_links,
            on_skip=on_skip,
        )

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
        ignored: Counter[str] = Counter()
        folders: list[Path] = []
        broken: list[str] = []
        for p in self.walk(
            directory, recursive=recursive, include_links=True, on_skip=folders.append
        ):
            if p.is_symlink() and not p.is_file():
                if not p.exists():
                    broken.append(p.name)
            elif extensions is None or p.suffix.lower() in extensions:
                files.append(p)
            else:
                ignored[p.suffix.lower() or "sem extensão"] += 1

        self.logger.info(f"Encontrados {len(files)} arquivo(s).")
        self._note_ignored(directory, ignored, folders)
        self._note_names("Links quebrados, não lidos", broken)
        if not files:  # sem arquivos não há resumo: diz já
            self._log_notes(logging.WARNING)
        return files

    def _note_ignored(self, root: Path, ignored: Counter[str], folders: list[Path]) -> None:
        """Guarda para o resumo os formatos e as pastas que a varredura deixou de fora."""
        if ignored:
            kinds = ", ".join(f"{n} {ext}" for ext, n in sorted(ignored.items(), key=_kind_order))
            self.notes.append(f"Não lidos por este step: {kinds}")
        told = []
        for folder in folders:
            if folder.name in RUN_PARENTS:  # originais guardados: não são da biblioteca
                continue
            if folder.name.startswith("."):
                why = "oculta"
            elif folder.is_symlink():
                why = "link"
            elif not os.access(folder, os.R_OK | os.X_OK):
                why = "sem permissão de leitura"
            else:
                why = "abaixo de scan.max_depth"
            told.append(f"{folder.relative_to(root)} ({why})")
        if told:
            more = f" e mais {len(told) - _MAX_FOLDERS}" if len(told) > _MAX_FOLDERS else ""
            self.notes.append(f"Pastas não lidas: {', '.join(sorted(told)[:_MAX_FOLDERS])}{more}")

    def _note_names(self, what: str, names: list[str]) -> None:
        """Guarda para o resumo os primeiros nomes de uma lista (vazia: nada)."""
        if names:
            more = f" e mais {len(names) - _MAX_NAMES}" if len(names) > _MAX_NAMES else ""
            self.notes.append(f"{what}: {'; '.join(names[:_MAX_NAMES])}{more}")

    def _log_notes(self, level: int = logging.INFO) -> None:
        for note in self.notes:
            self.logger.log(level, note)
        self.notes.clear()

    def unique_outputs(self, files: list[Path], dest_of: Callable[[Path], Path]) -> list[Path]:
        """
        Tira da lista quem grava no mesmo destino que outro (sf2.png e sf2.jpg → sf2.webp).

        Fica o arquivo que já é o próprio destino; senão, o primeiro. Os outros são pulados
        com um aviso (renomeie um deles): em paralelo, um sobrescreveria o outro.
        """
        groups: dict[Path, list[Path]] = {}
        for path in files:
            groups.setdefault(dest_of(path), []).append(path)
        skipped: set[Path] = set()
        for dest, group in groups.items():
            chosen = dest if dest in group else group[0]
            for other in group:
                if other != chosen:
                    skipped.add(other)
                    self.logger.warning(
                        f"{other.name}: {chosen.name} também vira {dest.name}; pulei este "
                        "(renomeie um dos dois)."
                    )
                    self.update_stat("skipped_collision")
        return [p for p in files if p not in skipped]

    # ------------------------------------------------------------------
    # Runner paralelo com executor configurável
    # ------------------------------------------------------------------

    def _make_executor(self, n: int) -> Executor:
        # Simular e auditar não gastam CPU, e a auditoria precisa ficar neste
        # processo (um processo filho grava num AuditReport que ninguém lê).
        if self._executor_type == ExecutorType.PROCESS and self._mode == ExecutionMode.NORMAL:
            # Limita a cpu_count-1 para não afogar o sistema
            safe = min(n, max(1, (os.cpu_count() or 2) - 1))
            return ProcessPoolExecutor(max_workers=safe)
        return ThreadPoolExecutor(max_workers=n)

    def run_parallel(self, files: list[Path], threads: int | None = None) -> None:
        """
        Processa `files` com `process_file()` em paralelo.

        Publica o andamento (painel e log), conta os resultados, soma tamanhos
        informados por `note()` e grava o relatório por arquivo.
        """
        if not files:
            self.logger.warning("Nenhum arquivo para processar.")
            return

        n_threads = threads or self.threads
        total = len(files)
        self.logger.info(f"Processando {total} arquivo(s) com {n_threads} worker(s).")
        self._metrics = StepMetrics(step_name=self.name, files_total=total)
        tracker = self.begin_files(total)

        with self._make_executor(n_threads) as executor, _drops_the_queue(executor):
            future_map: dict[Future[tuple[str, float, dict[str, Any]]], Path] = {}
            queue = iter(files)
            pending: set[Future[tuple[str, float, dict[str, Any]]]] = set()
            while True:
                # Poucos na fila por vez: esperar por todos revisitaria a lista inteira a
                # cada arquivo (10 mil arquivos: 50 milhões de visitas).
                if tracker.tripped is None and not self.cancelled:
                    room = _QUEUE_PER_WORKER * n_threads - len(pending)
                    new = {self._submit(executor, f): f for f in itertools.islice(queue, room)}
                    future_map |= new
                    pending |= new.keys()
                if not pending:
                    break
                done, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
                for fut in pending:
                    if fut.running():
                        tracker.start(str(future_map[fut]))
                for fut in done:
                    self._finish_future(future_map.pop(fut), fut)
                if tracker.tripped is not None or self.cancelled:
                    # Disjuntor ou cancelamento: os que não começaram são cancelados; os
                    # que estão rodando terminam e são contados normalmente.
                    for fut in pending:
                        fut.cancel()
                    pending = {f for f in pending if not f.cancelled()}
                tracker.tick()

        self.end_files()

    def _finish_future(
        self, file_path: Path, future: Future[tuple[str, float, dict[str, Any]]]
    ) -> None:
        """Conta o resultado de uma tarefa (a que nem começou fica fora das contagens)."""
        if future.cancelled():
            return
        status, seconds, info = future.result()
        if status != _NOT_STARTED:
            self._finish_file(file_path, status, seconds, info)

    def _submit(
        self, executor: Executor, file_path: Path
    ) -> Future[tuple[str, float, dict[str, Any]]]:
        """
        Põe um arquivo na fila do executor.

        Threads não herdam ContextVars: cada tarefa roda numa cópia do contexto de quem
        chamou (a execução ativa: config, run_id). Num processo filho o contexto vem pelo
        pickle do step (__setstate__).
        """
        if isinstance(executor, ThreadPoolExecutor):
            return executor.submit(contextvars.copy_context().run, self._safe_process, file_path)
        return executor.submit(self._safe_process, file_path)

    def _safe_process(self, file_path: Path) -> tuple[str, float, dict[str, Any]]:
        """Roda `process_file` e devolve (resultado, segundos, detalhes de `note()`)."""
        _file_note.info = {}
        start = time.monotonic()
        if self.cancelled:
            # Pediram para parar depois que este foi enfileirado: nem começa.
            _file_note.info = None
            return _NOT_STARTED, 0.0, {}
        if self.aborted_no_space is not None:
            # Já faltou espaço neste lote: o que ainda não começou nem tenta (sem ruído no log).
            _file_note.info = None
            return "skipped_no_space", 0.0, {}
        try:
            # Um arquivo por vez nesta thread: o mesmo conteúdo é hasheado uma vez só
            # (já feito?, triagem, pasta de originais).
            with hashing.remember():
                status = self.process_file(file_path)
        except Exception as exc:
            full = space.disk_full(exc)
            if full:  # o próximo falharia igual: o lote para
                self._stop_for_space(full)
            self.logger.error(f"Erro em {file_path.name}: {full or exc}", exc_info=not full)
            _file_note.info.setdefault("detail", f"{type(exc).__name__}: {exc}")
            status = "error"
        info: dict[str, Any] = _file_note.info
        _file_note.info = None
        return status, time.monotonic() - start, info

    # ------------------------------------------------------------------
    # Andamento e relatório por arquivo
    # ------------------------------------------------------------------

    def note(
        self, *, before: int | None = None, after: int | None = None, detail: str | None = None
    ) -> None:
        """
        Detalhes do arquivo em processamento (chamar dentro de `process_file`).

        `before`/`after` são tamanhos em bytes: entram na economia de espaço e no
        relatório. `detail` é um texto curto para o relatório (ex.: codec).
        """
        info = getattr(_file_note, "info", None)
        if info is None:
            return
        if before is not None:
            info["before"] = before
        if after is not None:
            info["after"] = after
        if detail is not None:
            info["detail"] = detail

    def begin_files(self, total: int) -> ProgressTracker:
        """Começa a contar arquivos (steps com laço próprio chamam isto e `record_file`)."""
        with self._records_lock:
            self._records = []
        self.last_file_report = None
        self.aborted_no_space = None
        self.stopped_by_cancel = False
        self._files_started = time.monotonic()
        self._tracker = ProgressTracker(
            self.name,
            total,
            logger=self.logger,
            labels=self.stat_labels,
            breaker=self._breaker_limits(),
        )
        self.aborted_by_breaker = None
        return self._tracker

    def _breaker_limits(self) -> BreakerLimits:
        """safety.breaker do config da execução, com o ajuste deste step (pelo id)."""
        safety = getattr(self.context.config, "safety", None)
        cfg = getattr(safety, "breaker", None)
        if cfg is None:
            return BreakerLimits()
        values = {
            "enabled": cfg.enabled,
            "max_consecutive_errors": cfg.max_consecutive_errors,
            "max_error_ratio": cfg.max_error_ratio,
            "min_errors": cfg.min_errors,
        }
        meta = getattr(type(self), "meta", None)
        override = cfg.steps.get(getattr(meta, "id", ""))
        if override is not None:
            values.update(override.model_dump(exclude_none=True))
        return BreakerLimits(**values)

    @property
    def breaker_tripped(self) -> bool:
        """True se o disjuntor parou o lote atual."""
        return self._tracker is not None and self._tracker.tripped is not None

    def record_file(
        self,
        path: Path,
        status: str,
        *,
        seconds: float = 0.0,
        before: int | None = None,
        after: int | None = None,
        detail: str = "",
    ) -> None:
        """Registra o resultado de um arquivo (para steps com laço próprio)."""
        info: dict[str, Any] = {"detail": detail}
        if before is not None:
            info["before"] = before
        if after is not None:
            info["after"] = after
        self._finish_file(path, status, seconds, info)

    def _finish_file(self, path: Path, status: str, seconds: float, info: dict[str, Any]) -> None:
        self.update_stat(status)
        before, after = info.get("before"), info.get("after")
        if before is not None and after is not None:
            self.update_stat(SIZE_BEFORE, int(before))
            self.update_stat(SIZE_AFTER, int(after))
        record = FileRecord(
            path=str(path),
            status=status,
            seconds=seconds,
            before=before,
            after=after,
            detail=str(info.get("detail") or ""),
        )
        with self._records_lock:
            self._records.append(record)
        if self._tracker is not None:
            self._tracker.finish(str(path), status)

    def end_files(self) -> None:
        """Fecha a contagem: métricas, resumo no log e relatório por arquivo."""
        elapsed = time.monotonic() - self._files_started
        if self._tracker is not None:
            self._tracker.close()  # o painel fica com as contagens do resumo
        tripped = self._tracker.tripped if self._tracker is not None else None
        if tripped is not None:
            done = self._tracker.snapshot()["done"] if self._tracker is not None else 0
            left = (self._tracker.total if self._tracker is not None else 0) - done
            if self.aborted_no_space is not None:
                self.logger.error(
                    f"Parou por falta de espaço: {tripped}. {left} arquivo(s) não foram "
                    "processados. Apague originais antigos (emupipeline trash purge) ou "
                    "libere espaço e rode de novo."
                )
                if self._metrics is not None:
                    self._metrics.extra["aborted_no_space"] = True
            else:
                self.aborted_by_breaker = tripped
                # Contagens do fim: os que estavam em andamento no disparo terminam depois.
                tracker = self._tracker
                errors = tracker.errors if tracker is not None else 0
                attempted = tracker.attempted if tracker is not None else 0
                not_started = (
                    f"{left} arquivo(s) não começaram"
                    if left
                    else "nenhum arquivo ficou sem começar"
                )
                self.logger.error(
                    f"aborted_by_breaker: parou depois de {tripped}. No fim: {errors} erro(s) em "
                    f"{attempted} arquivo(s) tentados; {not_started} (ajuste em safety.breaker)."
                )
                if self._metrics is not None:
                    self._metrics.extra["aborted_by_breaker"] = True
        elif self.cancelled and self._tracker is not None:
            done = self._tracker.snapshot()["done"]
            left = self._tracker.total - done
            if left > 0:
                self.stopped_by_cancel = True
                self.logger.warning(
                    f"Cancelado: {done} de {self._tracker.total} arquivo(s) terminaram; "
                    f"{left} arquivo(s) não começaram (os prontos ficam como estão)."
                )
                if self._metrics is not None:
                    self._metrics.extra["cancelled"] = True
        stats = self.get_stats()
        if self._metrics:
            with self._records_lock:
                statuses = [r.status for r in self._records]
            # Processados: pelo resultado de cada arquivo, não pelas estatísticas (onde
            # um step também conta classes, como a triagem: small, blurry…).
            self._metrics.files_processed = sum(
                1 for st in statuses if st not in _NOT_PROCESSED and not is_skip(st)
            )
            self._metrics.files_skipped = sum(v for k, v in stats.items() if is_skip(k))
            self._metrics.files_error = stats.get("error", 0)
            self._metrics.bytes_in = stats.get(SIZE_BEFORE, 0)
            self._metrics.bytes_out = stats.get(SIZE_AFTER, 0)
            self._metrics.finish()
        self._write_file_report()
        self._log_summary(elapsed)
        self._tracker = None

    def _write_file_report(self) -> None:
        """Grava <step>-<data>.csv em paths.output_reports (só no modo NORMAL)."""
        with self._records_lock:
            records = list(self._records)
        # Simular e auditar não gravam nada além dos relatórios próprios deles.
        if not records or self._mode != ExecutionMode.NORMAL:
            return
        reports_raw = self.config.get("paths", "output_reports")
        if not reports_raw:
            return
        step_id = self._step_id()
        path = Path(str(reports_raw)) / f"{step_id}-{time.strftime('%Y%m%d-%H%M%S')}.csv"
        try:
            write_file_report(path, records, self.stat_labels)
            self.last_file_report = path
        except OSError as exc:
            self.logger.warning(f"Não foi possível gravar o relatório {path}: {exc}")

    def _log_skips(self, stats: dict[str, int]) -> None:
        """Por que arquivos foram pulados e o que muda isso; avisa se nada foi feito."""
        for key in sorted(k for k in stats if is_skip(k) and k in self.skip_hints):
            self.logger.info(f"  → {stats[key]} {self.stat_label(key)}: {self.skip_hints[key]}")
        with self._records_lock:
            statuses = {r.status for r in self._records}
            total = len(self._records)
        if not statuses or not all(map(is_skip, statuses)):
            return
        if statuses <= _ALREADY_FINE:
            self.logger.info(f"Nada a fazer: os {total} arquivo(s) já estavam prontos.")
        elif "skipped_no_space" not in statuses:  # a falta de espaço já foi dita como erro
            self.logger.warning(
                f"Nada foi feito: os {total} arquivo(s) foram pulados (motivos acima)."
            )

    def _log_summary(self, elapsed: float) -> None:
        stats = self.get_stats()
        self.logger.info(f"--- {self.name} concluído em {human_duration(elapsed)} ---")
        rows = [(self.stat_label(k), v) for k, v in sorted(stats.items()) if k not in SIZE_KEYS]
        width = max((len(label) for label, _ in rows), default=0)
        for label, v in rows:
            self.logger.info(f"  {label:<{width}} : {v}")
        self._log_skips(stats)
        self._log_notes()
        saved = savings_line(stats)
        if saved:
            self.logger.info(f"  {saved}")
        if self.trashed_bytes:
            self.logger.info(
                f"  Originais guardados em .emupipeline-original: "
                f"{human_size(self.trashed_bytes)}. O espaço só volta com emupipeline trash purge."
            )
        if self.last_file_report is not None:
            self.logger.info(f"  Relatório por arquivo: {self.last_file_report}")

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
        if self._audit is None:
            raise RuntimeError("AUDIT mode requer AuditReport injetado")
        return self._audit

    @property
    def dat(self) -> DatMaster:
        """DatMaster em uso. Use só depois de `_resolve_dat()` devolver True."""
        if self._dat is None:
            raise RuntimeError("DatMaster não fornecido")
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

    def run_subprocess(  # noqa: PLR0913 — opções nomeadas; um objeto de opções não deixaria mais claro
        self,
        cmd: list[str],
        *,
        timeout: float | None = 3600,
        limit_key: str = "",
        src_name: str = "",
        dest: Path | None = None,
        stderr_tail: int = 400,
        retries: int = 0,
    ) -> bool:
        """Executa cmd externo com tratamento padronizado de erros e retry opcional.

        retries=0 (padrão): comportamento original sem retry.
        retries=N: tenta até N+1 vezes com back-off exponencial (2^attempt s).
        `limit_key`: o campo do config que define `timeout` (vai na mensagem).
        FileNotFoundError nunca é retentado (binário ausente = falha permanente).
        Retorna True em sucesso; False se todas as tentativas falharem.
        """
        for attempt in range(retries + 1):
            try:
                result = run_program(cmd, timeout=timeout)
                if result.returncode == 0:
                    return True
                # Há programa que escreve o erro na saída normal (igir).
                reason = result.stderr if result.stderr.strip() else result.stdout or ""
                self.logger.error(
                    f"Comando falhou (código {result.returncode}) em {src_name}:\n"
                    f"{reason.rstrip()[-stderr_tail:]}"
                )
                if dest and dest.exists():
                    dest.unlink()
            except subprocess.TimeoutExpired:
                self.logger.error(
                    f"{src_name}: {exceeded(round((timeout or 0) / 60), limit_key)}"
                    if limit_key
                    else f"Timeout ao processar: {src_name}"
                )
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


def _rebuild_context(run_id: str, app: Any, base_dir: Path) -> RunContext:
    """O mesmo contexto da execução, num processo filho (ExecutorType.PROCESS)."""
    from emupipeline.core.run_context import RunContext
    from emupipeline.core.trash import Trash

    return RunContext(
        run_id=run_id,
        config=app.schema,
        base_dir=base_dir,
        trash=Trash(base_dir, run_id),
        app=app,
    )


class WholeRunStep(BaseProcessor):
    """
    Mixin para steps que operam sobre diretórios completos via run().
    Não participam do pipeline de arquivos individuais.
    """

    def process_file(self, file_path: Path) -> str:
        return "not_applicable"
