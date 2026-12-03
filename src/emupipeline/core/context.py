"""
Contexto de uma execução.

Valores que valem só para uma execução (ex.: `--threads 12`) ficam aqui, num
ContextVar, em vez de alterar o config global. Duas execuções no mesmo processo
(painel web e terminal, ou testes) não interferem uma na outra.

    with run_overrides(threads=12):
        step.run()          # BaseProcessor.threads devolve 12

O valor vale na thread (ou tarefa) que entrou no `with`. Os workers internos de
`run_parallel()` não leem este valor; quem lê é o step, ao montar o pool.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

_threads: ContextVar[int | None] = ContextVar("emupipeline_threads", default=None)


def threads_override() -> int | None:
    """Número de threads pedido para a execução atual, ou None (usar o config)."""
    return _threads.get()


@contextmanager
def run_overrides(*, threads: int | None = None) -> Iterator[None]:
    """Aplica valores só para esta execução e os desfaz no fim."""
    token = _threads.set(threads)
    try:
        yield
    finally:
        _threads.reset(token)
