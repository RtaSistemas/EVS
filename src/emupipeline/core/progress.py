"""
Andamento por arquivo, nomes legíveis de resultados e relatório por arquivo.

Três peças usadas pelo BaseProcessor:

- `ProgressTracker`: conta os arquivos terminados de um step. Avisa quem está
  ouvindo (o painel web, via `progress_sink`) no máximo uma vez por segundo, e
  grava uma linha de andamento no log a cada 10% ou a cada minuto (terminal).
- `stat_label()`: "skipped_codec" → "pulados — já estão no codec alvo".
- `FileRecord` + `write_file_report()`: uma linha por arquivo num CSV.

Quem ouve o andamento é definido por contexto (ContextVar), como as threads:

    with progress_sink(lambda snap: seen.append((snap["done"], snap["total"]))):
        step.run()
"""

from __future__ import annotations

import contextlib
import csv
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import PurePath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import logging
    from collections.abc import Callable, Iterator, Mapping
    from pathlib import Path

# Avisos ao painel: no máximo um a cada N segundos (mais o último).
SINK_INTERVAL_S = 1.0
# Linha de andamento no log: a cada 10% ou a cada N segundos, o que vier antes.
LOG_INTERVAL_S = 60.0
# Intervalo mínimo entre duas linhas de andamento no log.
MIN_LOG_GAP_S = 10.0
# Quantos nomes de arquivos "em processamento" o andamento mostra.
MAX_CURRENT = 4

# Estatísticas que guardam bytes, não contagem de arquivos.
SIZE_BEFORE = "bytes_before"
SIZE_AFTER = "bytes_after"
SIZE_KEYS = frozenset({SIZE_BEFORE, SIZE_AFTER})

_sink: ContextVar[Callable[[dict[str, Any]], None] | None] = ContextVar(
    "emupipeline_progress_sink", default=None
)


@contextmanager
def progress_sink(callback: Callable[[dict[str, Any]], None] | None) -> Iterator[None]:
    """Define quem recebe o andamento dos steps executados dentro do `with`."""
    token = _sink.set(callback)
    try:
        yield
    finally:
        _sink.reset(token)


def current_sink() -> Callable[[dict[str, Any]], None] | None:
    """Quem recebe o andamento agora (None se ninguém)."""
    return _sink.get()


# ---------------------------------------------------------------------------
# Nomes legíveis
# ---------------------------------------------------------------------------

STAT_LABELS: dict[str, str] = {
    "error": "errors",
    "skipped_no_space": "not processed (disk full)",
    "skipped_collision": "skipped — a different file has the same destination",
    "dry_run": "simulated (nothing changed)",
    "audit_recorded": "recorded in the audit",
    "not_applicable": "not applicable",
    "processed": "processed",
    "optimized": "optimized",
    "converted": "converted",
    "compressed": "compressed",
    "post_processed": "post-processed",
    "deleted": "deleted",
    "copied": "copied",
    "linked": "linked",
    "created": "made",
    "success": "completed",
    "matched": "found in the DAT",
    "unmatched": "no match in the DAT",
    "no_match": "no match in the DAT",
    "missing": "missing",
    "found": "found",
    "extras": "extras",
    "misc": "others",
    "no_webp": "without WebP",
    "dats_created": "Generated DATs",
    "dat_total": "games in the DAT",
    "blacklisted": "in the blacklist",
    "directories_analyzed": "folders examined",
    "invalid_webp": "kept — it is not possible to decode the WebP",
    "verify_failed": "kept — the output did not pass the check",
    "reverified_bad": "made again — the file at the destination did not pass the check",
    "skipped_better_match": "skipped — a different picture has a better match",
    "skipped_untracked": "skipped — EmuPipeline did not put the file at the destination",
    "fuzzy_reported": "close matches, only reported (images.fuzzy_action)",
    "only_a": "only in folder A",
    "only_b": "only in folder B",
    "common": "in the two folders (same name and contents)",
    "different": "same name, different contents",
    "skipped_nothing_left": "the preset would erase the full picture (not changed)",
    "interrupted": "interrupted (Ctrl+C)",
    "skipped_bad_video": "not complete videos (empty, cut, no picture…)",
    "skipped_bad_picture": "not complete pictures (empty, cut…)",
    "renamed": "same contents, different name",
    "skipped": "skipped",
    "skipped_exists": "skipped — the destination exists",
    "kept_smaller": "not changed — the new file would not be smaller",
    "skipped_animated": "skipped — animation (only the first frame would stay)",
    "skipped_ext": "skipped — the step does not use this extension",
    "skipped_codec": "skipped — already in the target codec",
    "skipped_no_bin": "skipped — a program is missing",
    "skipped_no_exec": "skipped — no program to start",
    "skipped_bad_name": "skipped — the folder name cannot be used",
    SIZE_BEFORE: "size before",
    SIZE_AFTER: "size after",
}


