"""Step ports_launchers — Geração de launchers .desktop para Ports.

Cada subpasta de `ports.source_dir` é um port. O programa que abre o jogo é achado pelo
conteúdo (ELF, `#!`) e pela extensão, na pasta do port ou, se não há nenhum nela, na
subpasta mais rasa que tem um. Programas auxiliares (relator de falhas, desinstalador)
ficam por último; o que tem o nome da pasta, primeiro.

O ES-DE passa o `Exec=` do .desktop direto ao shell, sem desfazer o escape da
especificação: `$`, aspas, crase e barra invertida não podem estar no caminho do atalho.
O nome mostrado (`Name=`) continua o da pasta.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.paths import walk_files
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import atomic_write
from emupipeline.core.trash import NOLOAD, TrashError
from emupipeline.tools.locate import binary_path

_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Cada valor entra no script por shlex (nome de pasta com $(…), aspas ou espaços não
# vira comando). O executável é ./nome: sem a barra, o bash o procuraria no PATH.
# Um programa que saiu de um zip costuma vir sem permissão de execução: ela é dada ao abrir.
_AUTORUN_LINUX = """\
#!/bin/bash
cd {game_dir} || exit 1
[ -x {program} ] || chmod +x {program}
{command}
"""

_AUTORUN_WINE = """\
#!/bin/bash
export WINEPREFIX={wine_prefix}
export WINEARCH=win64
{extra_env}
cd {game_dir} || exit 1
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

# O que não pode estar no caminho do atalho (o ES-DE entrega o Exec= ao shell como está).
_UNSAFE = re.compile(r'["$`\\]')

_LIBRARY = re.compile(r"\.so(\.|$)", re.IGNORECASE)  # biblioteca: também é ELF
_HELPER = re.compile(
    r"crash|unins|setup|install|redist|dxweb|directx|dotnet|oalinst", re.IGNORECASE
)  # acompanha o jogo, não é o jogo

_WINE_PREFIX = ".wine_ports"  # o "Windows" dos jogos, na pasta dos atalhos

_INNER_DEPTH = 4  # níveis de subpasta em que o programa é procurado


@dataclass(frozen=True)
class _Port:
    """Um port: a pasta, o programa que abre o jogo e o nome dos arquivos do atalho."""

    folder: Path
    program: Path
    windows: bool
    file_name: str


