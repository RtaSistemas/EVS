"""
Processo do painel parado e calado por tempo demais é encerrado.

Instalação de ferramentas e comandos (benchmark, catálogo, DATs, pacote) rodam como
subprocesso e escrevem o andamento linha a linha. Um que fica `limit_s` segundos sem
escrever nada está travado (janela de senha esquecida, download parado): o guarda o
encerra, e o painel volta a aceitar outras tarefas. O limite é por silêncio, não pelo
tempo total: uma varredura longa que continua escrevendo nunca é cortada.

Parar (guarda ou botão Cancelar) é com SIGINT primeiro: o comando Python vê um
KeyboardInterrupt e roda a limpeza (temporários do benchmark, parciais de download).
Só se ele não sair em `grace_s` vem o SIGTERM, e depois o SIGKILL. Um processo que
virou root (pkexec depois da senha) não pode ser parado pelo painel: `stop_gently`
devolve False e quem chamou diz isso ao usuário.
"""

from __future__ import annotations

import signal
import threading
import time
from typing import Any

# Minutos sem nenhuma linha de saída até encerrar.
COMMAND_IDLE_S = 60 * 60
TOOLS_IDLE_S = 20 * 60
# Segundos entre o SIGINT e o SIGTERM (e entre o SIGTERM e o SIGKILL).
GRACE_S = 10.0


def stop_gently(proc: Any, *, grace_s: float = GRACE_S) -> bool:
    """
    Pede para `proc` parar: SIGINT agora; SIGTERM e SIGKILL depois, se ele não sair.

    Returns:
        False se o sinal não pôde ser mandado (processo de root, ou já acabou).
    """
    try:
        proc.send_signal(signal.SIGINT)
    except (PermissionError, ProcessLookupError):
        return False

    def escalate() -> None:
        for last in (proc.terminate, proc.kill):
            deadline = time.monotonic() + grace_s
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    return
                time.sleep(min(0.1, grace_s / 4))
            try:
                last()
            except (PermissionError, ProcessLookupError):
                return

    threading.Thread(target=escalate, name="emupipeline-stop", daemon=True).start()
    return True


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
                # Só diz "encerrado" se conseguiu mandar o sinal (root: não consegue).
                self.expired = stop_gently(self.proc)
                return