def stat_label(key: str, overrides: Mapping[str, str] | None = None) -> str:
    """Nome legível de uma estatística. Chave desconhecida: '_' vira espaço."""
    if overrides and key in overrides:
        return overrides[key]
    if key in STAT_LABELS:
        return STAT_LABELS[key]
    if key.startswith("skipped_"):
        return "skipped — " + key[len("skipped_") :].replace("_", " ")
    return key.replace("_", " ")


# Resultados "nada a fazer": o arquivo já estava pronto. Contam como pulados (métricas
# e disjuntor), não como processados.
NOTHING_TO_DO = frozenset({"already_done", "up_to_date", "no_profile", "already_converted"})


def is_skip(key: str) -> bool:
    """True para estatísticas de arquivos pulados (inclusive os que já estavam prontos)."""
    return key == "skipped" or key.startswith("skipped_") or key in NOTHING_TO_DO


def human_size(n: float) -> str:
    """1536 → '1.5 KB'. Usa base 1024 e uma casa decimal a partir de KB."""
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"  # pragma: no cover — o laço sempre retorna


def freed_size(path: Path) -> int:
    """
    Bytes que saem do disco quando `path` é trocado por outro arquivo (o "antes" da economia).

    Link simbólico conta 0: o conteúdo é de outro arquivo (ex.: o PNG da caixa de entrada,
    ligado pelo step organize_images), que continua no disco. Seguir o link mostraria uma economia que
    não existe.
    """
    return 0 if path.is_symlink() else path.stat().st_size


def human_duration(seconds: float) -> str:
    """75 → '1 min 15 s'; 3700 → '1 h 1 min'."""
    s = max(0, round(seconds))
    if s < 60:
        return f"{s} s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} min {s} s" if s else f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} h {m} min" if m else f"{h} h"


def size_change(before: int, after: int) -> str:
    """'48.0 MB → 19.0 MB (−60%)'."""
    pct = (after - before) / before * 100 if before else 0.0
    sign = "−" if pct < 0 else "+"
    return f"{human_size(before)} → {human_size(after)} ({sign}{abs(pct):.0f}%)"


def savings_line(stats: Mapping[str, int]) -> str | None:
    """Linha de economia de espaço, ou None se o step não mediu tamanhos."""
    before = stats.get(SIZE_BEFORE, 0)
    after = stats.get(SIZE_AFTER, 0)
    if not before:
        return None
    saved = before - after
    word = "Decrease" if saved >= 0 else "Increase"
    return f"{word}: {human_size(abs(saved))} — {size_change(before, after)}"


# ---------------------------------------------------------------------------
# Registro por arquivo
# ---------------------------------------------------------------------------


@dataclass
class FileRecord:
    """O que aconteceu com um arquivo."""

    path: str
    status: str
    seconds: float = 0.0
    before: int | None = None
    after: int | None = None
    detail: str = ""


def printable(text: str) -> str:
    """
    `text` pronto para um terminal UTF-8 estrito (o único lugar que faz isso).

    Nome que não é UTF-8 (latin-1 de um HD antigo) chega como surrogate (\\udce9) e
    derrubaria o print: os bytes inválidos viram `\\xe9`; o resto fica igual.
    """
    try:
        data = text.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:  # surrogate que não veio de bytes (fora de \\udc80–\\udcff)
        data = text.encode("utf-8", "backslashreplace")
    return data.decode("utf-8", "backslashreplace")


CSV_COLUMNS = [
    "file",
    "result",
    "description",
    "size_before",
    "size_after",
    "change_pct",
    "seconds",
    "detail",
]


