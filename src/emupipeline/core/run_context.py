"""
Context of a run (EVS-WO-001, T13a).

Each `Pipeline.run()` makes a `RunContext` and gives it to all the steps:

- `run_id`: identifies the run. You can sort it by date (`20261204-013015-a1b2c3`); it is the name
  of the folder of this run in .emupipeline-original.
- `config`: the schema of the configuration loaded at the start of the run. A new load of the config
  in the middle of the run does not change what the steps read.
- `base_dir`: global.base_dir, already resolved.
- `trash`: the folder of kept files of this run (core/trash.py), with the totals.
- `cancel`: the request to cancel (button of the panel); the current step starts no new files, and
  the ones in progress end.

New code reads the settings from `self.context.config`, never from the singleton `cfg`.
"""

from __future__ import annotations

import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

    from emupipeline.core.config import AppConfig
    from emupipeline.core.trash import Trash

_active: ContextVar[RunContext | None] = ContextVar("emupipeline_run_context", default=None)


def active_context() -> RunContext | None:
    """The context of the run in progress in this thread (None outside a run)."""
    return _active.get()


def run_config() -> AppConfig:
    """
    The config of the run in progress in this thread; outside a run, the one of the process.

    A save of the Settings in the middle of a run does not change what it reads.
    """
    from emupipeline.core.config import get_config

    context = _active.get()
    return context.app if context is not None else get_config()


@contextmanager
def activate(context: RunContext) -> Iterator[None]:
    """Make `context` the active context (steps made in the `with` get it)."""
    token = _active.set(context)
    try:
        yield
    finally:
        _active.reset(token)


def new_run_id() -> str:
    """Id that you can sort by date: YYYYMMDD-HHMMSS-xxxxxx."""
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"


@dataclass(frozen=True)
class RunContext:
    """Fixed values of a run."""

    run_id: str
    config: Any  # ConfigSchema (pydantic)
    base_dir: Path
    trash: Trash
    app: AppConfig  # the same config, with .get() (what the steps use as self.config)
    cancel: threading.Event = field(default_factory=threading.Event)

    @classmethod
    def from_current_config(
        cls,
        run_id: str | None = None,
        app: AppConfig | None = None,
        cancel: threading.Event | None = None,
    ) -> RunContext:
        """Context from `app` (or from the config of the process, loaded now)."""
        from emupipeline.core.config import get_config
        from emupipeline.core.trash import Trash

        app = app or get_config()
        rid = run_id or new_run_id()
        base = Path(app.base_dir)
        return cls(
            run_id=rid,
            config=app.schema,
            base_dir=base,
            trash=Trash(base, rid),
            app=app,
            cancel=cancel if cancel is not None else threading.Event(),
        )

    def section(self, name: str) -> Any:
        """Section of the config by its name in the YAML (`global` becomes `global_`)."""
        return getattr(self.config, "global_" if name == "global" else name, None)
