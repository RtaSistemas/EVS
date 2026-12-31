"""
Step 16 — Normalizar imagens para o frontend (EVS-WO-003 T12; no lugar pela EVS-WO-005).

Cada pasta de mídia (covers, marquees, screenshots…) tem um preset, no tamanho
do aparelho (`imaging.normalize.device`: deck ou tv). Trabalha em `paths.images`,
no lugar: a anterior vai para `.emupipeline-original/`. Pasta fora do mapa
(`imaging.normalize.profiles`) não é tocada. Preset com transparência grava PNG
(sf2.jpg → sf2.png). O registro `core.done` evita normalizar de novo, também
depois de o convert fazer WebP desse PNG (o WebP herda o registro).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from emupipeline.core import done, imaging, presets
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.progress import freed_size
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta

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
        destructive=True,
    )
    default_stat_labels = {
        "normalized": "normalizadas",
        "up_to_date": "já normalizadas",
        "no_profile": "sem perfil (não tocadas)",
    }
    default_skip_hints = {
        "no_profile": "a pasta delas não está em imaging.normalize.profiles",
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
        self._src = Path()
        self._chains: dict[str, tuple[str, presets.Chain, str]] = {}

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
        self._src = folder.resolve()
        names = {*presets.BUILTIN, *self.config.get("imaging").presets}
        for media, preset in self._profiles.items():
            name = presets.for_device(preset, self._device, names) or preset
            chain = presets.resolve(name)
            key = done.settings_key({"preset": name, "args": chain.args()})
            self._chains[media] = (name, chain, key)
        files = self.scan(self._src, extensions=EXTS)
        files = self.unique_outputs(files, self._dest_of)  # mario.jpg e mario.png → mario.png
        self.announce_space(files)
        self.logger.info(f"Normalizar ({self._device}): {len(files)} imagem(ns), no lugar")
        self.run_parallel(files)

    def _profile(self, file_path: Path) -> tuple[str, presets.Chain, str] | None:
        """
        O preset da pasta de mídia mais próxima do arquivo.

        O caminho não segue link: o step 5 (`images.mode: symlink`) deixa em
        `paths.images` links para fora dela, e a pasta de mídia é a do link.
        """
        rel = file_path.absolute().relative_to(self._src)
        for part in reversed(rel.parent.parts):
            if part.lower() in self._chains:
                return self._chains[part.lower()]
        return None

    def _dest_of(self, file_path: Path) -> Path:
        """Onde o resultado é gravado: PNG se o preset da pasta põe transparência."""
        profile = self._profile(file_path)
        if profile is not None and any(op == "transparent" for op, _ in profile[1].steps):
            return file_path.with_suffix(".png")
        return file_path

    def process_file(self, file_path: Path) -> str:  # noqa: PLR0911 — cada saída é um estado do relatório
        profile = self._profile(file_path)
        if profile is None:
            return "no_profile"
        name, chain, key = profile
        if self.already_done(file_path, key):
            return "up_to_date"
        if imaging.is_animated(file_path):  # viraria o primeiro quadro
            return "skipped_animated"
        dest = self._dest_of(file_path)
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="normalize", source=str(file_path), dest=str(dest), reason=name,
                would_delete=True,
            )  # fmt: skip
        if self._mode == ExecutionMode.DRY_RUN:
            return "dry_run"

        fmt = _FORMAT.get(dest.suffix.lower(), dest.suffix.lstrip(".").lower())

        def write(tmp: Path) -> None:
            imaging.apply(file_path.absolute(), tmp.absolute(), chain, fmt=fmt, parallel=True)
            checked = imaging.decode_check(tmp.absolute(), parallel=True)
            if not checked:
                raise imaging.ImagingError(f"saída não decodifica: {checked}")

        before = freed_size(file_path)
        try:
            self.replace_in_place(file_path, dest, write, reason=f"normalizar {name}", done_key=key)
        except (imaging.ImagingError, OSError) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            return "error"
        self.note(before=before, after=dest.stat().st_size, detail=name)
        return "normalized"
