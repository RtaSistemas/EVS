"""
Step 13 — Aplicar um preset de imagem (EVS-WO-003 T9).

Aplica o preset de `imaging.apply.preset` em cada imagem de `imaging.apply.folder`.
Por padrão a saída vai para outra pasta e a original não muda (D9). Com
`replace_source: true`, a nova versão só substitui a original depois de
decodificar inteira, e a original vai para a pasta de originais.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from emupipeline.core import imaging, presets
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.paths import output_problem
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import atomic_write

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
    )
    default_stat_labels = {"applied": "processadas"}

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("ImagePresets", mode=mode, audit=audit)
        cfg = self.config.get("imaging").apply
        self._name = cfg.preset
        self._replace = bool(cfg.replace_source)
        self._folder = cfg.folder or self.config.get("paths", "output_imgs")
        self._out = Path(
            str(cfg.output_dir or Path(self.config.base_dir) / "output" / "images_presets")
        )
        self._src = Path()
        self._chain = presets.Chain()

    def run(self, **kwargs: Any) -> None:
        folder = self._resolve_dir(self._folder, "Pasta de imagens (imaging.apply.folder)")
        if folder is None:
            return
        self._src = folder.resolve()
        self._chain = presets.resolve(self._name)
        problem = output_problem(self._src, self._out, key="imaging.apply.output_dir")
        if problem:
            self.logger.error(problem)
            self.update_stat("error")
            return
        files = [
            f
            for f in self.scan(self._src, extensions=EXTS)
            if not f.resolve().is_relative_to(self._out.resolve())
        ]
        where = (
            "no lugar (original guardado em .emupipeline-original)"
            if self._replace
            else f"em {self._out}"
        )
        self.logger.info(f"Preset {self._name}: {len(files)} imagem(ns), saída {where}")
        self.run_parallel(files)

    def process_file(self, file_path: Path) -> str:
        dest = (
            file_path if self._replace else self._out / file_path.resolve().relative_to(self._src)
        )
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="apply_preset",
                source=str(file_path),
                dest=str(dest),
                reason=self._name,
                would_delete=self._replace,
            )
        if self._mode == ExecutionMode.DRY_RUN:
            return "dry_run"

        fmt = _FORMAT.get(file_path.suffix.lower(), file_path.suffix.lstrip(".").lower())
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            with atomic_write(
                dest, discard_existing=lambda old: self.discard(old, reason=f"preset {self._name}")
            ) as tmp:
                imaging.apply(
                    file_path.absolute(), tmp.absolute(), self._chain, fmt=fmt, parallel=True
                )
                checked = imaging.decode_check(tmp.absolute(), parallel=True)
                if not checked:
                    raise imaging.ImagingError(f"saída não decodifica: {checked}")
        except (imaging.ImagingError, OSError) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            return "error"
        self.note(after=dest.stat().st_size, detail=self._name)
        return "applied"
