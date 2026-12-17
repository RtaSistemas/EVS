"""
Contexto de uma execução (EVS-WO-001, T13a).

Cada `Pipeline.run()` cria um `RunContext` e o entrega a todos os steps:

- `run_id`: identifica a execução. Ordenável por data
  (`20261204-013015-a1b2c3`); é o nome da pasta desta execução dentro de .emupipeline-original.
- `config`: o schema da configuração carregada no início da execução. Um
  "Recarregar config" no meio da execução não muda o que os steps leem.
- `base_dir`: global.base_dir já resolvido.
- `trash`: a pasta de originais desta execução (core/trash.py), com os totais.
- `cancel`: o pedido de cancelamento (botão do painel); o step em andamento para de
  começar arquivos novos e os que já começaram terminam.

Código novo lê configurações de `self.context.config`, nunca do singleton `cfg`.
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
    """O contexto da execução em andamento nesta thread (None fora de uma execução)."""
    return _active.get()


def run_config() -> AppConfig:
    """
    O config da execução em andamento nesta thread; fora de uma, o do processo.

    Salvar as Configurações no meio de uma execução não muda o que ela lê.
    """
    from emupipeline.core.config import get_config

    context = _active.get()
    return context.app if context is not None else get_config()


@contextmanager
def activate(context: RunContext) -> Iterator[None]:
    """Torna `context` o contexto ativo (steps criados dentro do `with` o recebem)."""
    token = _active.set(context)
    try:
        yield
    finally:
        _active.reset(token)


def new_run_id() -> str:
    """Id ordenável por data: AAAAMMDD-HHMMSS-xxxxxx."""
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"


@dataclass(frozen=True)
class RunContext:
    """Valores fixos de uma execução."""

    run_id: str
    config: Any  # ConfigSchema (pydantic) ou o fallback sem pydantic
    base_dir: Path
    trash: Trash
    app: AppConfig  # o mesmo config, com .get() (o que os steps usam em self.config)
    cancel: threading.Event = field(default_factory=threading.Event)

    @classmethod
    def from_current_config(
        cls,
        run_id: str | None = None,
        app: AppConfig | None = None,
        cancel: threading.Event | None = None,
    ) -> RunContext:
        """Contexto a partir de `app` (ou do config do processo, carregado agora)."""
        from emupipeline.core.config import get_config
        from emupipeline.core.trash import Trash

        app = app or get_config()
        rid = run_id or new_run_id()
        base = Path(app.base_dir)
        return cls(
            run_id=rid,
            config=app.schema,
            base_dir=base,
            trash=Trash(base, rid, delete_mode=app.schema.safety.delete_mode),
            app=app,
            cancel=cancel if cancel is not None else threading.Event(),
        )

    def section(self, name: str) -> Any:
        """Seção do config pelo nome do YAML (`global` vira `global_`)."""
        return getattr(self.config, "global_" if name == "global" else name, None)
