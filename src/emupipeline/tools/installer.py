"""
Instala, atualiza e remove ferramentas externas.

Passos de uma instalação:

  1. descobrir a versão mais nova e o arquivo (sources.latest_release);
  2. baixar para o cache do usuário (~/.cache/emupipeline/downloads);
  3. conferir o checksum quando a fonte publica um (SHA-256 ou SHA-512);
  4. extrair numa pasta temporária dentro do destino (tar, zip, .tgz do npm,
     AppImage extraído com --appimage-extract, então não precisa de FUSE);
  5. rodar o programa extraído (--version; sem isso, conferir que é ELF ou
     script executável). Falhou: nada muda e a versão anterior continua;
  6. mover para <destino>/<ferramenta>/<versão>/ e trocar o link `current`
     de uma vez (a versão anterior fica, para voltar atrás);
  7. criar os links em bin/ (/usr/local/bin ou ~/.local/bin). Um arquivo que
     não foi criado pelo EmuPipeline nunca é substituído;
  8. registrar em installed.json. Falhou: `current` volta para a anterior.

Extração segura: caminhos absolutos, "..", e links para fora da pasta são recusados.
"""

from __future__ import annotations

import contextlib
import json
import os
import posixpath
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.exec import run as run_program
from emupipeline.core.hashing import file_digest, file_sha256
from emupipeline.tools.locate import (
    INSTALLED_FILE,
    LOCK_FILE,
    read_installed,
    read_version,
    version_ge,
)
from emupipeline.tools.manifest import DataPack, ToolSpec, get_tool
from emupipeline.tools.sources import (
    Release,
    SourceError,
    checksum_from_list,
    download_file,
    fetch_text,
    latest_release,
    pinned_release,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from emupipeline.tools.prefix import Prefix

KEEP_VERSIONS = 2  # a atual e a anterior


class InstallError(RuntimeError):
    """A instalação falhou. A mensagem explica o motivo e o que fazer."""


# Python 3.11.0–3.11.3 não tem os filtros do tarfile (data_filter): ali a validação
# dos membros em _safe_untar é a única proteção. Uma constante, para o teste simular.
_TAR_FILTERS = hasattr(tarfile, "data_filter")


def cache_dir() -> Path:
    """Pasta de downloads (~/.cache/emupipeline/downloads ou $XDG_CACHE_HOME/…)."""
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "emupipeline" / "downloads"


@dataclass
class Plan:
    """O que uma instalação vai fazer (mostrado antes de confirmar)."""

    tool: ToolSpec
    release: Release
    dest: Path
    links: list[tuple[Path, str]] = field(default_factory=list)  # (link, binário)
    conflicts: list[str] = field(default_factory=list)
    installed_version: str | None = None
    installed_checksum: str | None = None  # "algo:hex" gravado em installed.json
    installed_url: str | None = None
    installed_size: int | None = None
    pin_version: str | None = None  # versão testada, quando `release` é o pin

    @property
    def same_build(self) -> bool:
        """
        O instalado é este mesmo arquivo: mesma versão e mesmo checksum.

        Sem checksum dos dois lados, mesma URL e mesmo tamanho (quando os dois são
        conhecidos): builds como o ffmpeg master-latest mudam sem mudar a versão.
        """
        rel = self.release
        if self.installed_version != rel.version:
            return False
        if rel.checksum and self.installed_checksum:
            return self.installed_checksum == f"{rel.checksum[0]}:{rel.checksum[1]}"
        if self.installed_url is None:
            return True  # registro antigo, sem a origem: só a versão para comparar
        sizes_known = self.installed_size is not None and rel.size is not None
        return self.installed_url == rel.url and (
            not sizes_known or self.installed_size == rel.size
        )

    @property
    def newer_than_pin(self) -> bool:
        """O instalado é mais novo que a versão testada que seria instalada (fica)."""
        have, pin = self.installed_version, self.pin_version
        if not have or not pin or have == pin:
            return False
        return version_ge(have, pin) and not version_ge(pin, have)

    @property
    def up_to_date(self) -> bool:
        """Nada a fazer: já é este arquivo, ou o instalado é mais novo que o pin."""
        return self.same_build or self.newer_than_pin

    def to_dict(self) -> dict[str, Any]:
        """Representação para JSON (painel e --json)."""
        return {
            "tool": self.tool.id,
            "label": self.tool.label,
            **self.release.to_dict(),
            "dest": str(self.dest),
            "links": [str(link) for link, _ in self.links],
            "conflicts": self.conflicts,
            "installed_version": self.installed_version,
            "up_to_date": self.up_to_date,
            "newer_than_pin": self.newer_than_pin,
        }


@dataclass
class InstallResult:
    """Resultado de uma instalação."""

    tool_id: str
    version: str
    path: Path
    links: list[str]
    skipped_links: list[str]
    detected_version: str | None
    status: str = "installed"  # installed | up_to_date | newer_than_pin


Event = dict[str, Any]


class Installer:
    """Instala ferramentas num destino (system ou user)."""

    def __init__(
        self,
        prefix: Prefix,
        *,
        on_event: Callable[[Event], None] | None = None,
        downloads: Path | None = None,
        latest: bool = False,
        allow_unverified: bool = False,
    ) -> None:
        self.prefix = prefix
        self.on_event = on_event
        self.downloads = downloads or cache_dir()
        # D4: por padrão, a versão testada do manifesto. `latest` busca a mais nova.
        self.latest = latest
        # Sem checksum publicado só com autorização explícita (só pelo terminal).
        self.allow_unverified = allow_unverified

    # ── eventos ───────────────────────────────────────────────────────────

    def _emit(self, event_type: str, **data: Any) -> None:
        if self.on_event is not None:
            self.on_event({"type": event_type, **data})

    def _log(self, tool_id: str, msg: str, level: str = "INFO") -> None:
        self._emit("log", tool=tool_id, level=level, msg=msg)

    # ── registro ──────────────────────────────────────────────────────────

    def installed(self) -> dict[str, Any]:
        """installed.json deste destino."""
        return read_installed(self.prefix.root)

    def _save_installed(self, data: dict[str, Any]) -> None:
        path = self.prefix.root / INSTALLED_FILE
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    # ── plano ─────────────────────────────────────────────────────────────

    def plan(self, tool_id: str, release: Release | None = None) -> Plan:
        """
        Descobre a versão e o que será criado, sem baixar nada.

        Raises:
            SourceError: sem fonte ou fonte fora do ar.
        """
        tool = get_tool(tool_id)
        if release is None and not self.latest:
            release = pinned_release(tool)
        release = release or latest_release(tool)
        entry = self.installed()["tools"].get(tool.id)
        entry = entry if isinstance(entry, dict) else {}
        size = entry.get("size")
        pin = tool.pinned
        plan = Plan(
            tool=tool,
            release=release,
            dest=self.prefix.root / tool.id / _safe(release.version),
            installed_version=entry.get("version"),
            installed_checksum=entry.get("checksum"),
            installed_url=entry.get("source_url"),
            installed_size=size if isinstance(size, int) else None,
            pin_version=(
                pin.version
                if pin is not None and (release.version, release.url) == (pin.version, pin.url)
                else None
            ),
        )
        for binary in tool.binaries:
            link = self.prefix.bin_dir / binary.name
            plan.links.append((link, binary.name))
            if (link.exists() or link.is_symlink()) and not self._owns(link):
                plan.conflicts.append(
                    f"{link} exists and EmuPipeline did not make it; it will not be replaced."
                )
        return plan

    def _owns(self, link: Path) -> bool:
        """O link aponta para dentro da pasta gerenciada?"""
        if not link.is_symlink():
            return False
        target = link.readlink()
        if not target.is_absolute():
            target = link.parent / target
        try:
            target.resolve(strict=False).relative_to(self.prefix.root.resolve(strict=False))
        except ValueError:
            return False
        return True

    # ── instalação ────────────────────────────────────────────────────────

    def install(
        self, tool_id: str, *, force: bool = False, release: Release | None = None
    ) -> InstallResult:
        """
        Instala (ou atualiza) uma ferramenta.

        Raises:
            InstallError: falha com explicação (rede, checksum, permissão, arquivo inesperado).
        """
        try:
            plan = self.plan(tool_id, release)
        except SourceError as exc:
            raise InstallError(str(exc)) from exc
        tool, rel = plan.tool, plan.release
        current = self.prefix.root / tool.id / "current"
        if plan.up_to_date and current.exists() and not force:
            entry = self.installed()["tools"][tool.id]
            if plan.newer_than_pin:
                self._log(
                    tool.id,
                    f"{tool.label} {plan.installed_version} is newer than the tested version "
                    f"({rel.version}); kept. Use --force to go back to the tested version.",
                )
            else:
                self._log(tool.id, f"{tool.label} {rel.version} is installed already.")
            return InstallResult(
                tool.id,
                str(plan.installed_version),
                current,
                entry.get("links", []),
                [],
                entry.get("detected_version"),
                status="newer_than_pin" if plan.newer_than_pin else "up_to_date",
            )
        if self.prefix.needs_root:
            raise InstallError(
                f"No permission to write in {self.prefix.root} or {self.prefix.bin_dir}. Use "
                "the destination of the user (--prefix user) or run as root."
            )

        self._emit("start", tool=tool.id, version=rel.version, url=rel.url)
        archive = self._download(rel)
        self._verify(rel, archive)

        tool_dir = self.prefix.root / tool.id
        tool_dir.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=tool_dir))
        try:
            self._log(tool.id, "Extracting…")
            self._emit("phase", tool=tool.id, phase="extract")
            self._extract(rel, archive, staging)
            binaries = self._find_binaries(tool, staging)
            for pack in tool.data:
                self._install_pack(tool, pack, staging)
            if tool.slim:
                staging, binaries = _slim(staging, binaries, tool_dir)
            # Antes de trocar `current`: um programa que não roda não substitui o que roda.
            detected = self._smoke_test(tool, staging / binaries[tool.primary.name])
            final = tool_dir / _safe(rel.version)
            aside = self._replace_dir(staging, final)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise

        links, skipped = self._activate_folder(
            tool, rel, archive, (final, aside), binaries, detected
        )
        self._prune(tool_dir, keep=final.name)
        self._emit(
            "done",
            tool=tool.id,
            version=rel.version,
            detected_version=detected,
            links=links,
            skipped_links=skipped,
        )
        return InstallResult(tool.id, rel.version, final, links, skipped, detected)

    def _activate_folder(
        self,
        tool: ToolSpec,
        rel: Release,
        archive: Path,
        folders: tuple[Path, Path | None],
        binaries: dict[str, str],
        detected: str | None,
    ) -> tuple[list[str], list[str]]:
        """
        Ativa a pasta nova; a que existia antes com o mesmo nome (`aside`) só sai depois.

        Falhou: a pasta nova sai e a anterior volta ao lugar (ou nada fica, se não havia).
        """
        final, aside = folders
        try:
            links, skipped = self._activate(tool, rel, archive, final, binaries, detected)
        except BaseException:
            shutil.rmtree(final, ignore_errors=True)
            if aside is not None:
                aside.replace(final)
            raise
        if aside is not None:
            shutil.rmtree(aside, ignore_errors=True)
        return links, skipped

    def _activate(
        self,
        tool: ToolSpec,
        rel: Release,
        archive: Path,
        final: Path,
        binaries: dict[str, str],
        detected: str | None,
    ) -> tuple[list[str], list[str]]:
        """Troca `current`, cria os links e registra; falhou, volta para a anterior."""
        current = self.prefix.root / tool.id / "current"
        previous = str(current.readlink()) if current.is_symlink() else None
        old_entry = self.installed()["tools"].get(tool.id)
        old_lock = self._read_lock().get(tool.id)
        _switch_symlink(current, final.name)
        try:
            links, skipped = self._link_binaries(tool, binaries)
            data = self.installed()
            data["tools"][tool.id] = {
                "version": rel.version,
                "dir": final.name,
                "binaries": binaries,
                "links": links,
                "source_url": rel.url,
                "size": rel.size,
                "checksum": f"{rel.checksum[0]}:{rel.checksum[1]}" if rel.checksum else None,
                "detected_version": detected,
                "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "pinned": tool.pinned is not None and rel.version == tool.pinned.version,
            }
            self._write_lock(tool.id, rel, archive)
            self._save_installed(data)
        except BaseException as exc:
            self._switch_back(tool, current, previous, old_entry, old_lock)
            if isinstance(exc, OSError):
                raise InstallError(
                    f"Cannot record the installation ({exc}). The version before it stays in use."
                ) from exc
            raise
        return links, skipped

    def remove(self, tool_id: str) -> bool:
        """Remove uma ferramenta instalada pelo EmuPipeline neste destino. False se não havia."""
        tool = get_tool(tool_id)
        data = self.installed()
        entry = data["tools"].pop(tool.id, None)
        tool_dir = self.prefix.root / tool.id
        if entry is None and not tool_dir.exists():
            return False
        if self.prefix.needs_root:
            raise InstallError(f"No permission to remove from {self.prefix.root}.")
        for binary in tool.binaries:
            link = self.prefix.bin_dir / binary.name
            if self._owns(link):
                link.unlink()
        shutil.rmtree(tool_dir, ignore_errors=True)
        self._save_installed(data)
        self._emit("removed", tool=tool.id)
        return True

    # ── etapas ────────────────────────────────────────────────────────────

    def _download(self, rel: Release) -> Path:
        dest = self.downloads / rel.tool_id / rel.filename
        self._log(rel.tool_id, f"Downloading {rel.url}")

        def progress(done: int, total: int) -> None:
            self._emit("progress", tool=rel.tool_id, phase="download", done=done, total=total)

        try:
            return download_file(rel.url, dest, size_hint=rel.size, on_progress=progress)
        except SourceError as exc:
            raise InstallError(str(exc)) from exc

    def _read_lock(self) -> dict[str, Any]:
        """tools.lock.json deste destino ({} se não existe ou não se lê)."""
        path = self.prefix.root / LOCK_FILE
        try:
            lock = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, ValueError):
            lock = {}
        return lock if isinstance(lock, dict) else {}

    def _save_lock(self, lock: dict[str, Any]) -> None:
        path = self.prefix.root / LOCK_FILE
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(lock, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def _write_lock(self, tool_id: str, rel: Release, archive: Path) -> None:
        """tools.lock.json: o SHA-256 do que foi instalado (para conferir depois)."""
        lock = self._read_lock()
        lock[tool_id] = {
            "version": rel.version,
            "url": rel.url,
            "sha256": file_sha256(archive) if archive.exists() else None,
            "verified": rel.checksum is not None or rel.checksum_url is not None,
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        self._save_lock(lock)

    def _verify(self, rel: Release, archive: Path) -> None:
        checksum = rel.checksum
        if checksum is None and rel.checksum_url:
            try:
                expected = checksum_from_list(fetch_text(rel.checksum_url), rel.filename)
            except SourceError as exc:
                raise InstallError(f"Cannot download the list of checksums: {exc}") from exc
            if expected is None:
                raise InstallError(f"{rel.filename} is not in the published list of checksums.")
            checksum = ("sha256", expected)
        if checksum is None:
            if not self.allow_unverified:
                archive.unlink(missing_ok=True)
                raise InstallError(
                    f"{rel.filename}: the source does not publish a checksum and this is not "
                    "the tested version. It was not installed. In the terminal, use "
                    "--allow-unverified to accept it, or install with the package manager of "
                    "the system."
                )
            self._log(
                rel.tool_id, "No published checksum: installed with --allow-unverified.", "WARNING"
            )
            return
        algo, expected = checksum
        if file_digest(archive, algo) != expected:
            archive.unlink(missing_ok=True)
            raise InstallError(
                f"The checksum is not correct for {rel.filename} ({algo}). The file was "
                "deleted. Try again. If this occurs again, the source possibly has a "
                "problem."
            )
        self._log(rel.tool_id, f"Checksum {algo.upper()} is correct.")

    def _install_pack(self, tool: ToolSpec, pack: DataPack, staging: Path) -> None:
        """Baixa o pacote de dados fixado, confere o SHA-256 e copia a pasta `member`."""
        rel = Release(
            tool_id=tool.id,
            version="data",
            url=pack.url,
            filename=pack.filename,
            format="zip",
            checksum=("sha256", pack.sha256),
        )
        archive = self._download(rel)
        self._verify(rel, archive)
        with tempfile.TemporaryDirectory(prefix=".pack-", dir=staging.parent) as tmp:
            _safe_unzip(archive, Path(tmp))
            found = sorted(
                (p for p in Path(tmp).rglob(pack.member) if p.is_dir()),
                key=lambda p: len(p.parts),
            )
            if not found:
                raise InstallError(
                    f"{pack.filename} does not contain the folder '{pack.member}'. The format "
                    "of the package possibly changed; tell the project."
                )
            shutil.copytree(found[0], staging / pack.dest)
        self._log(tool.id, f"Data installed: {pack.dest}/ ({pack.filename}).")

    def _extract(self, rel: Release, archive: Path, dest: Path) -> None:
        if rel.format in ("tar", "npm"):
            _safe_untar(archive, dest)
        elif rel.format == "zip":
            _safe_unzip(archive, dest)
        elif rel.format == "appimage":
            self._extract_appimage(rel, archive, dest)
        else:
            raise InstallError(f"Unknown file format: {rel.format}")

    def _extract_appimage(self, rel: Release, archive: Path, dest: Path) -> None:
        target = dest / rel.filename
        shutil.copy2(archive, target)
        target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        try:
            result = run_program([str(target), "--appimage-extract"], cwd=dest, timeout=600)
            extracted = dest / "squashfs-root" / "AppRun"
            if result.returncode == 0 and extracted.exists():
                target.unlink()
                self._log(rel.tool_id, "AppImage extracted (FUSE is not necessary).")
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
        self._log(
            rel.tool_id,
            "Cannot extract the AppImage; it will be used as it is (it needs FUSE).",
            "WARNING",
        )

    def _find_binaries(self, tool: ToolSpec, root: Path) -> dict[str, str]:
        """Caminho (relativo a `root`) de cada executável da ferramenta."""
        found: dict[str, str] = {}
        files = [p for p in root.rglob("*") if p.is_file() and not p.is_symlink()]
        apprun = root / "squashfs-root" / "AppRun"
        appimages = [p for p in files if p.suffix.lower() == ".appimage"]
        for binary in tool.binaries:
            names = {binary.name, *binary.aliases}
            candidates = sorted(
                (p for p in files if p.name in names), key=lambda p: len(p.relative_to(root).parts)
            )
            if len(tool.binaries) == 1 and apprun.exists():
                # AppImage extraído: só o AppRun prepara bibliotecas e configuração;
                # o binário de usr/bin sozinho roda sem elas (ex.: ImageMagick).
                candidates = [apprun]
            elif not candidates and len(tool.binaries) == 1 and appimages:
                candidates = appimages
            if not candidates:
                raise InstallError(
                    f"The downloaded file does not contain the program '{binary.name}'. The "
                    "format of the release possibly changed; tell the project."
                )
            path = candidates[0]
            path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            found[binary.name] = path.relative_to(root).as_posix()
        return found

    def _replace_dir(self, staging: Path, final: Path) -> Path | None:
        """
        Põe `staging` no lugar de `final`; devolve onde ficou a pasta que já existia.

        A anterior (reinstalar a mesma versão, ou voltar a uma guardada) não é apagada
        aqui: quem chama apaga depois de ativar a nova, ou a devolve se a ativação falhar.
        """
        aside = None
        if final.exists():
            aside = Path(tempfile.mkdtemp(prefix=f".old-{final.name}-", dir=final.parent))
            aside.rmdir()
            final.replace(aside)
        try:
            staging.replace(final)
        except BaseException:
            if aside is not None:
                aside.replace(final)
            raise
        final.chmod(0o755)
        return aside

    def _link_binaries(
        self, tool: ToolSpec, binaries: dict[str, str]
    ) -> tuple[list[str], list[str]]:
        self.prefix.bin_dir.mkdir(parents=True, exist_ok=True)
        links: list[str] = []
        skipped: list[str] = []
        current = self.prefix.root / tool.id / "current"
        for name, rel in binaries.items():
            link = self.prefix.bin_dir / name
            if (link.exists() or link.is_symlink()) and not self._owns(link):
                skipped.append(str(link))
                self._log(
                    tool.id, f"{link} was not replaced: EmuPipeline did not make it.", "WARNING"
                )
                continue
            _switch_symlink(link, str(current / rel))
            links.append(str(link))
        return links, skipped

    def _switch_back(
        self,
        tool: ToolSpec,
        current: Path,
        previous: str | None,
        old_entry: Any,
        old_lock: Any,
    ) -> None:
        """
        Desfaz a troca de `current`, dos links e do lock depois de uma falha ao registrar.

        A pasta da versão fica com quem chama (`install`): só ele sabe se ela já existia.
        """
        if previous is None:
            current.unlink(missing_ok=True)
        else:
            _switch_symlink(current, previous)
        with contextlib.suppress(OSError, ValueError):
            lock = self._read_lock()
            if old_lock is None:
                lock.pop(tool.id, None)
            else:
                lock[tool.id] = old_lock
            self._save_lock(lock)
        old_binaries = old_entry.get("binaries") if isinstance(old_entry, dict) else None
        with contextlib.suppress(Exception):
            if isinstance(old_binaries, dict):
                self._link_binaries(tool, old_binaries)
            else:
                for binary in tool.binaries:
                    link = self.prefix.bin_dir / binary.name
                    if self._owns(link):
                        link.unlink()

    def _smoke_test(self, tool: ToolSpec, path: Path) -> str | None:
        """
        Confere que o programa extraído roda, antes de ele virar o `current`.

        Com `version_args`, ele precisa responder a versão. Sem (programas que só
        mostram a ajuda), basta ser um arquivo executável ELF ou um script.

        Raises:
            InstallError: o programa não é executável ou não respondeu.
        """
        problem = _not_runnable(path)
        if problem is not None:
            raise InstallError(
                f"{tool.label}: the downloaded file {problem}. It was not installed; the "
                "version before it stays in use. Tell the project."
            )
        version = read_version(tool, path)
        if version:
            self._log(tool.id, f"{tool.label} answered: version {version}.")
        elif tool.version_args:
            raise InstallError(
                f"{tool.label}: the downloaded program did not answer to "
                f"'{' '.join(tool.version_args)}'. It was not installed; the version before "
                "it stays in use. Tell the project."
            )
        return version

    def _prune(self, tool_dir: Path, keep: str) -> None:
        """Apaga versões antigas, mantendo a atual e a anterior."""
        versions = sorted(
            (
                p
                for p in tool_dir.iterdir()
                if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")
            ),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        kept = [p for p in versions if p.name == keep]
        others = [p for p in versions if p.name != keep]
        for old in others[KEEP_VERSIONS - len(kept) :]:
            shutil.rmtree(old, ignore_errors=True)


# ---------------------------------------------------------------------------
# Utilidades de arquivo
# ---------------------------------------------------------------------------


def _safe(version: str) -> str:
    """Nome de pasta seguro para uma versão."""
    cleaned = "".join(c if c.isalnum() or c in "._-" else "_" for c in version).strip("._")
    return cleaned or "latest"


def _slim(staging: Path, binaries: dict[str, str], tool_dir: Path) -> tuple[Path, dict[str, str]]:
    """Nova pasta só com os executáveis (em bin/) e os arquivos de licença."""
    slim = Path(tempfile.mkdtemp(prefix=".slim-", dir=tool_dir))
    try:
        (slim / "bin").mkdir()
        kept: dict[str, str] = {}
        for name, rel in binaries.items():
            shutil.copy2(staging / rel, slim / "bin" / name)
            kept[name] = f"bin/{name}"
        for lic in staging.rglob("*"):
            if lic.is_file() and lic.name.upper().startswith(("LICENSE", "COPYING")):
                shutil.copy2(lic, slim / lic.name)
                break
    except BaseException:
        shutil.rmtree(slim, ignore_errors=True)
        raise
    shutil.rmtree(staging, ignore_errors=True)
    return slim, kept


def _not_runnable(path: Path) -> str | None:
    """Por que `path` não pode ser um executável (None: é ELF ou script executável)."""
    try:
        if not path.is_file():
            return f"is not a file ({path.name})"
        if not os.access(path, os.X_OK):
            return f"cannot be executed ({path.name})"
        with path.open("rb") as fh:
            head = fh.read(5)
    except OSError as exc:
        return f"cannot be read ({exc})"
    if head.startswith(b"#!"):
        return None
    # ELF: assinatura e classe (1 = 32 bits, 2 = 64 bits).
    if head[:4] == b"\x7fELF" and head[4:5] in (b"\x01", b"\x02"):
        return None
    return f"is not a Linux program (ELF) and not a script ({path.name})"


def _switch_symlink(link: Path, target: str) -> None:
    """Cria ou troca um link simbólico de uma vez (sem janela sem link)."""
    tmp = link.with_name(f".{link.name}.tmp-{os.getpid()}")
    with contextlib.suppress(FileNotFoundError):
        tmp.unlink()
    tmp.symlink_to(target)
    tmp.replace(link)


def _inside(base: Path, target: Path) -> bool:
    try:
        target.resolve(strict=False).relative_to(base.resolve(strict=False))
    except ValueError:
        return False
    return True


def _safe_untar(archive: Path, dest: Path) -> None:  # noqa: C901 — cada recusa é uma regra de segurança com teste próprio
    try:
        with tarfile.open(archive) as tar:
            members = []
            links: set[str] = set()
            seen: dict[str, bool] = {}  # nome normalizado → é pasta
            for m in tar.getmembers():
                target = dest / m.name
                # Dois membros com o mesmo nome: o segundo sobrescreveria o primeiro
                # (ou o alvo de um link físico). Só pasta repetida é inofensiva.
                norm = os.path.normpath(m.name)
                if norm in seen and not (seen[norm] and m.isdir()):
                    raise InstallError(f"File refused: the name is there two times ({m.name}).")
                seen[norm] = m.isdir()
                # "a -> ." e depois "a/l -> ..": cada link sozinho fica dentro, mas o
                # segundo passa pelo primeiro e sai. Nada pode ficar dentro de um link.
                parents = Path(m.name).parents
                if any(str(parent) in links for parent in parents):
                    raise InstallError(f"File refused: the path is in a link ({m.name}).")
                if m.issym() or m.islnk():
                    links.add(str(Path(m.name)))
                if m.name.startswith("/") or not _inside(dest, target):
                    raise InstallError(f"File refused: the path is not in the folder ({m.name}).")
                # Link simbólico: relativo à pasta do membro. Link físico: relativo à
                # raiz do arquivo (é assim que o tarfile o cria).
                link_target = target.parent / m.linkname if m.issym() else dest / m.linkname
                if (m.issym() or m.islnk()) and not _inside(dest, link_target):
                    raise InstallError(f"File refused: the link goes out of the folder ({m.name}).")
                if m.isdev():
                    continue
                members.append(m)
            if _TAR_FILTERS:
                tar.extractall(dest, members=members, filter="data")  # noqa: S202 — membros validados acima (sem .. nem links para fora)
            else:  # Python 3.11.0–3.11.3: sem filtros; a validação acima é a proteção
                tar.extractall(dest, members=members)  # noqa: S202 — membros validados acima (sem .. nem links para fora)
    except tarfile.TarError as exc:
        raise InstallError(f"The .tar file is not valid: {exc}") from exc


def _safe_unzip(archive: Path, dest: Path) -> None:
    try:
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                name = info.filename
                if name.startswith("/") or not _inside(dest, dest / name):
                    raise InstallError(f"File refused: the path is not in the folder ({name}).")
                # "a/../b" fica dentro, mas o zipfile grava "a/b": o nome conferido
                # tem que ser o nome gravado.
                if posixpath.normpath(name) != name.rstrip("/"):
                    raise InstallError(f"File refused: the name is not normalized ({name}).")
                target = Path(zf.extract(info, dest))
                mode = (info.external_attr >> 16) & 0o777
                if mode and not info.is_dir():
                    # zipfile não guarda as permissões; aplica as do arquivo original,
                    # sem escrita para o grupo e os outros (nada gravável por todos em /opt).
                    target.chmod((mode & 0o755) | stat.S_IRUSR | stat.S_IWUSR)
    except zipfile.BadZipFile as exc:
        raise InstallError(f"The .zip file is not valid: {exc}") from exc
