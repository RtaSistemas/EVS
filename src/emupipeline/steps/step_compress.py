"""
Step compress_roms — Compressão de ROMs por sistema (CHD / RVZ / CSO).

Replica o comportamento do EmuDeck: detecta o sistema pelo nome do
subdiretório em paths.input_roms e converte para o formato comprimido
adequado usando chdman, DolphinTool ou maxcso.

Sistemas suportados
-------------------
CHD  : psx / ps2 / dreamcast / saturn / segacd / 3do / neogeocd / pcenginecd /
       pcfx / amigacd32 / cdtv / cdimono1
RVZ  : gc / wii / primehacks
CSO  : psp (ou ZSO, ou CHD)

O nome da pasta passa por `catalog.systems` (ps1 → psx, gamecube → gc, megacd → segacd)
e pelos apelidos do usuário em `catalog.system_aliases`.

Listas de discos (.m3u): quando o disco citado deu lugar ao comprimido, a linha passa a
citar o comprimido (a lista anterior vai para a pasta de originais).

Configuração (seção compress)
--------------------------------------------
compress:
  delete_original: false        # apaga original após sucesso
  output_dir: ""                # "" = in-place; caminho = diretório separado
  rvz_compression: "zstd"       # zstd | bzip2 | lzma | lzma2 | none
  rvz_level: 5                  # 1–9
  psp_format: "cso"             # cso | zso | chd
  dvd_codec: "zstd"             # zstd | chdman (padrão do chdman: menor e bem mais lento)
"""

from __future__ import annotations

import logging
import re
import tempfile
import time
import unicodedata
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.catalog.systems import readable, system_for_folder
from emupipeline.core import limits, verify
from emupipeline.core.context import reverify_requested
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.progress import human_duration, size_change
from emupipeline.core.registry import register
from emupipeline.core.step_interface import After, StepMeta
from emupipeline.core.transaction import partial_path
from emupipeline.core.trash import TrashError
from emupipeline.tools.locate import binary_path, missing_tool

if TYPE_CHECKING:
    from collections.abc import Iterator

# Sistema (nome de catalog.systems) → (formato_saída, extensões_de_entrada_aceitas)
_SYSTEM_MAP: dict[str, tuple[str, list[str]]] = {
    # CHD — imagens de CD/DVD
    "psx": ("chd", [".iso", ".bin", ".cue"]),
    "ps2": ("chd", [".iso", ".bin", ".cue"]),
    "dreamcast": ("chd", [".gdi", ".iso", ".cue"]),
    "saturn": ("chd", [".iso", ".bin", ".cue"]),
    "segacd": ("chd", [".iso", ".bin", ".cue"]),
    "3do": ("chd", [".iso", ".bin", ".cue"]),
    "neogeocd": ("chd", [".iso", ".bin", ".cue"]),
    "pcenginecd": ("chd", [".iso", ".bin", ".cue"]),
    "pcfx": ("chd", [".iso", ".bin", ".cue"]),
    "amigacd32": ("chd", [".iso", ".bin", ".cue"]),
    "cdtv": ("chd", [".iso", ".bin", ".cue"]),
    "cdimono1": ("chd", [".iso", ".bin", ".cue"]),  # CD-i: a pasta do ES-DE e a do catálogo
    "cdi": ("chd", [".iso", ".bin", ".cue"]),
    # RVZ — GameCube / Wii
    "gc": ("rvz", [".iso", ".gcm", ".gcz"]),
    "wii": ("rvz", [".iso", ".wbfs", ".gcz"]),
    "primehacks": ("rvz", [".iso", ".wbfs", ".gcz"]),  # Metroid Prime do Wii, no EmuDeck
    # CSO / ZSO — PSP
    "psp": ("cso", [".iso"]),
}

# Imagens de disco que o `chdman createcd` não lê (D13: nada de conversor paralelo).
# Sozinhas, falhariam a cada execução e disparariam o disjuntor; entram no resumo
# como `skipped_unsupported`. Citadas por um CUE (FILE "x.img" BINARY) vão pelo CUE.
_CHD_UNREADABLE = frozenset({".img", ".mdf", ".pbp", ".cdi"})

