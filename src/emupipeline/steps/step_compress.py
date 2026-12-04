"""
Step 12 — Compressão de ROMs por sistema (CHD / RVZ / CSO).

Replica o comportamento do EmuDeck: detecta o sistema pelo nome do
subdiretório em paths.input_roms e converte para o formato comprimido
adequado usando chdman, DolphinTool ou maxcso.

Sistemas suportados
-------------------
CHD  : ps1 / psx / ps2 / dreamcast / saturn / segacd / 3do / neogeocd /
       pcenginecd / cd32
RVZ  : gamecube / wii
CSO  : psp

Configuração (config.yaml → seção compress)
--------------------------------------------
compress:
  delete_original: false        # apaga original após sucesso
  output_dir: ""                # "" = in-place; caminho = diretório separado
  chdman_bin:  "chdman"
  dolphin_bin: "DolphinTool"
  maxcso_bin:  "maxcso"
  rvz_compression: "zstd"       # zstd | bzip2 | lzma | lzma2 | none
  rvz_level: 5                  # 1–9
  psp_format: "cso"             # cso | zso
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.progress import human_duration, size_change
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.trash import TrashError
from emupipeline.tools.locate import binary_path

# Sistema → (formato_saída, extensões_de_entrada_aceitas)
_SYSTEM_MAP: dict[str, tuple[str, list[str]]] = {
    # CHD — imagens de CD/DVD
    "ps1": ("chd", [".iso", ".bin", ".cue", ".img", ".mdf", ".pbp"]),
    "psx": ("chd", [".iso", ".bin", ".cue"]),
    "ps2": ("chd", [".iso"]),
    "dreamcast": ("chd", [".gdi", ".cdi", ".iso"]),
    "saturn": ("chd", [".iso", ".bin", ".cue"]),
    "segacd": ("chd", [".iso", ".bin", ".cue"]),
    "3do": ("chd", [".iso", ".bin", ".cue"]),
    "neogeocd": ("chd", [".iso", ".bin", ".cue"]),
    "pcenginecd": ("chd", [".iso", ".bin", ".cue"]),
    "cd32": ("chd", [".iso", ".bin", ".cue"]),
    # RVZ — GameCube / Wii
    "gamecube": ("rvz", [".iso", ".gcm", ".gcz"]),
    "wii": ("rvz", [".iso", ".wbfs", ".gcz"]),
    # CSO / ZSO — PSP
    "psp": ("cso", [".iso"]),
}


@register
class RomCompressor(WholeRunStep):
    meta = StepMeta(
        id="compress_roms",
        menu_number=12,
        label="Comprimir ROMs (CHD/RVZ/CSO)",
        group="ROMs & DATs",
        description=(
            "Converte ROMs para formatos comprimidos por sistema: "
            "CHD (PS1/PS2/Dreamcast…), RVZ (GameCube/Wii), CSO (PSP)."
        ),
        pipeline_order=25,
    )

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("RomCompressor", mode=mode, audit=audit)

    def run(self, **kwargs: Any) -> None:
        self._start_step_metrics()
        compress_cfg = self.config.get("compress")
        delete_original = getattr(compress_cfg, "delete_original", False)
        output_dir_raw = str(getattr(compress_cfg, "output_dir", ""))
        chdman_bin = str(getattr(compress_cfg, "chdman_bin", "chdman"))
        dolphin_bin = str(getattr(compress_cfg, "dolphin_bin", "DolphinTool"))
        maxcso_bin = str(getattr(compress_cfg, "maxcso_bin", "maxcso"))
        rvz_compression = str(getattr(compress_cfg, "rvz_compression", "zstd"))
        rvz_level = int(getattr(compress_cfg, "rvz_level", 5))
        psp_format = str(getattr(compress_cfg, "psp_format", "cso"))

        input_roms = self._resolve_dir(self.config.get("paths", "input_roms"), "Diretório de ROMs")
        if input_roms is None:
            return

        # Verifica quais binários estão disponíveis
        available: dict[str, str | None] = {
            "chd": binary_path("chdman"),
            "rvz": binary_path("dolphin-tool"),
            "cso": binary_path("maxcso"),
        }
        bin_names = {"chd": chdman_bin, "rvz": dolphin_bin, "cso": maxcso_bin}

        # 1) Lista de trabalho (para saber o total e mostrar o andamento)
        work: list[tuple[Path, Path, str, str]] = []  # rom, destino, formato, sistema
        for sys_dir in sorted(input_roms.iterdir()):
            if not sys_dir.is_dir():
                continue

            system_name = sys_dir.name.lower()
            if system_name not in _SYSTEM_MAP:
                continue

            fmt, src_exts = _SYSTEM_MAP[system_name]

            if not available[fmt]:
                self.logger.warning(
                    f"Binário para {fmt.upper()} não encontrado ({bin_names[fmt]}). "
                    f"Pulando sistema: {system_name}"
                )
                self.update_stat("skipped_no_bin")
                continue

            out_base: Path = Path(output_dir_raw) / sys_dir.name if output_dir_raw else sys_dir

            for rom_file in sorted(sys_dir.rglob("*")):
                if not rom_file.is_file():
                    continue
                if rom_file.suffix.lower() not in src_exts:
                    continue
                # BIN sem CUE companheiro: aceita. BIN com CUE: será processado pelo CUE
                if rom_file.suffix.lower() == ".bin" and rom_file.with_suffix(".cue").exists():
                    continue

                dest = (out_base / rom_file.relative_to(sys_dir)).with_suffix(f".{fmt}")
                work.append((rom_file, dest, fmt, system_name))

        if not work:
            self.logger.info("Nenhuma ROM para comprimir.")
            self._finish_step_metrics()
            return

        # 2) Processa uma ROM por vez (cada ferramenta já usa vários núcleos)
        if self._metrics is not None:
            self._metrics.files_total = len(work)
        tracker = self.begin_files(len(work))
        for rom_file, dest, fmt, system_name in work:
            if dest.exists():
                self.record_file(rom_file, "skipped_exists", detail=str(dest))
                continue

            if self._mode == ExecutionMode.AUDIT:
                self._audit_record(
                    action=f"compress_{fmt}",
                    source=str(rom_file),
                    dest=str(dest),
                    reason=f"sistema={system_name}",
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
            success = self._compress(
                fmt=fmt,
                src=rom_file,
                dest=dest,
                bin_path=available[fmt],  # type: ignore[arg-type]
                rvz_compression=rvz_compression,
                rvz_level=rvz_level,
                psp_format=psp_format,
            )
            seconds = time.monotonic() - start

            if success:
                after = dest.stat().st_size if dest.exists() else None
                change = size_change(before, after) if after is not None else f"→ {dest.name}"
                self.logger.info(f"{rom_file.name}: {change} em {human_duration(seconds)}")
                self.record_file(
                    rom_file,
                    "compressed",
                    seconds=seconds,
                    before=before,
                    after=after,
                    detail=f"→ {dest.name}",
                )
                if delete_original:
                    self._delete_originals(rom_file, dest)
            else:
                self.record_file(rom_file, "error", seconds=seconds, detail=f"falhou → {fmt}")

        self.end_files()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _compress(
        self,
        fmt: str,
        src: Path,
        dest: Path,
        bin_path: str,
        rvz_compression: str,
        rvz_level: int,
        psp_format: str,
    ) -> bool:
        """Chama a ferramenta de compressão. Retorna True em caso de sucesso."""
        cmd = self._build_cmd(fmt, src, dest, bin_path, rvz_compression, rvz_level, psp_format)
        if cmd is None:
            return False

        self.logger.info(f"Comprimindo [{fmt.upper()}]: {src.name} → {dest.name}")
        return self.run_subprocess(cmd, timeout=3600, src_name=src.name, dest=dest)

    def _build_cmd(
        self,
        fmt: str,
        src: Path,
        dest: Path,
        bin_path: str,
        rvz_compression: str,
        rvz_level: int,
        psp_format: str,
    ) -> list[str] | None:
        """Constrói o comando de compressão para o formato solicitado."""
        if fmt == "chd":
            # CUE ou GDI como entry-point quando BIN/track-files acompanham
            input_file = src
            if src.suffix.lower() == ".bin":
                cue = src.with_suffix(".cue")
                if cue.exists():
                    input_file = cue
            return [bin_path, "createcd", "-i", str(input_file), "-o", str(dest)]

        if fmt == "rvz":
            return [
                bin_path,
                "convert",
                "-f",
                "rvz",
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
                return [bin_path, "--zst", str(src), "-o", str(dest)]
            return [bin_path, str(src), "-o", str(dest)]

        self.logger.error(f"Formato de compressão desconhecido: {fmt}")
        return None

    def _companions(self, src: Path) -> list[Path]:
        """O arquivo e os que ele referencia (BINs de um CUE, faixas de um GDI)."""
        companions: list[Path] = [src]

        if src.suffix.lower() == ".cue":
            # Lê o CUE e extrai FILE "nome.bin" ...
            for line in src.read_text(errors="ignore").splitlines():
                stripped = line.strip()
                if stripped.upper().startswith("FILE"):
                    parts = stripped.split('"')
                    if len(parts) >= 2:
                        companion = src.parent / parts[1]
                        if companion.exists() and companion not in companions:
                            companions.append(companion)

        elif src.suffix.lower() == ".gdi":
            # GDI: cada linha tem track_num lba type sector_size filename flags
            for line in src.read_text(errors="ignore").splitlines():
                parts = line.split()
                if len(parts) >= 5:
                    track = src.parent / parts[4]
                    if track.exists() and track not in companions:
                        companions.append(track)
        return companions

    def _delete_originals(self, src: Path, dest: Path | None = None) -> None:
        """
        Manda para a lixeira o original e companions (BINs de um CUE, tracks de um GDI).
        """
        reason = f"comprimido em {dest.name}" if dest is not None else "comprimido"
        for f in self._companions(src):
            try:
                self.discard(f, reason=reason)
                self.logger.debug(f"Original na lixeira: {f.name}")
            except (OSError, TrashError) as exc:
                self.logger.warning(f"Não foi possível descartar {f.name}: {exc}")
