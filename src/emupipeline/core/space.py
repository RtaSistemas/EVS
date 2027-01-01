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

import errno
import itertools
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core.progress import human_size

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

# Espaço que tem que sobrar depois de gravar. Fixo: é a margem do sistema, não do step.
RESERVE = 1024**3

# Gravações em andamento, por volume (st_dev): {ficha: (bytes previstos, temporário)}.
# Só neste processo. O espaço livre já desconta o que o temporário gravou, então cada
# gravação conta só o que ainda falta (previsto − já gravado).
_pending: dict[int, dict[int, tuple[int, Path | None]]] = {}
_pending_lock = threading.Lock()
_tokens = itertools.count()


class NotEnoughSpace(OSError):
    """Não há espaço para gravar com a reserva. Os steps tratam como erro do arquivo."""


def disk_full(exc: BaseException) -> str | None:
    """A frase para o usuário se `exc` é disco cheio (do sistema ou do SQLite); senão None."""
    if isinstance(exc, sqlite3.Error):
        # Sem espaço para os arquivos auxiliares, o SQLite diz só "disk I/O error" (10).
        code = getattr(exc, "sqlite_errorcode", 0) & 0xFF  # pragma: no mutate — 0 ou 1: não é disco
        full = code in (sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR)
    else:
        full = isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT)
    if not full:
        return None
    return (
        f"the disk is full (or defective): {exc}. Make disk space free; emupipeline trash "
        "purge deletes the old kept files"
    )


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
        held = f" ({human_size(others)} already reserved for other files)" if others else ""
        raise NotEnoughSpace(
            f"no disk space: {human_size(need)} necessary (plus a reserve of "
            f"{human_size(RESERVE)}) and {human_size(free)} free in {folder}{held}"
        )


def _device(folder: Path) -> int:
    """Volume (st_dev) da pasta mais próxima que existe."""
    return _nearest_existing(folder).stat().st_dev


def _still_to_write(need: int, writing: Path | None) -> int:
    """O que falta gravar: o previsto menos o que o temporário já tem (nunca negativo)."""
    if writing is None:
        return need
    try:
        written = writing.stat().st_size
    except OSError:
        written = 0
    return max(0, need - written)


def _held(dev: int) -> int:
    return sum(_still_to_write(need, path) for need, path in _pending.get(dev, {}).values())


def reserved_bytes(folder: Path) -> int:
    """Quanto as gravações em andamento ainda vão gravar no volume de `folder`."""
    with _pending_lock:
        return _held(_device(folder))


@contextmanager
def reserve(folder: Path, need: int, *, writing: Path | None = None) -> Iterator[None]:
    """
    Confere e reserva `need` bytes em `folder` enquanto o bloco grava.

    `writing`: o temporário que está sendo gravado. O que ele já tem sai da reserva
    (o espaço livre já desconta isso; contar de novo pararia o lote sem motivo).

    Raises:
        NotEnoughSpace: não cabe com a reserva, contando o que as outras gravações deste
            processo ainda vão gravar no mesmo volume.
    """
    dev = _device(folder)
    with _pending_lock:
        _check(folder, need, _held(dev))
        token = next(_tokens)
        _pending.setdefault(dev, {})[token] = (need, writing)
    try:
        yield
    finally:
        with _pending_lock:
            del _pending[dev][token]
            if not _pending[dev]:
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