# Com um destes, uma pasta de sistema desconhecido é avisada (.bin também é cartucho).
_DISC_EXTS = frozenset({".iso", ".cue", ".gdi", ".gcm", ".wbfs", ".gcz", ".cdi", ".mdf"})

_NAMES = 15  # nomes citados no aviso

_ARCHIVES = frozenset({".zip", ".7z", ".rar"})

_RVZ_BLOCK = "131072"  # 128 KiB: o valor sugerido pelo dolphin-tool para RVZ
_COMPRESSED_EXTS = (".chd", ".rvz", ".cso", ".zso")

# Já comprimidos, e as listas de discos (que o step atualiza): não são citados.
_NOT_DISCS = (*_COMPRESSED_EXTS, ".m3u")

# ISO destes sistemas é DVD (`chdman createdvd`); os jogos deles em CD vêm em CUE/BIN.
_DVD_ISO_SYSTEMS = frozenset({"ps2", "psp"})

_PSP_HUNK = "2048"  # um setor por bloco: o PPSSPP lê o UMD aos pedaços, sem descomprimir mais

_SECTOR = 2048
_RAW_SECTOR = 2352
_CD_SECTORS = (_SECTOR, 2336, _RAW_SECTOR)  # tamanhos de setor que o createcd aceita numa ISO
_RAW_SYNC = b"\0" + b"\xff" * 10 + b"\0"  # começo de todo setor de dados bruto
_ISO9660 = slice(16 * _SECTOR + 1, 16 * _SECTOR + 6)  # onde fica o "CD001"
_UTF8_BOM = b"\xef\xbb\xbf"

# Marcas no começo de um disco de Wii (0x18) e de GameCube (0x1c); e as de WBFS e GCZ,
# que o dolphin-tool também reconhece com a extensão .iso.
_WII_MAGIC = bytes.fromhex("5d1c9ea3")
_GC_MAGIC = bytes.fromhex("c2339f3d")
_DOLPHIN_CONTAINERS = (b"WBFS", bytes.fromhex("01c00bb1"))


