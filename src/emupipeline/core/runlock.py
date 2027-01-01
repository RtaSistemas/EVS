"""
Uma execução que muda arquivos por vez, entre processos (relatório de falhas, item 4).

O painel já recusava duas execuções ao mesmo tempo, mas o terminal e o painel (ou dois
terminais) podiam mexer na mesma biblioteca juntos. `hold()` pega um `flock` exclusivo
em `<base_dir>/.emupipeline/run.lock`:

- é do sistema operacional: se o processo cai ou é morto, o lock some sozinho;
- quem chega depois recebe `RunInProgress` com o PID, o que está rodando e desde quando;
- só quem muda arquivo segura (execução normal de steps, restaurar e apagar originais);
  simular e auditar não mudam nada e não precisam.
"""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


class RunInProgress(RuntimeError):
    """Outra execução está mudando os arquivos desta biblioteca."""


def lock_path(base_dir: Path) -> Path:
    """O arquivo de lock (na pasta de estado da biblioteca)."""
    return base_dir / ".emupipeline" / "run.lock"


def _holder(fd: int) -> str:
    """Quem segura o lock, como ele mesmo escreveu (ou um texto genérico)."""
    try:
        text = os.pread(fd, 200, 0).decode("utf-8", "replace").strip()
    except OSError:
        text = ""  # pragma: no mutate — None também cai no texto genérico abaixo
    return text or "a different process"


@contextmanager
def hold(base_dir: Path, what: str) -> Iterator[None]:
    """
    Segura o lock desta biblioteca enquanto o bloco roda.

    Raises:
        RunInProgress: outro processo (ou outra execução deste) já segura.
    """
    path = lock_path(base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RunInProgress(
                f"a different run is changing the files of this library ({_holder(fd)}). Wait "
                "until it stops."
            ) from None
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"PID {os.getpid()}, {what}, since {datetime.now():%H:%M:%S}".encode(), 0)
        yield
    finally:
        os.close(fd)  # fechar libera o flock
