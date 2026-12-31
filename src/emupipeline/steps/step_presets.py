"""
Step 13 — Aplicar um preset de imagem (EVS-WO-003 T9; no lugar pela EVS-WO-005).

Aplica o preset de `imaging.apply.preset` em cada imagem de `paths.images`, no
lugar: a nova versão só substitui a anterior depois de decodificar inteira, e a
anterior vai para `.emupipeline-original/`. O registro `core.done` evita aplicar
o mesmo preset duas vezes na mesma imagem.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from emupipeline.core import done, imaging, presets
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.progress import freed_size
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta

if TYPE_CHECKING:
    from pathlib import Path

EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_FORMAT = {".jpg": "jpeg", ".jpeg": "jpeg"}


@register
class ImagePresets(BaseProcessor):
    meta = StepMeta(
        id="image_presets",
        menu_number=13,
        label="Aplicar preset de imagem (ImageMagick)",
        group="Imagens",
        description="Nitidez, restauração, transparência… numa pasta de imagens.",
        pipeline_order=999,
        destructive=True,
        needs=("paths.images",),
    )
    default_stat_labels = {"applied": "processadas", "already_done": "já tinham este preset"}

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("ImagePresets", mode=mode, audit=audit)
        self._name = self.config.get("imaging").apply.preset
        self._chain = presets.Chain()
        self._key = ""

    def space_factor(self, src: Path) -> float:
        """A saída é PNG: de um JPEG, pode ser bem maior."""
        return 2.0

    def run(self, **kwargs: Any) -> None:
        if not self.require_tools():  # D13: sem a ferramenta, para aqui (todo modo)
            return
        folder = self._resolve_dir(
            self.config.get("paths", "images"), "Pasta de imagens (paths.images)"
        )
        if folder is None:
            return
        self._chain = presets.resolve(self._name)
        # O preset é a configuração: mudar as operações dele faz aplicar de novo.
        self._key = done.settings_key({"preset": self._name, "args": self._chain.args()})
        files = self.scan(folder.resolve(), extensions=EXTS)
        self.announce_space(files)
        self.logger.info(f"Preset {self._name}: {len(files)} imagem(ns), no lugar")
        self.run_parallel(files)

    def process_file(self, file_path: Path) -> str:
        if self.already_done(file_path, self._key):
            return "already_done"
        if imaging.is_animated(file_path):  # viraria o primeiro quadro
            return "skipped_animated"
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="apply_preset",
                source=str(file_path),
                dest=str(file_path),
                reason=self._name,
                would_delete=True,
            )
        if self._mode == ExecutionMode.DRY_RUN:
            return "dry_run"

        fmt = _FORMAT.get(file_path.suffix.lower(), file_path.suffix.lstrip(".").lower())

        def write(tmp: Path) -> None:
            imaging.apply(file_path.absolute(), tmp.absolute(), self._chain, fmt=fmt, parallel=True)
            checked = imaging.decode_check(tmp.absolute(), parallel=True)
            if not checked:
                raise imaging.ImagingError(f"saída não decodifica: {checked}")

        before = freed_size(file_path)
        try:
            self.replace_in_place(
                file_path, file_path, write, reason=f"preset {self._name}", done_key=self._key
            )
        except (imaging.ImagingError, OSError) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            return "error"
        self.note(before=before, after=file_path.stat().st_size, detail=self._name)
        return "applied"