@register
class RomCompressor(WholeRunStep):
    meta = StepMeta(
        id="compress_roms",
        label="Compress ROMs (CHD/RVZ/CSO)",
        group="ROMs & DATs",
        description=(
            "Converts ROMs to the compressed format of each system: CHD "
            "(PS1/PS2/Dreamcast…), RVZ (GameCube/Wii), CSO (PSP)."
        ),
        pipeline_order=25,
        destructive=True,
        needs=("paths.input_roms",),
        after=(
            After("validate_roms", "the DAT lists the original discs, not the compressed files"),
            After("rom_manager", "the DAT lists the original discs, not the compressed files"),
        ),
    )
    default_skip_hints = {
        "skipped_exists": (
            "the compressed file exists. To check it and make the bad ones again: "
            "--reverify. If it is from a different disc with the same name, change the name "
            "of this one. The originals stay: delete_original is only for files that this "
            "run compresses"
        ),
    }
    default_stat_labels = {
        "skipped_bad_disc": "not complete discs (empty, cut, no track, BIOS…)",
        "skipped_unsupported": "formats that chdman does not read (skipped)",
        "playlists_updated": "lists of discs (.m3u) updated",
    }

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("RomCompressor", mode=mode, audit=audit)

    def _missing_tools(
        self,
        work: list[tuple[Path, Path, str, str]],
        available: dict[str, str | None],
        bin_names: dict[str, str],
        reverify: bool,
    ) -> bool:
        """
        D13: há ROM que precisa de uma ferramenta que falta? Então o step para, com a instrução.

        Uma linha ERROR por ferramenta, antes de qualquer arquivo (em todo modo); a ROM
        já comprimida só precisa da ferramenta para ser conferida de novo (--reverify).
        """
        recheck = reverify and self._mode == ExecutionMode.NORMAL
        blocked: dict[str, list[str]] = {}
        for _, dest, fmt, system_name in work:
            if available[fmt] is None and (recheck or not dest.exists()):
                blocked.setdefault(fmt, []).append(system_name)
        for fmt, systems in sorted(blocked.items()):
            self.update_stat("skipped_no_bin", len(systems))
            self.logger.error(
                f"{len(systems)} ROM(s) in {', '.join(sorted(set(systems)))} need "
                f"{bin_names[fmt]}; nothing was compressed. {missing_tool(bin_names[fmt])}"
            )
        return bool(blocked)

    def _note_loose_discs(self, root: Path) -> None:
        """Discos soltos na raiz: sem a pasta do sistema, não dá para saber o formato."""
        loose = [p.name for p in self.walk(root, recursive=False) if p.suffix.lower() in _DISC_EXTS]
        if loose:
            more = f" and {len(loose) - _NAMES} more" if len(loose) > _NAMES else ""
            self.notes.append(
                f"Loose in {root}, not in the folder of a system (psx, gc…), not compressed: "
                f"{', '.join(loose[:_NAMES])}{more}"
            )

    def _note_formats(self, system: str, ignored: Counter[str]) -> None:
        """Diz os formatos da pasta de um sistema que este step não comprime."""
        for ext in _NOT_DISCS:
            ignored.pop(ext, None)
        if not ignored:
            return
        kinds = ", ".join(f"{n} {ext}" for ext, n in sorted(ignored.items()))
        hint = " (extract the archives first)" if _ARCHIVES & set(ignored) else ""
        self.notes.append(f"{system}: not compressed by this step: {kinds}{hint}")

    def run(self, **kwargs: Any) -> None:  # noqa: C901, PLR0912, PLR0915 — função longa já existente; dividir pede testes por ramo (pendente)
        self._start_step_metrics()
        compress_cfg = self.config.get("compress")
        delete_original = getattr(compress_cfg, "delete_original", False)
        output_dir_raw = str(getattr(compress_cfg, "output_dir", ""))
        rvz_compression = str(getattr(compress_cfg, "rvz_compression", "zstd"))
        rvz_level = int(getattr(compress_cfg, "rvz_level", 5))
        psp_format = str(getattr(compress_cfg, "psp_format", "cso"))
        verify_level = str(getattr(compress_cfg, "verify_level", "basic"))
        reverify = reverify_requested()

        input_roms = self._resolve_dir(self.config.get("paths", "input_roms"), "Folder of ROMs")
        if input_roms is None:
            return

        # Verifica quais binários estão disponíveis
        available: dict[str, str | None] = {
            "chd": binary_path("chdman"),
            "rvz": binary_path("dolphin-tool"),
            "cso": binary_path("maxcso"),
        }
        bin_names = {"chd": "chdman", "rvz": "dolphin-tool", "cso": "maxcso"}

        # 1) Lista de trabalho (para saber o total e mostrar o andamento)
        work: list[tuple[Path, Path, str, str]] = []  # rom, destino, formato, sistema
        aliases = dict(self.config.get("catalog", "system_aliases", None) or {})
        playlists: list[Path] = []
        unknown: list[str] = []
        folders: list[Path] = []  # pastas em que a varredura não entrou
        self._note_loose_discs(input_roms)
        for sys_dir in sorted(input_roms.iterdir()):
            if not sys_dir.is_dir():
                continue

            system_name = sys_dir.name.lower()  # como o usuário vê (mensagens)
            system = system_for_folder(sys_dir.name, aliases)
            if system not in _SYSTEM_MAP:
                discs = sum(f.suffix.lower() in _DISC_EXTS for f in self.walk(sys_dir))
                if discs:
                    unknown.append(f"{sys_dir.name} ({discs} disc image(s))")
                continue

            fmt, src_exts = _SYSTEM_MAP[system]
            cd_folder = fmt == "chd"  # não o PSP: lá, .pbp é jogo da PSN
            if fmt == "cso" and psp_format == "chd":
                fmt = "chd"
            out_base: Path = Path(output_dir_raw) / sys_dir.name if output_dir_raw else sys_dir

            files = list(self.walk(sys_dir, on_skip=folders.append))
            ignored: Counter[str] = Counter()
            if not output_dir_raw:  # noutra pasta de saída, a lista daqui continua valendo
                playlists += [f for f in files if f.suffix.lower() == ".m3u"]
            # Faixas citadas por um CUE/GDI (Redump: "Game (Track 2).bin") entram pelo
            # CUE/GDI; comprimidas sozinhas virariam CHDs quebrados, uma por faixa.
            tracks = {
                t
                for f in files
                if f.suffix.lower() in (".cue", ".gdi")
                for t in self._companions(f)[1:]
            }
            unreadable = 0
            for rom_file in files:
                if rom_file in tracks:
                    continue
                if cd_folder and rom_file.suffix.lower() in _CHD_UNREADABLE:
                    unreadable += 1
                    self.update_stat("skipped_unsupported")
                    continue
                if rom_file.suffix.lower() not in src_exts:
                    ignored[rom_file.suffix.lower() or "no extension"] += 1
                    continue
                # BIN com CUE de mesmo nome: será processado pelo CUE
                if rom_file.suffix.lower() == ".bin" and rom_file.with_suffix(".cue").exists():
                    continue

                ext = "zso" if fmt == "cso" and psp_format == "zso" else fmt
                dest = (out_base / rom_file.relative_to(sys_dir)).with_suffix(f".{ext}")
                work.append((rom_file, dest, fmt, system_name))
            self._note_formats(sys_dir.name, ignored)
            if unreadable:
                self.logger.warning(
                    f"{system_name}: {unreadable} image(s) in a format that chdman does not "
                    f"read ({', '.join(sorted(_CHD_UNREADABLE))}); skipped. Convert them to "
                    "CUE/BIN or GDI."
                )

        if unknown:
            self.logger.warning(f"No format to compress: {', '.join(unknown)}")

        self._note_ignored(input_roms, Counter(), folders)
        # a.iso e a.cue dariam no mesmo a.chd: só um vai, e o outro é citado.
        dest_of = {rom: dest for rom, dest, _, _ in work}
        chosen = set(self.unique_outputs(list(dest_of), dest_of.__getitem__))
        work = [w for w in work if w[0] in chosen]

        if self._missing_tools(work, available, bin_names, reverify):
            self._log_notes(logging.WARNING)
            self._finish_step_metrics()
            return

        if not work:
            self.logger.info("There are no ROMs to compress.")
            self._log_notes(logging.WARNING)
            self._update_playlists(playlists, {})
            self._finish_step_metrics()
            return

        # 2) Processa uma ROM por vez (cada ferramenta já usa vários núcleos)
        if self._metrics is not None:
            self._metrics.files_total = len(work)
        dests = [d for _, d, _, _ in work]
        self.remove_leftovers(dests, dests=dests)
        tracker = self.begin_files(len(work))
        for rom_file, dest, fmt, system_name in work:
            if tracker.tripped is not None or self.cancelled:
                break  # disjuntor (WO-001 T8) ou Cancelar: o motivo vai para o log em end_files()
            if dest.exists():
                if not (reverify and self._mode == ExecutionMode.NORMAL):
                    self.record_file(rom_file, "skipped_exists", detail=str(dest))
                    continue
                checked = verify.disc_image(fmt, dest, rom_file, level=verify_level)
                if checked:
                    self.record_file(rom_file, "skipped_exists", detail=f"checked: {checked}")
                    continue
                self.logger.warning(
                    f"{dest.name} did not pass the check ({checked}); it is made again."
                )
                self.discard(dest, reason=f"did not pass the check: {checked}")
                self.update_stat("reverified_bad")

            # Antes do programa: o chdman gira para sempre em vários destes, e três erros
            # seguidos parariam o lote inteiro (disjuntor).
            dvd = system_for_folder(system_name, aliases) in _DVD_ISO_SYSTEMS
            broken = _disc_problem(rom_file, fmt, dvd=dvd)
            if broken:
                self.logger.warning(f"{rom_file.name}: {broken}. Skipped; nothing was changed.")
                self.record_file(rom_file, "skipped_bad_disc", detail=broken)
                continue

            if self._mode == ExecutionMode.AUDIT:
                self._audit_record(
                    action=f"compress_{fmt}",
                    source=str(rom_file),
                    dest=str(dest),
                    reason=f"system={system_name}",
                )
                self.record_file(rom_file, "audit_recorded")
                continue

            if self._mode == ExecutionMode.DRY_RUN:
                self.logger.info(f"[DRY] {fmt.upper()}: {rom_file.name} → {dest.name}")
                self.record_file(rom_file, "dry_run", detail=f"→ {dest.name}")
                continue

            # NORMAL — cria diretório de saída somente quando necessário
            if output_dir_raw:
                dest.parent.mkdir(parents=True, exist_ok=True)

            tracker.start(str(rom_file))
            before = sum(f.stat().st_size for f in self._companions(rom_file))
            start = time.monotonic()
            # Duas fases (T3): escreve em .emupipeline-partial-game.chd, confere, e só
            # então troca. A extensão final fica no fim: as ferramentas escolhem por ela.
            partial = partial_path(dest)
            partial.unlink(missing_ok=True)
            success = self._compress(
                fmt=fmt,
                src=rom_file,
                dest=partial,
                bin_path=available[fmt],  # type: ignore[arg-type]  # — só entra na lista com binário encontrado
                rvz_compression=rvz_compression,
                rvz_level=rvz_level,
                psp_format=psp_format,
                system=system_for_folder(system_name, aliases),
            )
            # A ISO vai embora: CSO/ZSO conferido só pelo cabeçalho não basta (um maxcso
            # cortado no meio passaria). Descomprime e compara com a origem.
            level = "full" if delete_original and fmt == "cso" else verify_level
            failure = self._check_output(success, fmt, partial, rom_file, level)
            seconds = time.monotonic() - start
            if failure is not None:
                partial.unlink(missing_ok=True)
                self.logger.error(f"{rom_file.name}: {failure}. The original was kept.")
                self.record_file(rom_file, "error", seconds=seconds, detail=failure)
                continue
            partial.replace(dest)
            after = dest.stat().st_size
            self.logger.info(
                f"{rom_file.name}: {size_change(before, after)} in {human_duration(seconds)}"
            )
            self.record_file(
                rom_file,
                "compressed",
                seconds=seconds,
                before=before,
                after=after,
                detail=f"→ {dest.name}",
            )
            # D2: o original só vai para a pasta de originais depois da conferência acima.
            if delete_original:
                self._delete_originals(rom_file, dest)

        # Simulação: os originais ainda estão no lugar, então diz quais vão sair.
        leaving = (
            {src: dest for src, dest, _, _ in work}
            if delete_original and self._mode != ExecutionMode.NORMAL
            else {}
        )
        self._update_playlists(playlists, leaving)
        self.end_files()

    def _update_playlists(self, playlists: list[Path], leaving: dict[Path, Path]) -> None:
        """
        Faz cada .m3u citar o disco comprimido no lugar do original que saiu.

        Só muda a linha cujo arquivo não existe mais (ou está em `leaving`) e que tem o
        comprimido ao lado; vale também para listas que já estavam quebradas.
        """
        for playlist in playlists:
            try:
                old = playlist.read_bytes()
                new = _updated_playlist(old, playlist.parent, leaving)
                if new == old:
                    continue
                if self._mode == ExecutionMode.AUDIT:
                    self._audit_record(
                        action="update_playlist",
                        source=str(playlist),
                        reason="the discs in the list were compressed",
                    )
                    continue
                if self._mode == ExecutionMode.DRY_RUN:
                    self.logger.info(
                        f"[DRY] List of discs: {playlist.name} would point to the new files"
                    )
                    continue
                self.replace_in_place(
                    playlist,
                    playlist,
                    lambda tmp, data=new: tmp.write_bytes(data),  # type: ignore[misc]  # — data fixa o valor desta volta
                    reason="the list points to the compressed discs",
                )
            except (OSError, TrashError) as exc:
                self.update_stat("error")
                self.logger.error(f"{playlist.name}: the list of discs was not updated: {exc}")
                continue
            self.update_stat("playlists_updated")
            self.logger.info(f"List of discs updated: {playlist.name}")

    def _check_output(
        self, success: bool, fmt: str, partial: Path, src: Path, level: str
    ) -> str | None:
        """None se a saída parcial está boa; senão, o motivo (o original fica)."""
        if not success:
            return f"the compression to {fmt.upper()} failed"
        if not partial.exists() or partial.stat().st_size == 0:
            return "the tool stopped without an error, but did not make the file"
        checked = verify.disc_image(fmt, partial, src, level=level)
        if not checked:
            return f"the output did not pass the check: {checked}"
        return None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _compress(  # noqa: PLR0913 — opções nomeadas; um objeto de opções não deixaria mais claro
        self,
        fmt: str,
        src: Path,
        dest: Path,
        bin_path: str,
        rvz_compression: str,
        rvz_level: int,
        psp_format: str,
        system: str = "",
    ) -> bool:
        """Chama a ferramenta de compressão. Retorna True em caso de sucesso."""
        with _tool_input(src, fmt) as source:
            cmd = self._build_cmd(
                fmt, source, dest, bin_path, rvz_compression, rvz_level, psp_format, system=system
            )
            if cmd is None:
                return False

            self.logger.info(f"Compressing [{fmt.upper()}]: {src.name}")
            if fmt != "rvz":
                return self._run_tool(cmd, src, dest)
            with verify.dolphin_user_dir() as user:
                return self._run_tool([*cmd, "-u", user], src, dest)

    def _run_tool(self, cmd: list[str], src: Path, dest: Path) -> bool:
        """Roda a ferramenta com o limite de tempo do config."""
        return self.run_subprocess(
            cmd,
            timeout=limits.seconds(self.config.get("compress").timeout_min),
            limit_key="compress.timeout_min",
            src_name=src.name,
            dest=dest,
        )

    def _build_cmd(  # noqa: PLR0913 — opções nomeadas; um objeto de opções não deixaria mais claro
        self,
        fmt: str,
        src: Path,
        dest: Path,
        bin_path: str,
        rvz_compression: str,
        rvz_level: int,
        psp_format: str,
        system: str = "",
    ) -> list[str] | None:
        """Constrói o comando de compressão para o formato solicitado (sistema: CD × DVD)."""
        if fmt == "chd":
            # CUE ou GDI como entry-point quando BIN/track-files acompanham
            input_file = src
            if src.suffix.lower() == ".bin":
                cue = src.with_suffix(".cue")
                if cue.exists():
                    input_file = cue
            dvd = system in _DVD_ISO_SYSTEMS and input_file.suffix.lower() == ".iso"
            create = "createdvd" if dvd else "createcd"
            cmd = [bin_path, create, "-i", str(input_file), "-o", str(dest)]
            if dvd and system == "psp":
                cmd += ["-hs", _PSP_HUNK]
            if dvd and self.config.get("compress").dvd_codec == "zstd":
                cmd += ["-c", "zstd"]
            return cmd

        if fmt == "rvz":
            return [
                bin_path,
                "convert",
                "-f",
                "rvz",
                "-b",  # obrigatório; sem ele o dolphin-tool recusa
                _RVZ_BLOCK,
                "-c",
                rvz_compression,
                "-l",
                str(rvz_level),
                "-i",
                str(src),
                "-o",
                str(dest),
            ]

        if fmt == "cso":
            if psp_format == "zso":
                return [bin_path, "--format=zso", str(src), "-o", str(dest)]
            return [bin_path, str(src), "-o", str(dest)]

        self.logger.error(f"Unknown compression format: {fmt}")
        return None

    def _companions(self, src: Path) -> list[Path]:
        """O arquivo e os que ele referencia (BINs de um CUE, faixas de um GDI)."""
        companions: list[Path] = [src]

        for name in _sheet_tracks(src):
            track = _find_track(src.parent, name)
            if track is not None and track not in companions:
                companions.append(track)
        return companions

    def _delete_originals(self, src: Path, dest: Path | None = None) -> None:
        """
        Guarda na pasta de originais o original e companions (BINs de um CUE, tracks de um GDI).
        """
        reason = f"compressed to {dest.name}" if dest is not None else "compressed"
        for f in self._companions(src):
            try:
                self.discard(f, reason=reason)
                self.logger.debug(f"Original kept: {f.name}")
            except (OSError, TrashError) as exc:
                self.logger.warning(f"Cannot move {f.name} to the kept files: {exc}")


