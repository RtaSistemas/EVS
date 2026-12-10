"""
Não gravar sem espaço (relatório de falhas, item 3).

Os steps que gravam no lugar (D22) guardam o arquivo anterior ao lado do novo, então
cada arquivo ocupa espaço a mais até você apagar os originais. Antes de gravar, o
`BaseProcessor.replace_in_place` chama `require()`: se depois da gravação não sobrar
a reserva (`RESERVE`), levanta `NotEnoughSpace` e nada muda. O sistema nunca chega a
zero byte livre (isso derruba o ES-DE, o Steam e o próprio painel).

Com vários arquivos gravando ao mesmo tempo (`run_parallel`), cada um reserva o que
vai gravar (`reserve`) e os outros descontam: oito vídeos de 4 GB com 10 GB livres
não passam todos pela conferência e enchem o disco juntos.
"""

from __future__ import annotations

import shutil
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core.progress import human_size

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

# Espaço que tem que sobrar depois de gravar. Fixo: é a margem do sistema, não do step.
RESERVE = 1024**3

# Bytes reservados por gravações em andamento, por volume (st_dev). Só neste processo.
_pending: dict[int, int] = {}
_pending_lock = threading.Lock()


class NotEnoughSpace(OSError):
    """Não há espaço para gravar com a reserva. Os steps tratam como erro do arquivo."""


def _nearest_existing(path: Path) -> Path:
    """`path`, ou a pasta acima dele mais próxima que existe."""
    folder = Path(path)
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return folder


def free_bytes(path: Path) -> int:
    """Espaço livre do volume de `path` (da pasta mais próxima que existe)."""
    return shutil.disk_usage(_nearest_existing(path)).free


def require(folder: Path, need: int) -> None:
    """
    Garante que `need` bytes cabem em `folder` com a reserva.

    Raises:
        NotEnoughSpace: com quanto precisa, a reserva, quanto há e onde.
    """
    _check(folder, need, 0)


def _check(folder: Path, need: int, others: int) -> None:
    """Levanta NotEnoughSpace se `need` mais o reservado por `others` tira a reserva."""
    free = free_bytes(folder)
    if free - others - need < RESERVE:
        held = f" ({human_size(others)} já reservados por outras gravações)" if others else ""
        raise NotEnoughSpace(
            f"sem espaço: precisa de {human_size(need)} (mais {human_size(RESERVE)} de "
            f"reserva) e há {human_size(free)} livres em {folder}{held}"
        )


def _device(folder: Path) -> int:
    """Volume (st_dev) da pasta mais próxima que existe."""
    return _nearest_existing(folder).stat().st_dev


def reserved_bytes(folder: Path) -> int:
    """Quanto as gravações em andamento já reservaram no volume de `folder`."""
    with _pending_lock:
        return _pending.get(_device(folder), 0)


@contextmanager
def reserve(folder: Path, need: int) -> Iterator[None]:
    """
    Confere e reserva `need` bytes em `folder` enquanto o bloco grava.

    Raises:
        NotEnoughSpace: não cabe com a reserva, contando o que as outras gravações deste
            processo já reservaram no mesmo volume.
    """
    dev = _device(folder)
    with _pending_lock:
        _check(folder, need, _pending.get(dev, 0))
        _pending[dev] = _pending.get(dev, 0) + need
    try:
        yield
    finally:
        with _pending_lock:
            left = _pending[dev] - need
            if left:
                _pending[dev] = left
            else:
                del _pending[dev]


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
