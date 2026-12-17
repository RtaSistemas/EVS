"""
Instalação de ferramentas a partir do painel web.

O painel não instala no próprio processo. Ele roda o mesmo comando do terminal
(`python -m emupipeline tools install … --json`) como subprocesso e repassa
cada linha JSON ao navegador como evento "tool". Assim:

  - o comportamento é idêntico ao do terminal;
  - para o destino do sistema (/opt), o subprocesso roda com `pkexec`, que
    mostra a janela de senha do sistema. Só a instalação ganha root; o
    servidor continua rodando como usuário.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from typing import TYPE_CHECKING, Any

from emupipeline.core.exec import lines as output_lines
from emupipeline.tools.manifest import get_tool
from emupipeline.tools.prefix import privilege_helper, resolve_prefix
from emupipeline.web import idle
from emupipeline.web.idle import IdleGuard, stop_gently

if TYPE_CHECKING:
    from emupipeline.web.runner import EventLog

ACTIONS = ("install", "update", "remove")
PKEXEC_CANCELLED = (126, 127)  # usuário fechou a janela de senha ou não autorizou


class ToolJobError(ValueError):
    """Pedido inválido ou impossível (ex.: precisa de root e não há pkexec)."""


class ToolJobs:
    """Uma instalação (ou remoção) por vez, com eventos no EventLog do painel."""

    def __init__(self, events: EventLog) -> None:
        self.events = events
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._proc: Any = None  # subprocess.Popen do comando atual (para cancelar)
        # Entre o start() e o Popen: um Cancelar aqui é cumprido logo que o processo existir.
        self._launching = False
        self._cancelled = False
        self.last: dict[str, Any] | None = None

    @property
    def running(self) -> bool:
        """True enquanto o subprocesso de instalação roda."""
        return self._thread is not None and self._thread.is_alive()

    def build_command(
        self, action: str, tools: list[str], prefix: str, force: bool = False, latest: bool = False
    ) -> tuple[list[str], bool]:
        """
        Comando a executar e se ele vai pedir senha.

        Raises:
            ToolJobError: ação ou ferramenta desconhecida, ou root necessário sem pkexec.
        """
        if action not in ACTIONS:
            raise ToolJobError(f"Ação desconhecida: {action}")
        if not tools and action != "update":
            raise ToolJobError("Escolha pelo menos uma ferramenta.")
        try:
            for tool_id in tools:
                get_tool(tool_id)
            target = resolve_prefix(prefix)
        except (KeyError, ValueError) as exc:
            raise ToolJobError(str(exc.args[0] if exc.args else exc)) from exc

        cmd = [
            sys.executable,
            "-m",
            "emupipeline",
            "tools",
            action,
            *tools,
            "--prefix",
            target.kind,
            "--json",
        ]
        if action != "remove":
            cmd.append("--yes")
        if force and action != "remove":
            cmd.append("--force")
        # O painel pode pedir a versão mais nova, mas nunca --allow-unverified (só terminal).
        if latest and action != "remove":
            cmd.append("--latest")

        elevate = target.needs_root and os.geteuid() != 0
        if elevate:
            helper = privilege_helper()
            if helper is None:
                raise ToolJobError(
                    f"Instalar em {target.root} precisa de senha de administrador, mas o pkexec "
                    'não está disponível. Escolha "Este usuário" ou rode no terminal: '
                    f"sudo emupipeline tools {action} {' '.join(tools)} --prefix system"
                )
            cmd = [helper, *cmd]
        return cmd, elevate

    def start(
        self,
        action: str,
        tools: list[str],
        prefix: str = "auto",
        force: bool = False,
        latest: bool = False,
    ) -> dict[str, Any]:
        """
        Inicia a instalação em segundo plano.

        Raises:
            ToolJobError: pedido inválido.
            RuntimeError: já existe uma instalação em andamento.
        """
        cmd, elevate = self.build_command(action, tools, prefix, force, latest)
        with self._lock:
            if self.running:
                raise RuntimeError("Já existe uma instalação em andamento.")
            job = {
                "id": f"tools-{int(time.time() * 1000)}",
                "action": action,
                "tools": tools,
                "prefix": prefix,
                "elevate": elevate,
                "status": "running",
                "started": time.time(),
                "finished": None,
                "returncode": None,
            }
            self.last = job
            started = dict(job)  # antes da thread: ela pode terminar e mudar o job
            self.events.publish("toolsjob", job=started)
            self._launching = True
            self._thread = threading.Thread(
                target=self._run, args=(job, cmd), name="emupipeline-tools", daemon=True
            )
            self._thread.start()
        return started

    def cancel(self) -> bool:
        """
        Encerra o instalação em andamento (senha esquecida, download parado).

        Returns:
            True se havia um processo e ele foi avisado para terminar (ou, se ele ainda
            está nascendo, se vai ser parado assim que existir).
        """
        with self._lock:
            if self._launching:
                self._cancelled = True  # o processo ainda não existe: _run para ele ao nascer
                return True
            proc = self._proc
            if proc is None or proc.poll() is not None:
                return False
            self._cancelled = True
        return self._stop(proc)

    def _stop(self, proc: Any) -> bool:
        if stop_gently(proc):
            return True
        # Não deu para mandar o sinal (instalação em /opt já roda como root).
        with self._lock:
            self._cancelled = False
        return False

    def wait(self, timeout: float | None = None) -> None:
        """Espera a instalação atual terminar (usado em testes)."""
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self, job: dict[str, Any], cmd: list[str]) -> None:
        if job["elevate"]:
            self.events.publish(
                "tool",
                event={
                    "type": "log",
                    "tool": "",
                    "level": "INFO",
                    "msg": "Pedindo a senha de administrador…",
                },
            )
        code = -1
        try:
            with output_lines(cmd) as proc, IdleGuard(proc, limit_s=idle.TOOLS_IDLE_S) as guard:
                with self._lock:
                    self._proc = proc
                    self._launching = False
                    stop_now = self._cancelled
                if stop_now:
                    self._stop(proc)
                if proc.stdout is None:
                    raise RuntimeError("estado interno inválido: proc.stdout é None")
                for line in proc.stdout:
                    guard.touch()
                    self._relay(line)
            code = proc.returncode
            if guard.expired:
                self.events.publish(
                    "tool", event={"type": "error", "tool": "", "msg": guard.message()}
                )
        except OSError as exc:
            self.events.publish(
                "tool",
                event={"type": "error", "tool": "", "msg": f"Não foi possível iniciar: {exc}"},
            )
        if job["elevate"] and code in PKEXEC_CANCELLED:
            self.events.publish(
                "tool",
                event={"type": "error", "tool": "", "msg": "Senha cancelada ou não autorizada."},
            )
        with self._lock:
            self._proc = None
            self._launching = False
            cancelled, self._cancelled = self._cancelled, False
        job["returncode"] = code
        job["status"] = "cancelled" if cancelled else "done" if code == 0 else "failed"
        job["finished"] = time.time()
        self.events.publish("toolsjob", job=dict(job))

    def _relay(self, line: str) -> None:
        text = line.strip()
        if not text:
            return
        try:
            event = json.loads(text)
            if not isinstance(event, dict):
                raise ValueError
        except ValueError:
            event = {"type": "log", "tool": "", "level": "INFO", "msg": text}
        self.events.publish("tool", event=event)
