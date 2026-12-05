"""
Não gravar sem espaço (relatório de falhas, item 3).

Os steps que gravam no lugar (D22) guardam o arquivo anterior ao lado do novo, então
cada arquivo ocupa espaço a mais até você apagar os originais. Antes de gravar, o
`BaseProcessor.replace_in_place` chama `require()`: se depois da gravação não sobrar
a reserva (`RESERVE`), levanta `NotEnoughSpace` e nada muda. O sistema nunca chega a
zero byte livre (isso derruba o ES-DE, o Steam e o próprio painel).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core.progress import human_size

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

# Espaço que tem que sobrar depois de gravar. Fixo: é a margem do sistema, não do step.
RESERVE = 1024**3


class NotEnoughSpace(OSError):
    """Não há espaço para gravar com a reserva. Os steps tratam como erro do arquivo."""


def free_bytes(path: Path) -> int:
    """Espaço livre do volume de `path` (da pasta mais próxima que existe)."""
    folder = Path(path)
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return shutil.disk_usage(folder).free


def require(folder: Path, need: int) -> None:
    """
    Garante que `need` bytes cabem em `folder` com a reserva.

    Raises:
        NotEnoughSpace: com quanto precisa, a reserva, quanto há e onde.
    """
    free = free_bytes(folder)
    if free - need < RESERVE:
        raise NotEnoughSpace(
            f"sem espaço: precisa de {human_size(need)} (mais {human_size(RESERVE)} de "
            f"reserva) e há {human_size(free)} livres em {folder}"
        )


def estimate(files: Iterable[Path], factor: Callable[[Path], float]) -> dict[int, tuple[int, Path]]:
    """Por volume (st_dev): o espaço que `files` pedem (tamanho × fator) e uma pasta dele."""
    totals: dict[int, tuple[int, Path]] = {}
    for path in files:
        try:
            stat = path.stat()
        except OSError:
            continue
        need, where = totals.get(stat.st_dev, (0, path.parent))
        totals[stat.st_dev] = (need + int(stat.st_size * factor(path)), where)
    return totals
