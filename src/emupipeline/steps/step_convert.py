"""
Step 6 — Conversão PNG/JPG → WebP.

Responsabilidade ÚNICA: converter imagens. Não deleta nada.
A deleção dos originais é responsabilidade de OriginalCleaner (step_clean.py),
executado separadamente após confirmação explícita.

Mudanças v5:
  - ProcessPoolExecutor: PIL libera GIL mas contorna limitações com processos
  - atomic_write: WebP só existe se conversão 100% bem-sucedida
  - delete_original REMOVIDO deste step (Single Responsibility)
  - ExecutionMode: dry_run e audit
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from emupipeline.core import verify
from emupipeline.core.context import reverify_requested
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor, ExecutorType
from emupipeline.core.progress import size_change
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import atomic_write
from emupipeline.core.utils import MIN_WEBP_BYTES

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

    # Processos separados garantem paralelismo real para PIL (contorna GIL)
    _executor_type = ExecutorType.PROCESS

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
        # Lido aqui (processo principal): os workers deste step são processos.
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
                # --reverify: o WebP existente não decodifica; vai para a lixeira e é refeito.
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
            from PIL import Image
        except ImportError:
            self.logger.error("Pillow não instalado. Execute: pip install emupipeline[images]")
            return "error"

        try:
            with atomic_write(dest) as tmp, Image.open(file_path) as src:
                # Converte RGBA→RGB se necessário (WebP suporta, mas evita problemas)
                img: Image.Image = src
                if src.mode in ("RGBA", "LA"):
                    img = Image.new("RGB", src.size, (255, 255, 255))
                    if src.mode == "RGBA":
                        img.paste(src, mask=src.split()[3])
                    else:
                        img.paste(src)
                elif src.mode not in ("RGB", "L"):
                    img = src.convert("RGB")
                img.save(tmp, "WEBP", quality=self.quality, method=4)

            # Verificação de integridade mínima
            if dest.stat().st_size < MIN_WEBP_BYTES:
                dest.unlink(missing_ok=True)
                self.logger.warning(
                    f"WebP suspeito (< {MIN_WEBP_BYTES} bytes): {file_path.name} — original preservado"
                )
                return "error"

            before, after = file_path.stat().st_size, dest.stat().st_size
            self.note(before=before, after=after, detail=f"→ {dest.name}")
            self.logger.debug(f"{file_path.name}: {size_change(before, after)}")
            return "converted"

        except Exception as exc:  # noqa: BLE001 — erro de um item vira estado 'error'; nunca derruba o lote
            self.logger.error(f"Erro ao converter {file_path.name}: {exc}")
            self.note(detail=f"{type(exc).__name__}: {exc}")
            dest.unlink(missing_ok=True)
            return "error"
