"""
Processo do painel parado e calado por tempo demais é encerrado.

Instalação de ferramentas e comandos (benchmark, catálogo, DATs, pacote) rodam como
subprocesso e escrevem o andamento linha a linha. Um que fica `limit_s` segundos sem
escrever nada está travado (janela de senha esquecida, download parado): o guarda o
encerra, e o painel volta a aceitar outras tarefas. O limite é por silêncio, não pelo
tempo total: uma varredura longa que continua escrevendo nunca é cortada.
"""

from __future__ import annotations

import threading
import time
from typing import Any

# Minutos sem nenhuma linha de saída até encerrar.
COMMAND_IDLE_S = 60 * 60
TOOLS_IDLE_S = 20 * 60


class IdleGuard:
    """Encerra `proc` se ele ficar `limit_s` segundos sem `touch()` (use com `with`)."""

    def __init__(self, proc: Any, *, limit_s: float, check_s: float | None = None) -> None:
        self.proc = proc
        self.limit_s = limit_s
        self.check_s = check_s if check_s is not None else min(1.0, limit_s / 4)
        self.expired = False
        self._last = time.monotonic()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def touch(self) -> None:
        """O processo escreveu algo: o relógio recomeça."""
        self._last = time.monotonic()

    def message(self) -> str:
        """O que o painel mostra quando o guarda encerra o processo."""
        minutes = round(self.limit_s / 60)
        return f"Parado: {minutes} min sem nenhuma saída (travado?). O processo foi encerrado."

    def __enter__(self) -> IdleGuard:
        self._last = time.monotonic()
        self._thread = threading.Thread(target=self._watch, name="emupipeline-idle", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()

    def _watch(self) -> None:
        while not self._stop.wait(self.check_s):
            if self.proc.poll() is not None:
                return
            if time.monotonic() - self._last > self.limit_s:
                self.expired = True
                self.proc.terminate()
                return