def write_file_report(
    path: Path, records: list[FileRecord], labels: Mapping[str, str] | None = None
) -> None:
    """Grava o CSV (escrita atômica): uma linha por arquivo, na ordem em que terminaram."""
    from emupipeline.core.transaction import atomic_write

    # Nome que não é UTF-8 (latin-1 de um HD antigo): os bytes originais vão para o CSV.
    with (
        atomic_write(path) as tmp,
        tmp.open("w", encoding="utf-8", errors="surrogateescape", newline="") as fh,
    ):
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)
        for r in records:
            pct = ""
            if r.before and r.after is not None:
                pct = f"{(r.after - r.before) / r.before * 100:.1f}"
            writer.writerow(
                [
                    r.path,
                    r.status,
                    stat_label(r.status, labels),
                    "" if r.before is None else r.before,
                    "" if r.after is None else r.after,
                    pct,
                    f"{r.seconds:.2f}",
                    r.detail,
                ]
            )


# ---------------------------------------------------------------------------
# Disjuntor (WO-001 T8)
# ---------------------------------------------------------------------------

# Resultados que não são uma tentativa de processar o arquivo (não entram na taxa).
_NOT_ATTEMPTED = frozenset({"dry_run", "audit_recorded", "not_applicable"})


@dataclass(frozen=True)
class BreakerLimits:
    """
    Quando parar um lote em que tudo está falhando.

    Para depois de `max_consecutive_errors` erros seguidos, ou quando os erros
    chegam a `max_error_ratio` dos arquivos tentados (com pelo menos
    `min_errors` erros). Pulados, simulados e auditados não contam como tentados.
    """

    max_consecutive_errors: int = 10
    max_error_ratio: float = 0.20
    min_errors: int = 3
    enabled: bool = True


def _attempted(status: str) -> bool:
    return status not in _NOT_ATTEMPTED and not is_skip(status)


# ---------------------------------------------------------------------------
# Andamento
# ---------------------------------------------------------------------------


