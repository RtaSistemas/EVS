"""
Step 6 — Conversão PNG/JPG → WebP.

Responsabilidade ÚNICA: converter imagens. Não deleta nada.
A deleção dos originais é responsabilidade de OriginalCleaner (step_clean.py),
executado separadamente após confirmação explícita.

Mudanças v5:
  - ImageMagick (core.imaging) converte; o WebP é decodificado antes de existir
  - threads: o trabalho é do `magick` (um processo por imagem, uma thread cada)
  - atomic_write: WebP só existe se conversão 100% bem-sucedida
  - delete_original REMOVIDO deste step (Single Responsibility)
  - ExecutionMode: dry_run e audit
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from emupipeline.core import imaging, verify
from emupipeline.core.context import reverify_requested
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor, ExecutorType
from emupipeline.core.progress import size_change
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import atomic_write

if TYPE_CHECKING:
    from pathlib import Path


@register
class WebPConverter(BaseProcessor):
    meta = StepMeta(
        id="convert_webp",
        menu_number=6,
        label="Converter imagens → WebP",
        group="Imagens",
        description="Converte PNG/JPG para WebP. Não remove originais.",
        pipeline_order=60,
        destructive=True,
    )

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
        self._source_dir: Path | None = None
        self._reverify = False

    def run(self, **kwargs: Any) -> None:
        source_dir = self._resolve_dir(
            self.config.get("paths", "output_imgs"), "Diretório de imagens"
        )
        if source_dir is None:
            return
        self._source_dir = source_dir
        self._reverify = reverify_requested() and self._mode == ExecutionMode.NORMAL
        files = self.scan(self._source_dir, extensions=self._src_exts)
        self.run_parallel(files)

    def process_file(self, file_path: Path) -> str:  # noqa: C901, PLR0911, PLR0912 — função longa já existente; dividir pede testes por ramo (pendente)
        dest = file_path.with_suffix(".webp")

        if dest.exists():
            if self._reverify and self._mode == ExecutionMode.NORMAL:
                checked = verify.image(dest)
                if checked:
                    self.note(detail=f"conferido: {checked}")
                    return "skipped_exists"
                # --reverify: o WebP existente não decodifica; vai para a pasta de originais e é refeito.
                self.logger.warning(f"{dest.name} falhou na conferência ({checked}); refazendo.")
                self.discard(dest, reason=f"falhou na conferência: {checked}")
            else:
                self.note(detail=f"já existe {dest.name}")
                return "skipped_exists"

        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="convert_to_webp",
                source=str(file_path),
                dest=str(dest),
                reason=f"{file_path.suffix.upper()} → WebP q={self.quality}",
            )

        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.debug(f"[DRY] Converteria: {file_path.name}")
            return "dry_run"

        try:
            with atomic_write(dest) as tmp:
                imaging.to_webp(
                    file_path.absolute(), tmp.absolute(), quality=self.quality, parallel=True
                )
                # O WebP só passa a existir depois de decodificar inteiro (D2).
                checked = imaging.decode_check(tmp.absolute(), parallel=True)
                if not checked:
                    raise imaging.ImagingError(f"saída não decodifica: {checked}")

            before, after = file_path.stat().st_size, dest.stat().st_size
            self.note(before=before, after=after, detail=f"→ {dest.name}")
            self.logger.debug(f"{file_path.name}: {size_change(before, after)}")
            return "converted"

        except Exception as exc:  # noqa: BLE001 — erro de um item vira estado 'error'; nunca derruba o lote
            self.logger.error(f"Erro ao converter {file_path.name}: {exc}")
            self.note(detail=f"{type(exc).__name__}: {exc}")
            dest.unlink(missing_ok=True)
            return "error"