def _updated_playlist(data: bytes, folder: Path, leaving: dict[Path, Path]) -> bytes:
    """
    O conteúdo de um .m3u com os discos comprimidos (só a extensão de cada linha muda).

    Fim de linha, comentários, BOM e o rótulo do RetroArch (`disco.cue|Nome`) ficam iguais.
    """
    lines = data.decode("utf-8", "surrogateescape").splitlines(keepends=True)
    for i, line in enumerate(lines):
        cited = line.lstrip("\ufeff").split("|", 1)[0].strip()
        if not cited or cited.startswith("#"):
            continue
        disc = folder / cited.replace("\\", "/")
        if not disc.suffix:
            continue
        new = leaving.get(disc)
        if new is None and not disc.exists():
            options = (disc.with_suffix(ext) for ext in _COMPRESSED_EXTS)
            new = next((d for d in options if d.exists()), None)
        if new is not None:
            lines[i] = line.replace(cited, cited[: -len(disc.suffix)] + new.suffix, 1)
    return "".join(lines).encode("utf-8", "surrogateescape")


def _disc_problem(path: Path, fmt: str, *, dvd: bool) -> str:
    """Por que o arquivo não pode ser comprimido (lê só o começo dele), ou vazio."""
    try:
        size = path.stat().st_size
        if size == 0:
            return "is empty"
        suffix = path.suffix.lower()
        if suffix in (".cue", ".gdi", ".bin"):
            return _loose_bin_problem(path) if suffix == ".bin" else _sheet_problem(path)
        if fmt == "rvz":
            return _dolphin_problem(path)
    except OSError as exc:
        return f"cannot read it: {exc}"
    sectors = (_SECTOR,) if dvd else _CD_SECTORS
    if all(size % sector for sector in sectors):
        return "the size is not a full number of sectors (cut, or not an ISO)"
    return ""


