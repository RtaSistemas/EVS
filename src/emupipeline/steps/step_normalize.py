"""
Step 16 — Normalizar imagens para o frontend (EVS-WO-003 T12).

Cada pasta de mídia (covers, marquees, screenshots…) tem um preset, no tamanho
do aparelho (`imaging.normalize.device`: deck ou tv). A saída vai para outra
pasta, com a mesma árvore; as originais nunca mudam. Pasta fora do mapa
(`imaging.normalize.profiles`) não é tocada. Preset com transparência sai em PNG.

Numa nova execução, saída mais nova que a fonte é pulada; saída velha é
refeita e a anterior vai para a pasta de originais.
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
class ImageNormalize(BaseProcessor):
    meta = StepMeta(
        id="image_normalize",
        menu_number=16,
        label="Normalizar imagens para o frontend",
        group="Imagens",
        description="Capas, logos e telas no tamanho do aparelho (deck ou tv).",
        pipeline_order=999,
    )
    default_stat_labels = {
        "normalized": "normalizadas",
        "up_to_date": "já em dia",
        "no_profile": "sem perfil (não tocadas)",
    }

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("ImageNormalize", mode=mode, audit=audit)
        cfg = self.config.get("imaging").normalize
        self._device = cfg.device
        self._profiles = {k.lower(): v for k, v in cfg.profiles.items()}
        self._folder = cfg.folder or self.config.get("paths", "output_imgs")
        self._out = Path(
            str(cfg.output_dir or Path(self.config.base_dir) / "output" / f"images_{cfg.device}")
        )
        self._src = Path()
        self._chains: dict[str, tuple[str, presets.Chain]] = {}

    def run(self, **kwargs: Any) -> None:
        folder = self._resolve_dir(self._folder, "Pasta de imagens (imaging.normalize.folder)")
        if folder is None:
            return
        self._src = folder.resolve()
        names = {*presets.BUILTIN, *self.config.get("imaging").presets}
        for media, preset in self._profiles.items():
            name = presets.for_device(preset, self._device, names) or preset
            self._chains[media] = (name, presets.resolve(name))
        out = self._out.resolve()
        problem = output_problem(self._src, out, key="imaging.normalize.output_dir")
        if problem:
            self.logger.error(problem)
            self.update_stat("error")
            return
        files = [
            f for f in self.scan(self._src, extensions=EXTS) if not f.resolve().is_relative_to(out)
        ]
        self.logger.info(f"Normalizar ({self._device}): {len(files)} imagem(ns), saída em {out}")
        self.run_parallel(files)

    def _profile(self, rel: Path) -> tuple[str, presets.Chain] | None:
        """O preset da pasta de mídia mais próxima do arquivo."""
        for part in reversed(rel.parent.parts):
            if part.lower() in self._chains:
                return self._chains[part.lower()]
        return None

    def process_file(self, file_path: Path) -> str:
        rel = file_path.resolve().relative_to(self._src)
        profile = self._profile(rel)
        if profile is None:
            return "no_profile"
        name, chain = profile
        alpha = any(op == "transparent" for op, _ in chain.steps)
        suffix = ".png" if alpha else file_path.suffix.lower()
        dest = (self._out / rel).with_suffix(suffix)
        if dest.exists() and dest.stat().st_mtime >= file_path.stat().st_mtime:
            return "up_to_date"
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="normalize", source=str(file_path), dest=str(dest), reason=name
            )
        if self._mode == ExecutionMode.DRY_RUN:
            return "dry_run"

        fmt = _FORMAT.get(suffix, suffix.lstrip("."))
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            with atomic_write(
                dest, discard_existing=lambda old: self.discard(old, reason=f"normalizar {name}")
            ) as tmp:
                imaging.apply(file_path.absolute(), tmp.absolute(), chain, fmt=fmt, parallel=True)
                checked = imaging.decode_check(tmp.absolute(), parallel=True)
                if not checked:
                    raise imaging.ImagingError(f"saída não decodifica: {checked}")
        except (imaging.ImagingError, OSError) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            return "error"
        self.note(before=file_path.stat().st_size, after=dest.stat().st_size, detail=name)
        return "normalized"
