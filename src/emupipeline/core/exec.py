"""
Programas externos: o único lugar do projeto que inicia um processo
(EVS-WO-003, D14).

- `run`: espera o fim, captura stdout e stderr. Sem shell. No timeout, o
  processo é morto e `subprocess.TimeoutExpired` sobe. Programa ausente:
  `OSError` (FileNotFoundError) sobe.
- `lines`: lê a saída linha a linha enquanto o programa roda (stderr junto).
- `spawn`: inicia e não espera (ex.: abrir uma pasta no gerenciador de arquivos).

`env` é acrescentado ao ambiente atual, nunca o substitui.
Nenhum programa herda o stdin (é /dev/null): nada pode parar esperando uma resposta.
"""

from __future__ import annotations

import logging
import os
import shlex
import signal
import subprocess
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

_log = logging.getLogger("emupipeline.exec")


def _env(extra: Mapping[str, str] | None) -> dict[str, str] | None:
    if not extra:
        return None
    merged = dict(os.environ)
    merged.update(extra)
    return merged


def _show(cmd: Sequence[str]) -> str:
    return shlex.join(str(c) for c in cmd)


def run(
    cmd: Sequence[str],
    *,
    timeout: float | None,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    text: bool = True,
) -> subprocess.CompletedProcess[Any]:
    """Roda `cmd` e espera. Devolve código, stdout e stderr (texto, ou bytes com text=False)."""
    args = [str(c) for c in cmd]
    _log.debug("exec: %s", _show(args))
    return subprocess.run(  # noqa: S603 — argumentos em lista, sem shell
        args,
        stdin=subprocess.DEVNULL,  # pedido escondido (senha do 7z) lê fim de arquivo, não espera
        capture_output=True,
        text=text,
        errors="replace" if text else None,
        timeout=timeout,
        cwd=cwd,
        env=_env(env),
        check=False,  # pragma: no mutate — False já é o padrão; fica escrito por clareza
    )


@contextmanager
def lines(
    cmd: Sequence[str], *, env: Mapping[str, str] | None = None
) -> Iterator[subprocess.Popen[str]]:
    """
    Processo com a saída (stdout + stderr) para ler linha a linha.

    Ao sair do `with`, espera o fim; `proc.returncode` fica disponível.
    """
    args = [str(c) for c in cmd]
    _log.debug("exec (linhas): %s", _show(args))
    proc = subprocess.Popen(  # noqa: S603 — argumentos em lista, sem shell
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        bufsize=1,
        env=_env(env),
    )
    try:
        yield proc
    finally:
        proc.stdout.close()  # type: ignore[union-attr]  # — stdout=PIPE: nunca é None
        proc.wait()


STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)


def was_stopped(returncode: int) -> bool:
    """O programa morreu por Ctrl+C ou por um pedido de término (não é defeito do arquivo)?"""
    return -returncode in STOP_SIGNALS


def spawn(cmd: Sequence[str]) -> None:
    """Inicia `cmd` desligado deste processo e não espera."""
    args = [str(c) for c in cmd]
    _log.debug("exec (solto): %s", _show(args))
    subprocess.Popen(  # noqa: S603 — argumentos em lista, sem shell
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