def _dolphin_problem(path: Path) -> str:
    """Por que a imagem de GameCube/Wii não serve, ou vazio (.gcz e .wbfs: o dolphin-tool diz)."""
    if path.suffix.lower() not in (".iso", ".gcm"):
        return ""
    with path.open("rb") as fh:
        head = fh.read(0x20)
    if head[0x18:0x1C] == _WII_MAGIC or head[0x1C:] == _GC_MAGIC:
        return ""
    if head.startswith(_DOLPHIN_CONTAINERS):
        return ""
    return "not a GameCube or Wii disc"


def _loose_bin_problem(path: Path) -> str:
    """Por que um .bin sem .cue não pode virar disco, ou vazio."""
    if re.search(r"\(Track \d+\)", path.name, re.IGNORECASE):
        return "it is a track, and the .cue of the disc is not in the folder"
    if '"' in path.name:
        return "the name has quotation marks, and a .cue does not accept them; change the name"
    if _bin_track(path) is None:
        return "not the image of a disc (BIOS?), or cut"
    return ""


def _bin_track(path: Path) -> str | None:
    """O tipo da faixa de dados de um .bin, como num CUE (None: não é um disco de dados)."""
    size = path.stat().st_size
    with path.open("rb") as fh:
        head = fh.read(_ISO9660.stop)
    if size % _RAW_SECTOR == 0 and head.startswith(_RAW_SYNC):
        return {1: "MODE1/2352", 2: "MODE2/2352"}.get(head[15])
    if size % _SECTOR == 0 and head[_ISO9660] == b"CD001":
        return "MODE1/2048"
    return None


