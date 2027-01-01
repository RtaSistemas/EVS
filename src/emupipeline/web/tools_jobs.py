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
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.exec import lines as output_lines
from emupipeline.tools.manifest import get_tool
from emupipeline.tools.prefix import privilege_helper, resolve_prefix
from emupipeline.web import idle
from emupipeline.web.command_jobs import self_command
from emupipeline.web.idle import IdleGuard, stop_gently

if TYPE_CHECKING:
    from emupipeline.web.runner import EventLog

ACTIONS = ("install", "update", "remove")
PKEXEC_CANCELLED = (126, 127)  # usuário fechou a janela de senha ou não autorizou


class ToolJobError(ValueError):
    """Pedido inválido ou impossível (ex.: precisa de root e não há pkexec)."""


def _unsafe_dir(path: Path) -> bool:
    """
    True se `path` existe e este usuário (ou outro que não o root) pode trocá-lo.

    Gravável por este usuário (inclui pastas como /tmp, mesmo com sticky bit) ou com dono
    que não é o root. Um caminho que não existe não conta: quem pode criá-lo é a pasta acima,
    que também é examinada.
    """
    try:
        owner = os.stat(path).st_uid  # noqa: PTH116 — os.stat, simulado nos testes junto com os.access
    except OSError:
        return False
    return owner != 0 or os.access(path, os.W_OK)


def _search_path_ahead(package_parent: Path) -> list[Path]:
    """
    Entradas do sys.path que o Python do root consultaria antes da pasta do pacote.

    Ficam de fora a do script ou pasta atual (`sys.path[0]`: o comando elevado roda com
    `-I`, que não a põe) e o site-packages deste usuário (o root usa o dele, e `-I` desliga
    também esse). Sem a pasta do pacote no sys.path (instalação editável), vale o sys.path
    inteiro.
    """
    import site

    entries = list(sys.path)
    if entries and not sys.flags.safe_path:
        entries = entries[1:]
    user_site = Path(site.getusersitepackages()).resolve()
    ahead: list[Path] = []
    for entry in entries:
        path = Path(entry or os.curdir).resolve()
        if path == package_parent:
            break
        if path != user_site:
            ahead.append(path)
    return ahead


def user_writable_code() -> list[Path]:
    """
    O que o pkexec rodaria como root e este usuário pode alterar.

    Regra do caminho seguro: o programa (binário congelado ou interpretador, o link e o
    destino), a pasta do pacote `emupipeline` e cada entrada do sys.path consultada antes
    dela, e TODAS as pastas acima de cada um até `/`, precisam ser do root e não graváveis
    por este usuário. Basta uma pasta acima gravável (um venv do root dentro da home) para
    renomear e trocar o código que vai receber a senha de administrador.
    """
    exe = Path(sys.executable)
    roots = [exe, exe.resolve()]
    if not getattr(sys, "frozen", False):
        import emupipeline

        package = Path(emupipeline.__file__).resolve().parent
        roots += [package, *_search_path_ahead(package.parent)]
    candidates = [p for root in roots for p in (root, *root.parents)]
    unique = list(dict.fromkeys(candidates))
    return [p for p in unique if _unsafe_dir(p)]


def _root_helper(root: Path, action: str, tools: list[str]) -> str:
    """
    O pkexec para rodar a instalação como root, ou a recusa com o caminho pelo terminal.

    Raises:
        ToolJobError: sem pkexec, ou o código que rodaria como root é gravável por este usuário.
    """
    terminal = f"sudo emupipeline tools {action} {' '.join(tools)} --prefix system"
    helper = privilege_helper()
    if helper is None:
        raise ToolJobError(
            f"To install in {root}, the administrator password is necessary, but pkexec is "
            f'not available. Select "This user" or run in the terminal: {terminal}'
        )
    writable = user_writable_code()
    if writable:
        raise ToolJobError(
            f"The panel does not install in {root} as administrator: this user can change the "
            f'code that would run as root ({", ".join(map(str, writable))}). Select "This '
            f'user" or run in the terminal: {terminal}'
        )
    return helper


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
            raise ToolJobError(f"Unknown action: {action}")
        if not tools and action != "update":
            raise ToolJobError("Select one tool or more.")
        try:
            for tool_id in tools:
                get_tool(tool_id)
            target = resolve_prefix(prefix)
        except (KeyError, ValueError) as exc:
            raise ToolJobError(str(exc.args[0] if exc.args else exc)) from exc

        cmd = self_command("tools", action, *tools, "--prefix", target.kind, "--json")
        if action != "remove":
            cmd.append("--yes")
        if force and action != "remove":
            cmd.append("--force")
        # O painel pode pedir a versão mais nova, mas nunca --allow-unverified (só terminal).
        if latest and action != "remove":
            cmd.append("--latest")

        elevate = target.needs_root and os.geteuid() != 0
        if elevate:
            if not getattr(sys, "frozen", False):
                cmd.insert(1, "-I")  # o root ignora PYTHON*, a pasta atual e o site do usuário
            cmd = [_root_helper(target.root, action, tools), *cmd]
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
                raise RuntimeError("An installation is in progress already.")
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
                    "msg": "Waiting for the administrator password…",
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
                    raise RuntimeError("invalid internal state: proc.stdout is None")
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
                event={"type": "error", "tool": "", "msg": f"Cannot start: {exc}"},
            )
        if job["elevate"] and code in PKEXEC_CANCELLED:
            self.events.publish(
                "tool",
                event={
                    "type": "error",
                    "tool": "",
                    "msg": ("The password was cancelled or was not accepted."),
                },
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