class ProgressTracker:
    """
    Andamento de um step que processa uma lista de arquivos.

    Thread-safe. `start()` marca um arquivo como em processamento; `finish()`
    conta o resultado. `tick()` pode ser chamado a qualquer momento (ex.: a
    cada 0.5 s enquanto um arquivo longo roda) para atualizar tempo e ETA.
    """

    def __init__(  # noqa: PLR0913 — opções nomeadas; um objeto de opções não deixaria mais claro
        self,
        step: str,
        total: int,
        *,
        logger: logging.Logger | None = None,
        sink: Callable[[dict[str, Any]], None] | None = None,
        labels: Mapping[str, str] | None = None,
        sink_interval: float = SINK_INTERVAL_S,
        log_interval: float = LOG_INTERVAL_S,
        breaker: BreakerLimits | None = None,
    ) -> None:
        self.step = step
        self.total = total
        self._logger = logger
        self._sink = sink if sink is not None else current_sink()
        self._labels = dict(labels or {})
        self._sink_interval = sink_interval
        self._log_interval = log_interval
        self._lock = threading.Lock()
        self._started = time.monotonic()
        self._done = 0
        self._counts: dict[str, int] = {}
        self._current: dict[str, float] = {}  # nome → início
        self._last_sink = float("-inf")  # o primeiro aviso sai na hora
        self._last_log = self._started
        self._last_log_decile = 0
        self._breaker = breaker
        self._attempted = 0
        self._errors = 0
        self._consecutive = 0
        # Motivo do disparo do disjuntor (None enquanto o lote segue).
        self.tripped: str | None = None

    # ── eventos ────────────────────────────────────────────────────────────

    def start(self, name: str) -> None:
        """Um arquivo começou a ser processado (chamar de novo não muda o início)."""
        with self._lock:
            self._current.setdefault(name, time.monotonic())

    def finish(self, name: str, status: str) -> None:
        """
        Um arquivo terminou com `status`.

        O painel recebe o arquivo antes de o disjuntor ser avaliado: quem fez o
        disjuntor disparar aparece no andamento.
        """
        with self._lock:
            self._current.pop(name, None)
            self._done += 1
            self._counts[status] = self._counts.get(status, 0) + 1
            if _attempted(status):
                self._attempted += 1
                if status == "error":
                    self._errors += 1
                    self._consecutive += 1
                else:
                    self._consecutive = 0
        self.tick(force=self._done >= self.total)
        reason = self._check_breaker(name)
        if reason is not None:
            self.tick(force=True)  # avisa o painel do disparo

    def _check_breaker(self, name: str) -> str | None:
        b = self._breaker
        if b is None or not b.enabled:
            return None
        with self._lock:
            if self.tripped is not None:
                return None
            reason = None
            if self._consecutive >= b.max_consecutive_errors:
                reason = (
                    f"{self._consecutive} errors in sequence (limit {b.max_consecutive_errors})"
                )
            elif (
                self._errors >= b.min_errors
                and self._attempted
                and self._errors / self._attempted >= b.max_error_ratio
            ):
                pct = self._errors * 100 / self._attempted
                reason = (
                    f"{self._errors} errors in {self._attempted} files tried ({pct:.0f}%, "
                    f"limit {b.max_error_ratio * 100:.0f}%)"
                )
            if reason is not None:
                self.tripped = f"{reason}; the last one: {PurePath(name).name}"
            return self.tripped

    @property
    def attempted(self) -> int:
        """Arquivos tentados até agora (pulados, simulados e auditados não contam)."""
        with self._lock:
            return self._attempted

    @property
    def errors(self) -> int:
        """Arquivos com erro até agora."""
        with self._lock:
            return self._errors

    def stop(self, reason: str) -> None:
        """Para o lote por um motivo que não é erro de arquivo (ex.: sem espaço). A 1ª razão vale."""
        with self._lock:
            if self.tripped is None:
                self.tripped = reason

    def close(self) -> None:
        """
        Fim do lote: o painel recebe as contagens finais, mesmo dentro do intervalo.

        Sem isto, o arquivo que termina depois de um Cancelar (ou de um disparo) some do
        último andamento: `finish()` só força o aviso quando todos terminaram.
        """
        self.tick(force=True)

    def tick(self, force: bool = False) -> None:
        """Avisa o painel e escreve no log, se já passou tempo suficiente."""
        now = time.monotonic()
        snap: dict[str, Any] | None = None
        log_line: str | None = None
        with self._lock:
            if self._sink is not None and (force or now - self._last_sink >= self._sink_interval):
                self._last_sink = now
                snap = self._snapshot_locked(now)
            if self._logger is not None and self.total and self._done < self.total:
                decile = self._done * 10 // self.total
                since_last = now - self._last_log
                # A cada 10% (sem repetir em menos de 10 s) ou a cada minuto.
                # Execuções curtas não ganham linhas de andamento.
                if (decile > self._last_log_decile and since_last >= MIN_LOG_GAP_S) or (
                    since_last >= self._log_interval
                ):
                    self._last_log_decile = max(decile, self._last_log_decile)
                    self._last_log = now
                    log_line = self._log_line_locked(now)
        if snap is not None and self._sink is not None:
            # O painel nunca derruba o step.
            with contextlib.suppress(Exception):
                self._sink(snap)
        if log_line is not None and self._logger is not None:
            self._logger.info(log_line)

    # ── leitura ────────────────────────────────────────────────────────────

    def snapshot(self) -> dict[str, Any]:
        """Estado atual (o mesmo dicionário enviado ao painel)."""
        with self._lock:
            return self._snapshot_locked(time.monotonic())

    def _eta_locked(self, now: float) -> float | None:
        if self._done == 0 or self._done >= self.total:
            return None
        elapsed = now - self._started
        return elapsed / self._done * (self.total - self._done)

    def _snapshot_locked(self, now: float) -> dict[str, Any]:
        current = sorted(self._current.items(), key=lambda kv: kv[1])[:MAX_CURRENT]
        eta = self._eta_locked(now)
        return {
            "step": self.step,
            "done": self._done,
            "total": self.total,
            "counts": dict(self._counts),
            "labels": {k: stat_label(k, self._labels) for k in self._counts},
            "current": [PurePath(name).name for name, _ in current],
            "elapsed_s": round(now - self._started, 1),
            "eta_s": None if eta is None else round(eta),
            "tripped": self.tripped,
        }

    def _log_line_locked(self, now: float) -> str:
        pct = self._done * 100 // self.total if self.total else 100
        parts = [f"Progress: {self._done}/{self.total} ({pct}%)"]
        counts = ", ".join(
            f"{v} {stat_label(k, self._labels)}" for k, v in sorted(self._counts.items())
        )
        if counts:
            parts.append(counts)
        eta = self._eta_locked(now)
        if eta is not None:
            parts.append(f"approximately {human_duration(eta)} to go")
        if self._current:
            names = sorted(self._current.items(), key=lambda kv: kv[1])[:MAX_CURRENT]
            parts.append("now: " + ", ".join(PurePath(n).name for n, _ in names))
        return " · ".join(parts)