@contextmanager
def _tool_input(src: Path, fmt: str) -> Iterator[Path]:
    """
    O arquivo a entregar à ferramenta: o próprio, ou um CUE/GDI que o chdman entenda.

    O chdman gira para sempre com um .bin direto; e, num CUE feito no Windows, não lê o
    que vem com BOM nem acha "JOGO.BIN" quando o arquivo é jogo.bin. A cópia certa fica numa
    pasta temporária, com atalhos para as faixas: nada é escrito na pasta do usuário.
    """
    files: list[tuple[str, Path]] = []
    if fmt == "chd" and src.suffix.lower() == ".bin":
        text = f'FILE "{src.name}" BINARY\n  TRACK 01 {_bin_track(src)}\n    INDEX 01 00:00:00\n'
        files.append((src.name, src))
    else:
        text, files = _fixed_sheet(src)
    if not files:
        yield src
        return
    with tempfile.TemporaryDirectory(prefix="emupipeline-cue-") as tmp:
        suffix = ".gdi" if src.suffix.lower() == ".gdi" else ".cue"
        sheet = Path(tmp) / f"disco{suffix}"
        sheet.write_bytes(text.encode("utf-8", "surrogateescape"))
        for name, track in files:
            link = Path(tmp) / name
            link.parent.mkdir(parents=True, exist_ok=True)
            if not link.is_symlink():  # a mesma faixa pode ser citada duas vezes
                link.symlink_to(track.absolute())
        yield sheet


