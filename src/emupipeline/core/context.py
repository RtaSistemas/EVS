"""
Context of a run.

Values that are valid for one run only (example: `--threads 12`) are here, in a ContextVar, and do
not change the global config. Two runs in the same process (web panel and terminal, or tests) have
no effect on each other.

    with run_overrides(threads=12):
        step.run()          # BaseProcessor.threads returns 12

The value is for the thread (or task) that went into the `with`. The internal workers of
`run_parallel()` do not read this value; the step reads it when it makes the pool.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

_threads: ContextVar[int | None] = ContextVar("emupipeline_threads", default=None)
_reverify: ContextVar[bool] = ContextVar("emupipeline_reverify", default=False)


def threads_override() -> int | None:
    """Number of threads for the current run, or None (use the config)."""
    return _threads.get()


def reverify_requested() -> bool:
    """True with `--reverify`: existing destinations are checked, and made again if they fail."""
    return _reverify.get()


@contextmanager
def run_overrides(*, threads: int | None = None, reverify: bool = False) -> Iterator[None]:
    """Apply values only for this run and remove them at the end."""
    token = _threads.set(threads)
    token_rv = _reverify.set(reverify)
    try:
        yield
    finally:
        _reverify.reset(token_rv)
        _threads.reset(token)