@register
class PortsAutomator(WholeRunStep):
    meta = StepMeta(
        id="ports_launchers",
        label="Make port launchers (.desktop)",
        group="Extras",
        description="Makes autorun.sh and .desktop files for Linux and Windows ports (Wine).",
        pipeline_order=999,
        destructive=True,
        needs=("ports.source_dir",),
        position=100,
    )

    default_stat_labels = {
        "created": "launchers made",
        "up_to_date": "launchers that were ready already",
    }

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("PortsAutomator", mode=mode, audit=audit)

    def run(self, **kwargs: Any) -> None:
        cfg = self.config.get("ports")
        src_dir = self._resolve_dir(Path(cfg.source_dir).expanduser(), "Folder of ports")
        if src_dir is None:
            return
        out_dir = Path(cfg.output_dir).expanduser()
        if out_dir.resolve() == src_dir.resolve():
            self.update_stat("error")
            self.logger.error(
                f"ports.output_dir and ports.source_dir are the same folder ({src_dir}): the "
                "launchers would go into the games. Select a different folder for the "
                "launchers."
            )
            return

        ports = self._find_ports(src_dir, out_dir)
        self._warn_missing_programs(ports)
        env = self._windows_env() if any(p.windows for p in ports) else []
        for port in ports:
            files = self._launcher(port, out_dir, env)
            try:
                self._place(port, files, out_dir)
            except (OSError, TrashError) as exc:
                self.logger.error(f"Cannot make the launcher for '{port.folder.name}': {exc}")
                self.update_stat("error")
        self._warn_orphans(out_dir, {p.file_name for p in ports})

        stats = self.get_stats()
        if self._mode == ExecutionMode.NORMAL:
            self.logger.info(
                f"Launchers made: {stats.get('created', 0)}; ready already: "
                f"{stats.get('up_to_date', 0)}"
            )

    def _find_ports(self, src_dir: Path, out_dir: Path) -> list[_Port]:
        """Os ports que dão para abrir; cada pasta ou arquivo que fica de fora é dito."""
        cfg = self.config.get("ports")
        win_exts = {f".{ext.lower().lstrip('.')}" for ext in cfg.windows_extensions}
        found: list[tuple[Path, Path]] = []
        loose: list[str] = []
        for folder in sorted(src_dir.iterdir()):
            if folder.name.startswith(".") or folder.resolve() == out_dir.resolve():
                continue
            if not folder.is_dir():
                loose.append(folder.name)
                continue
            problem = _bad_name(folder.name)
            if problem:
                self.logger.warning(f"{folder.name!r}: {problem}. Change the name of the folder.")
                self.update_stat("skipped_bad_name")
                continue
            candidates = self._executables(folder, win_exts)
            if not candidates:
                self.logger.warning(f"No program to start in: {folder.name}")
                self.update_stat("skipped_no_exec")
                continue
            program, *others = candidates
            if others:
                self.logger.warning(
                    f"{folder.name}: {program.name} is in use. These can also start the game: "
                    f"{', '.join(p.name for p in others)}. If a different one is correct, "
                    "move the others out of the folder."
                )
            found.append((folder, program))
        if loose:
            self.logger.warning(
                f"{len(loose)} loose file(s) in {src_dir} without a launcher: "
                f"{', '.join(loose)}. Put each game in its folder."
            )

        used = {folder.name for folder, _ in found}
        ports: list[_Port] = []
        for folder, program in found:
            name = _UNSAFE.sub("_", folder.name)
            while name != folder.name and name in used:
                name += "_"
            used.add(name)
            ports.append(_Port(folder, program, program.suffix.lower() in win_exts, name))
        return ports

    def _wrappers(self) -> list[str]:
        """`mangohud gamemoderun`, conforme o config."""
        cfg = self.config.get("ports")
        wanted = (("mangohud", cfg.enable_mangohud), ("gamemoderun", cfg.enable_gamemode))
        return [name for name, on in wanted if on]

    def _runner(self) -> str:
        """O programa que abre os jogos Windows (`~` vira a home)."""
        return str(Path(self.config.get("ports").windows_runner).expanduser())

    def _warn_missing_programs(self, ports: list[_Port]) -> None:
        """Um atalho que chama um programa que não existe é criado, mas não abre nada."""
        needed = self._wrappers() if ports else []
        if any(p.windows for p in ports):
            needed.append(self._runner())
        for name in needed:
            if binary_path(name) is None:
                self.logger.warning(
                    f"Cannot find {name}: the launchers that use it open only after you "
                    "install it (or set it to off in the Settings)."
                )

    def _windows_env(self) -> list[str]:
        """Linhas `export` das variáveis dos jogos Windows."""
        lines = []
        for name, value in self.config.get("ports").windows_environment.items():
            if _ENV_NAME.match(name):
                lines.append(f"export {name}={shlex.quote(str(value))}")
            else:
                self.logger.warning(
                    f"ports.windows_environment: {name!r} is not a valid variable name; it "
                    "did not go into the launchers."
                )
        return lines

    def _launcher(self, port: _Port, out_dir: Path, env: list[str]) -> dict[Path, bytes]:
        """O conteúdo do autorun.sh e do .desktop de um port."""
        autorun = out_dir / port.file_name / "autorun.sh"
        game_dir = shlex.quote(str(port.program.parent))
        if port.windows:
            script = _AUTORUN_WINE.format(
                wine_prefix=shlex.quote(str(out_dir / _WINE_PREFIX)),
                extra_env="\n".join(env),
                game_dir=game_dir,
                command=shlex.join([*self._wrappers(), self._runner(), port.program.name]),
            )
        else:
            program = f"./{port.program.name}"
            script = _AUTORUN_LINUX.format(
                game_dir=game_dir,
                program=shlex.quote(program),
                command=shlex.join([*self._wrappers(), program]),
            )
        desktop = _DESKTOP.format(
            name=_desktop_string(port.folder.name.replace("_", " ")),
            autorun=_desktop_arg(str(autorun)),
        )
        return {
            autorun: os.fsencode(script),
            out_dir / f"{port.file_name}.desktop": os.fsencode(desktop),
        }

    def _place(self, port: _Port, files: dict[Path, bytes], out_dir: Path) -> None:
        """Grava o que mudou (NORMAL), ou diz o que gravaria."""
        name = port.folder.name
        ready = all(p.is_file() and p.read_bytes() == data for p, data in files.items())
        autorun, desktop = files
        if self._mode != ExecutionMode.NORMAL:
            if ready:
                self.update_stat("up_to_date")
            elif self._mode == ExecutionMode.DRY_RUN:
                self.logger.info(f"[DRY] Would make a launcher for: {name} ({port.program.name})")
                self.update_stat("dry_run")
            else:
                self._audit_record(
                    action="create_launcher",
                    source=str(port.folder),
                    dest=str(desktop),
                    reason=f"{'Wine' if port.windows else 'Linux'} port",
                )
                self.update_stat("audit_recorded")
            return

        # O ES-DE mostra só o .desktop: sem o noload.txt, a pasta do autorun.sh seria outro
        # "jogo", e cada .exe do Windows do Wine também (ele mostra pastas ocultas).
        for folder in (autorun.parent, *([out_dir / _WINE_PREFIX] if port.windows else [])):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / NOLOAD).touch()
        for path, data in files.items():
            self._write(path, data)
            path.chmod(0o755)  # executável: o gerenciador de arquivos abre sem perguntar
        self.update_stat("up_to_date" if ready else "created")
        if not ready:
            self.logger.info(f"Launcher made: {name} ({port.program.name})")

    def _warn_orphans(self, out_dir: Path, current: set[str]) -> None:
        """Atalhos nossos cujo jogo não está mais na pasta de ports."""
        if not out_dir.is_dir():
            return
        orphans = sorted(
            p.parent.name
            for p in out_dir.glob("*/autorun.sh")
            if p.parent.name not in current and p.with_name(NOLOAD).is_file()
        )
        if orphans:
            self.logger.warning(
                f"{len(orphans)} launcher(s) in {out_dir} without a game in the folder of "
                f"ports: {', '.join(orphans)}. If you do not use them, delete the .desktop "
                "file and the folder of each one."
            )

    def _write(self, path: Path, data: bytes) -> None:
        """
        Grava um launcher; se já estava igual, nada é tocado.

        Diferente (editado pelo usuário, ou o config ou o programa mudou): o anterior vai para a pasta
        de originais, com um aviso.
        """
        if path.is_file() and path.read_bytes() == data:
            return
        if path.exists():
            self.logger.warning(
                f"{path.parent.name}/{path.name} was different from the file that this step "
                "makes. It was made again, and the old one is in the kept files (emupipeline "
                "trash restore)."
            )
        with atomic_write(
            path,
            discard_existing=lambda old: self.discard(old, reason=("the launcher was made again")),
        ) as tmp:
            tmp.write_bytes(data)

    @staticmethod
    def _executables(port_dir: Path, win_exts: set[str]) -> list[Path]:
        """
        Os que podem abrir o jogo, do preferido ao último, da pasta mais rasa que tem um.

        Linux, script, Windows; em cada grupo, o que tem o nome da pasta vem primeiro.
        Os programas auxiliares ficam no fim.
        """
        wanted = _letters(port_dir.name)
        top = len(port_dir.parts) + 1
        # Um nível por vez: um jogo com o programa na raiz não é percorrido inteiro.
        for depth in range(_INNER_DEPTH + 1):
            found: list[tuple[tuple[bool, int, bool, str], Path]] = []
            for path in walk_files(port_dir, max_depth=depth, include_links=True):
                kind = _kind(path, win_exts) if len(path.parts) == top + depth else None
                if kind is None:
                    continue
                own = _letters(path.stem)
                same = bool(own) and (own in wanted or wanted in own)
                found.append(((bool(_HELPER.search(path.name)), kind, not same, path.name), path))
            if found:
                return [path for _, path in sorted(found)]
        return []


def _kind(path: Path, win_exts: set[str]) -> int | None:
    """0: programa Linux; 1: script, AppImage ou .x86_64; 2: Windows; None: não abre um jogo."""
    if not path.is_file():
        return None
    suffix = path.suffix.lower()
    if suffix in win_exts:
        return 2
    if suffix in _LINUX_EXTS:
        return 1
    try:
        with path.open("rb") as fh:
            head = fh.read(4)
        script = head[:2] == b"#!" and not suffix and bool(path.stat().st_mode & 0o111)
    except OSError:
        return None
    program = head == b"\x7fELF" and not _LIBRARY.search(path.name)
    return 0 if program or script else None


def _letters(name: str) -> str:
    """Só letras e números, em minúsculas: `Meu_Jogo` e `meujogo` são o mesmo nome."""
    return "".join(c for c in name.lower() if c.isalnum())


def _bad_name(name: str) -> str | None:
    """Por que este nome de pasta não cabe num .desktop (None: cabe)."""
    if any(ord(c) < 32 for c in name):
        # Quebra de linha no nome viraria outra linha no .desktop (outro Exec=).
        return "the name has a control character"
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return "the name is not in UTF-8"
    return None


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