def _fixed_sheet(sheet: Path) -> tuple[str, list[tuple[str, Path]]]:
    """O CUE/GDI com os nomes como estão no disco, e as faixas; lista vazia se já está certo."""
    if sheet.suffix.lower() not in (".cue", ".gdi"):
        return "", []
    lines, cited = _read_sheet(sheet)
    wrong = sheet.read_bytes().startswith(_UTF8_BOM)
    files: list[tuple[str, Path]] = []
    for index, start, name in cited:
        track = _find_track(sheet.parent, name)
        if track is None:
            continue  # _sheet_problem já barrou
        real = str(track.relative_to(sheet.parent))
        files.append((real, track))
        if real != name:
            wrong = True
            lines[index] = lines[index][:start] + real + lines[index][start + len(name) :]
    return "".join(lines), files if wrong else []


def _sheet_problem(sheet: Path) -> str:
    """Por que o CUE/GDI não pode ser comprimido (faixa que não está na pasta), ou vazio."""
    lines, cited = _read_sheet(sheet)
    if not cited:
        return "names no track (damaged file?)"
    if sheet.suffix.lower() == ".cue" and not any(
        line.split()[:1] == ["TRACK"] for line in (raw.upper() for raw in lines)
    ):
        return "has no TRACK line (damaged file?)"
    found = {name: _find_track(sheet.parent, name) for _, _, name in cited}
    missing = [readable(name) for name, track in found.items() if track is None]
    if missing:
        return f"names {', '.join(missing[:_NAMES])}, which is not in the folder"
    empty = [track.name for track in found.values() if track and track.stat().st_size == 0]
    if empty:
        return f"names {', '.join(empty[:_NAMES])}, which is empty"
    return ""


