"""
Step image_normalize — Normalizar imagens para o frontend (EVS-WO-003 T12; no lugar pela EVS-WO-005).

Cada pasta de mídia (covers, marquees, screenshots…) tem um preset, no tamanho
de uma tela de 1920x1080. Trabalha em `paths.images`, no lugar: a anterior vai para `.emupipeline-original/`. Pasta fora do mapa
(`imaging.normalize.profiles`) não é tocada, nem uma imagem que já está certa. Um logo em
JPEG, BMP ou GIF vira PNG (sf2.jpg → sf2.png), para guardar a transparência. O registro `core.done` evita normalizar de novo, também
depois de o convert fazer WebP desse PNG (o WebP herda o registro).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from emupipeline.core import done, imaging, presets
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.registry import register
from emupipeline.core.step_interface import After, StepMeta
from emupipeline.steps.preset_step import EXTS, PresetStep, Recipe


@register
class ImageNormalize(PresetStep):
    applied, known, action = "normalized", "up_to_date", "normalize"
    meta = StepMeta(
        id="image_normalize",
        label="Normalize pictures",
        group="Pictures",
        description="Covers, logos, and screenshots in the size of the screen (1920x1080).",
        pipeline_order=999,
        destructive=True,
        needs=("paths.images",),
        position=58,
        after=(
            After("organize_images", "the new pictures go into the library only in that step"),
            After("upscale_images", "an enlargement after this step undoes the screen size"),
            After("image_presets", "the preset changes the size that the normalization set"),
        ),
    )
    default_stat_labels = {
        "normalized": "normalized",
        "up_to_date": "normalized already",
        "already_right": "had the correct size (not changed)",
        "no_profile": "no profile (not changed)",
    }
    default_skip_hints = {
        "no_profile": "only folders with these names: covers, marquees, screenshots… (the "
        "list is in imaging.normalize.profiles)",
    }

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("ImageNormalize", mode=mode, audit=audit)
        cfg = self.config.get("imaging").normalize
        self._profiles = {k.lower(): v for k, v in cfg.profiles.items()}
        self._src = Path()
        self._chains: dict[str, Recipe] = {}

    def run(self, **kwargs: Any) -> None:
        if not self.require_tools():  # D13: sem a ferramenta, para aqui (todo modo)
            return
        folder = self._resolve_dir(
            self.config.get("paths", "images"), "Folder of pictures (paths.images)"
        )
        if folder is None:
            return
        self._src = folder.resolve()
        for media, name in self._profiles.items():
            chain = presets.resolve(name)
            key = done.settings_key({"preset": presets.done_name(name), "args": chain.args()})
            self._chains[media] = Recipe(name, chain, key)
        files = self.scan(self._src, extensions=EXTS)
        files = self.unique_outputs(files, self._dest_of)  # mario.jpg e mario.png → mario.png
        self.remove_leftovers(files)
        self.announce_space(files)
        self.logger.info(f"Normalize: {len(files)} picture(s), in place")
        self.run_parallel(files)

    def _profile(self, file_path: Path) -> Recipe | None:
        """
        O preset da pasta de mídia mais próxima do arquivo.

        O caminho não segue link: o step organize_images (`images.mode: symlink`) deixa em
        `paths.images` links para fora dela, e a pasta de mídia é a do link.
        """
        rel = file_path.absolute().relative_to(self._src)
        for part in reversed(rel.parent.parts):
            if part.lower() in self._chains:
                return self._chains[part.lower()]
        return None

    def _dest_of(self, file_path: Path) -> Path:
        """Onde o resultado é gravado."""
        profile = self._profile(file_path)
        return file_path if profile is None else self.dest_of(file_path, profile)

    def is_right(self, file_path: Path, dest: Path, recipe: Recipe) -> bool:
        """Já cabe na tela (e, num logo, sem margem e com transparência): não regrava."""
        return dest == file_path and imaging.is_ready(file_path, recipe.chain, parallel=True)

    def process_file(self, file_path: Path) -> str:
        recipe = self._profile(file_path)
        if recipe is None:
            return "no_profile"
        return self.apply_recipe(file_path, self._dest_of(file_path), recipe)
