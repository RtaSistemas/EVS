"""Step 11 — Geração de launchers .desktop para Ports.
Herda BaseProcessor (arquitetura consistente).
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import atomic_write
from emupipeline.core.trash import NOLOAD, TrashError

_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Cada valor entra no script por shlex (nome de pasta com $(…), aspas ou espaços não
# vira comando). O executável é ./nome: sem a barra, o bash o procuraria no PATH.
_AUTORUN_LINUX = """\
#!/bin/bash
cd {game_dir}
{command}
"""

_AUTORUN_WINE = """\
#!/bin/bash
export WINEPREFIX={wine_prefix}
export WINEARCH=win64
{extra_env}
cd {game_dir}
{command}
"""

_DESKTOP = """\
[Desktop Entry]
Name={name}
Exec=bash {autorun}
Type=Application
Categories=Game;
"""


# Desktop Entry Specification (Exec): argumento com algum destes vai entre aspas.
_DESKTOP_RESERVED = frozenset(" \t\n\"'\\><~|&;$*?#()`")
# Dentro das aspas, estes levam barra invertida antes.
_DESKTOP_QUOTED_ESCAPE = frozenset('"`$\\')

# Executáveis Linux com extensão (comparados em minúsculas).
_LINUX_EXTS = (".x86_64", ".sh", ".appimage")


@register
class PortsAutomator(WholeRunStep):
    meta = StepMeta(
        id="ports_launchers",
        menu_number=11,
        label="Criar atalhos de Ports (.desktop)",
        group="Extras",
        description="Cria autorun.sh e .desktop para ports Linux e Windows (Wine).",
        pipeline_order=999,
        destructive=True,
        needs=("ports.source_dir",),
    )

    default_stat_labels = {
        "created": "launchers criados",
        "up_to_date": "launchers que já estavam prontos",
    }

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("PortsAutomator", mode=mode, audit=audit)

    def run(self, **kwargs: Any) -> None:  # noqa: C901, PLR0915 — função longa já existente; dividir pede testes por ramo (pendente)
        ports_cfg = self.config.get("ports")
        src_dir = self._resolve_dir(
            Path(str(getattr(ports_cfg, "source_dir", "~/Emulation/ports"))).expanduser(),
            "Diretório de ports",
        )
        out_dir = Path(
            str(getattr(ports_cfg, "output_dir", "~/Emulation/tools/ports_launchers"))
        ).expanduser()
        runner = str(getattr(ports_cfg, "windows_runner", "wine"))
        win_exts = set(getattr(ports_cfg, "windows_extensions", [".exe"]))
        win_env = getattr(ports_cfg, "windows_environment", {})
        gamemode = getattr(ports_cfg, "enable_gamemode", False)
        mangohud = getattr(ports_cfg, "enable_mangohud", False)
        wine_prefix = str(out_dir / ".wine_ports")

        extra_env_lines = "\n".join(
            f"export {k}={shlex.quote(str(v))}" for k, v in win_env.items() if _ENV_NAME.match(k)
        )

        if src_dir is None:
            return

        if self._mode == ExecutionMode.NORMAL:
            out_dir.mkdir(parents=True, exist_ok=True)

        for port_dir in sorted(src_dir.iterdir()):
            if not port_dir.is_dir():
                continue
            if any(ord(c) < 32 for c in port_dir.name):
                # Quebra de linha no nome viraria outra linha no .desktop (outro Exec=).
                self.logger.warning(f"Nome de pasta com caractere de controle: {port_dir.name!r}")
                self.update_stat("skipped_bad_name")
                continue

            candidates = self._executables(port_dir, win_exts)
            if not candidates:
                self.logger.warning(f"Sem executável em: {port_dir.name}")
                self.update_stat("skipped_no_exec")
                continue
            executable, *others = candidates
            if others:
                self.logger.warning(
                    f"{port_dir.name}: usei {executable.name}. Também podem abrir: "
                    f"{', '.join(p.name for p in others)}. Se for outro, tire os demais da pasta."
                )

            is_windows = executable.suffix.lower() in win_exts
            port_name = port_dir.name.replace("_", " ")
            autorun_path = out_dir / port_dir.name / "autorun.sh"
            desktop_path = out_dir / f"{port_dir.name}.desktop"

            if self._mode == ExecutionMode.AUDIT:
                self._audit_record(
                    action="create_launcher",
                    source=str(port_dir),
                    dest=str(desktop_path),
                    reason=f"{'Wine' if is_windows else 'Linux'} port",
                )
                self.update_stat("audit_recorded")
                continue

            if self._mode == ExecutionMode.DRY_RUN:
                self.logger.info(f"[DRY] Criaria launcher para: {port_name}")
                self.update_stat("dry_run")
                continue

            try:
                if is_windows:
                    content = _AUTORUN_WINE.format(
                        wine_prefix=shlex.quote(wine_prefix),
                        extra_env=extra_env_lines,
                        game_dir=shlex.quote(str(port_dir)),
                        command=shlex.join([runner, executable.name]),
                    )
                else:
                    content = _AUTORUN_LINUX.format(
                        game_dir=shlex.quote(str(port_dir)),
                        command=shlex.join(_linux_command(executable.name, gamemode, mangohud)),
                    )

                changed = self._write(autorun_path, content)
                # O ES-DE mostra só o .desktop: sem isto, a pasta do autorun.sh seria outro "jogo".
                (autorun_path.parent / NOLOAD).touch()
                autorun_path.chmod(0o755)
                desktop_content = _DESKTOP.format(
                    name=_desktop_string(port_name), autorun=_desktop_arg(str(autorun_path))
                )
                changed = self._write(desktop_path, desktop_content) or changed
                self.update_stat("created" if changed else "up_to_date")
                self.logger.debug(f"Launcher pronto: {port_name}")
            except (OSError, TrashError) as exc:
                self.logger.error(f"Erro ao criar launcher para '{port_dir.name}': {exc}")
                self.update_stat("error")

        stats = self.get_stats()
        self.logger.info(
            f"Launchers criados: {stats.get('created', 0)}; já prontos: {stats.get('up_to_date', 0)}"
        )

    def _write(self, path: Path, content: str) -> bool:
        """
        Grava um launcher; False se já estava igual (nada é tocado).

        Diferente (editado pelo usuário, ou o config mudou): o anterior vai para a pasta
        de originais, com um aviso.
        """
        data = content.encode("utf-8")
        if path.is_file() and path.read_bytes() == data:
            return False
        if path.exists():
            self.logger.warning(
                f"{path.parent.name}/{path.name} estava diferente do que este step gera; foi "
                "gerado de novo e o anterior está na pasta de originais "
                "(emupipeline trash restore)."
            )
        with atomic_write(
            path, discard_existing=lambda old: self.discard(old, reason="launcher gerado de novo")
        ) as tmp:
            tmp.write_bytes(data)
        return True

    @staticmethod
    def _executables(port_dir: Path, win_exts: set[str]) -> list[Path]:
        """Os que podem abrir o jogo, do preferido ao último: Linux, script, Windows."""
        files = sorted(p for p in port_dir.iterdir() if p.is_file())
        native = [p for p in files if not p.suffix and p.stat().st_mode & 0o111]
        scripts = [p for p in files if p.suffix.lower() in _LINUX_EXTS]
        windows = [p for p in files if p.suffix.lower() in win_exts]
        return [*native, *scripts, *windows]


def _linux_command(executable: str, gamemode: bool, mangohud: bool) -> list[str]:
    """Palavras da linha que abre o jogo: `mangohud gamemoderun ./jogo` (cada uma separada)."""
    words = [f"./{executable}"]
    if gamemode:
        words.insert(0, "gamemoderun")
    if mangohud:
        words.insert(0, "mangohud")
    return words


def _desktop_string(value: str) -> str:
    """Valor do tipo string de um .desktop: a barra invertida vira `\\\\`."""
    return value.replace("\\", "\\\\")


def _desktop_arg(arg: str) -> str:
    """
    Um argumento de Exec= (Desktop Entry Specification), já como valor de string.

    `%` vira `%%` (senão é código de campo, como `%_` em `100%_Orange_Juice`); com
    caractere reservado, vai entre aspas, com barra antes de `"`, `` ` ``, `$` e `\\`;
    por fim, o escape de string dobra as barras.
    """
    arg = arg.replace("%", "%%")
    if any(c in _DESKTOP_RESERVED for c in arg):
        arg = '"' + "".join(f"\\{c}" if c in _DESKTOP_QUOTED_ESCAPE else c for c in arg) + '"'
    return _desktop_string(arg)