def _find_track(folder: Path, name: str) -> Path | None:
    """
    O arquivo que um CUE/GDI cita, dentro da pasta dele.

    Sem um de nome idêntico, vale o único que só difere em maiúsculas ou na codificação
    do acento (CUE feito no Windows); com dois assim, nenhum.
    """
    track = folder / name
    if Path(name).is_absolute() or ".." in Path(name).parts:
        return None
    if track.is_file():
        return track
    try:
        same = [p for p in track.parent.iterdir() if _name_key(p.name) == _name_key(track.name)]
    except OSError:
        return None
    return same[0] if len(same) == 1 and same[0].is_file() else None


def _name_key(name: str) -> str:
    """Nome para comparar sem ligar para maiúsculas nem para a codificação do acento."""
    return unicodedata.normalize("NFC", readable(name)).casefold()


def _sheet_tracks(sheet: Path) -> list[str]:
    """Nomes das faixas citadas por um CUE ou GDI (vazio para outros arquivos)."""
    if sheet.suffix.lower() not in (".cue", ".gdi"):
        return []
    return [name for _, _, name in _read_sheet(sheet)[1]]


def _read_sheet(sheet: Path) -> tuple[list[str], list[tuple[int, int, str]]]:
    """
    Linhas de um CUE/GDI (sem BOM) e, de cada faixa citada: linha, posição e nome.

    CUE: `FILE "nome com espaços.bin" BINARY` ou `FILE nome.bin BINARY` (o último
    campo é o tipo). GDI: `faixa lba tipo setor nome deslocamento`, com o nome entre
    aspas ou não (com espaços, tudo entre o 4º campo e o último).
    """
    cue = sheet.suffix.lower() == ".cue"
    data = sheet.read_bytes().removeprefix(_UTF8_BOM)
    lines = data.decode("utf-8", "surrogateescape").splitlines(keepends=True)
    cited: list[tuple[int, int, str]] = []
    for index, line in enumerate(lines):
        parts = line.split(maxsplit=1 if cue else 4)
        if cue:
            if len(parts) < 2 or parts[0].upper() != "FILE":
                continue
        elif len(parts) < 5:
            continue
        name = _sheet_name(parts[-1])
        if name:
            start = len(line) - len(parts[-1]) + parts[-1].startswith('"')
            cited.append((index, start, name))
    return lines, cited


def _sheet_name(rest: str) -> str:
    """O nome no começo de `rest` (entre aspas, ou tudo menos o último campo)."""
    if rest.startswith('"'):
        return rest[1:].split('"', 1)[0].rstrip("\r\n")
    return rest.rsplit(maxsplit=1)[0]
