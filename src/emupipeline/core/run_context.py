"""
Contexto de uma execução (EVS-WO-001, T13a).

Cada `Pipeline.run()` cria um `RunContext` e o entrega a todos os steps:

- `run_id`: identifica a execução. Ordenável por data
  (`20261204-013015-a1b2c3`); é o nome da pasta da lixeira desta execução.
- `config`: o schema do config.yaml carregado no início da execução. Um
  "Recarregar config" no meio da execução não muda o que os steps leem.
- `base_dir`: global.base_dir já resolvido.
- `trash`: a lixeira desta execução (core/trash.py), com os totais.

Código novo lê configurações de `self.context.config`, nunca do singleton `cfg`.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from emupipeline.core.trash import Trash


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

    @classmethod
    def from_current_config(cls, run_id: str | None = None) -> RunContext:
        """Contexto a partir do config carregado agora (singleton `cfg`)."""
        from emupipeline.core.config import cfg
        from emupipeline.core.trash import Trash

        rid = run_id or new_run_id()
        schema = cfg.schema
        safety = getattr(schema, "safety", None)
        mode = str(getattr(safety, "delete_mode", "trash"))
        base = Path(cfg.base_dir)
        return cls(
            run_id=rid, config=schema, base_dir=base, trash=Trash(base, rid, delete_mode=mode)
        )

    def section(self, name: str) -> Any:
        """Seção do config pelo nome do YAML (`global` vira `global_`)."""
        return getattr(self.config, "global_" if name == "global" else name, None)
