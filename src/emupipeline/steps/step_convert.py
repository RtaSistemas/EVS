"""
Step 6 — Conversão PNG/JPG → WebP, no lugar (EVS-WO-005).

- ImageMagick (core.imaging) converte; o WebP é decodificado antes de existir (D2).
- O WebP fica na mesma pasta; o PNG/JPG vai para `.emupipeline-original/` só
  depois disso (antes, um step separado apagava os originais).
- WebP que já existe, decodifica e foi feito deste mesmo PNG (mesmo conteúdo e mesma
  qualidade; registro em core.done): o PNG é guardado sem converter de novo.
  PNG diferente (arte nova vinda do step 5) ou WebP que não decodifica: converte de
  novo e o WebP anterior também vai para a pasta de originais.
- threads: o trabalho é do `magick` (um processo por imagem, uma thread cada).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from emupipeline.core import done, imaging, verify
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.hashing import file_sha256
from emupipeline.core.processor import BaseProcessor, ExecutorType
from emupipeline.core.progress import freed_size, size_change
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta


@register
class WebPConverter(BaseProcessor):
    meta = StepMeta(
        id="convert_webp",
        menu_number=6,
        label="Converter imagens → WebP",
        group="Imagens",
        description="Converte PNG/JPG para WebP no lugar; o original vai para .emupipeline-original.",
        pipeline_order=60,
        destructive=True,
        needs=("paths.images",),
    )
    default_stat_labels = {
        "converted": "convertidas",
        "already_converted": "já tinham WebP desta imagem (original guardado)",
    }

    # O trabalho pesado é do `magick` (outro processo): threads bastam.
    _executor_type = ExecutorType.THREAD

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("WebPConverter", mode=mode, audit=audit)
        self.quality = self.config.get("webp", "quality") or 85
        self._src_exts: set[str] = set(
            self.config.get("webp", "source_extensions") or [".png", ".jpg", ".jpeg", ".bmp"]
        )

    def run(self, **kwargs: Any) -> None:
        if not self.require_tools():  # D13: sem a ferramenta, para aqui (todo modo)
            return
        source_dir = self._resolve_dir(
            self.config.get("paths", "images"), "Pasta de imagens (paths.images)"
        )
        if source_dir is None:
            return
        files = self.scan(source_dir, extensions=self._src_exts)
        files = self.unique_outputs(files, lambda p: p.with_suffix(".webp"))
        self.announce_space(files)
        self.run_parallel(files)

    def _has_records(self, path: Path) -> bool:
        """`path` é resultado de algum step (core.done)?"""
        return done.has_records(Path(self.config.base_dir), file_sha256(path))

    def process_file(self, file_path: Path) -> str:
        dest = file_path.with_suffix(".webp")
        if imaging.is_animated(file_path):  # viraria o primeiro quadro
            return "skipped_animated"
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="convert_to_webp",
                source=str(file_path),
                dest=str(dest),
                reason=f"{file_path.suffix.upper()} → WebP q={self.quality}",
                would_delete=True,
            )
        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.debug(f"[DRY] Converteria: {file_path.name}")
            return "dry_run"

        # O WebP lembra de qual PNG (conteúdo) e com qual qualidade foi feito.
        key = done.settings_key({"quality": self.quality, "source": file_sha256(file_path)})
        if dest.exists():
            checked = verify.image(dest)
            if not checked:
                self.logger.warning(f"{dest.name} não decodifica ({checked}); refazendo.")
            elif self.already_done(dest, key) or not self._has_records(dest):
                # Sem registro nenhum: WebP de uma versão anterior (talvez ampliado e com
                # preset) ou do usuário. Ele fica; refazer perderia esse trabalho.
                self.discard(file_path, reason=f"{dest.name} já foi feito desta imagem")
                self.note(detail=f"{dest.name} já existia; original guardado")
                return "already_converted"
            else:
                self.logger.info(
                    f"{file_path.name} é diferente do que gerou {dest.name}; refazendo."
                )

        def write(tmp: Path) -> None:
            imaging.to_webp(
                file_path.absolute(), tmp.absolute(), quality=self.quality, parallel=True
            )
            checked = imaging.decode_check(tmp.absolute(), parallel=True)
            if not checked:
                raise imaging.ImagingError(f"saída não decodifica: {checked}")

        before = freed_size(file_path)  # link do step 5: 0 (o PNG da caixa continua lá)
        was_link = file_path.is_symlink()
        try:
            self.replace_in_place(
                file_path, dest, write, reason=f"convertido para WebP q={self.quality}"
            )
        except Exception as exc:  # noqa: BLE001 — erro de um item vira estado 'error'; nunca derruba o lote
            self.logger.error(f"Erro ao converter {file_path.name}: {exc}")
            self.note(detail=f"{type(exc).__name__}: {exc}")
            return "error"
        self.mark_done(dest, key)
        after = dest.stat().st_size
        link = " (era link: nada liberado)" if was_link else ""
        self.note(before=before, after=after, detail=f"→ {dest.name}{link}")
        self.logger.debug(f"{file_path.name}: {size_change(before, after)}")
        return "converted"
