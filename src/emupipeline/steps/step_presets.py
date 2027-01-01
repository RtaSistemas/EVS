"""
Step image_presets — Aplicar um preset de imagem (EVS-WO-003 T9; no lugar pela EVS-WO-005).

Aplica o preset de `imaging.apply.preset` em cada imagem de `paths.images`, no
lugar: a nova versão só substitui a anterior depois de decodificar inteira, e a
anterior vai para `.emupipeline-original/`. O registro `core.done` evita aplicar
o mesmo preset duas vezes na mesma imagem.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from emupipeline.core import done, presets
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.registry import register
from emupipeline.core.step_interface import After, StepMeta
from emupipeline.steps.preset_step import EXTS, PresetStep, Recipe


@register
class ImagePresets(PresetStep):
    meta = StepMeta(
        id="image_presets",
        label="Apply a preset",
        group="Pictures",
        description=(
            "Sharpness, restoration, transparency… on a folder of pictures (ImageMagick)."
        ),
        pipeline_order=999,
        destructive=True,
        needs=("paths.images",),
        position=56,
        after=(
            After("organize_images", "the new pictures go into the library only in that step"),
            After(
                "upscale_images",
                ("an enlargement after this step undoes the size and the sharpness of the preset"),
            ),
        ),
    )
    default_stat_labels = {
        "applied": "processed",
        "already_done": "had this preset already",
        "skipped_other_folder": "not in the selected folders",
    }
    default_skip_hints = {
        "skipped_other_folder": "only the folders of imaging.apply.folders (empty = all)",
    }

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("ImagePresets", mode=mode, audit=audit)
        self._name = self.config.get("imaging").apply.preset
        self._folders = {f.strip().lower() for f in self.config.get("imaging").apply.folders}
        self._src = Path()
        self._recipe = Recipe(self._name, presets.Chain(), "")

    def run(self, **kwargs: Any) -> None:
        if not self.require_tools():  # D13: sem a ferramenta, para aqui (todo modo)
            return
        folder = self._resolve_dir(
            self.config.get("paths", "images"), "Folder of pictures (paths.images)"
        )
        if folder is None:
            return
        self._src = folder.resolve()
        chain = presets.resolve(self._name)
        # O preset é a configuração: mudar as operações dele faz aplicar de novo.
        key = done.settings_key({"preset": presets.done_name(self._name), "args": chain.args()})
        self._recipe = Recipe(self._name, chain, key)
        found = self.scan(self._src, extensions=EXTS)
        files = [f for f in found if self._in_chosen_folder(f)]
        if len(files) < len(found):
            self.update_stat("skipped_other_folder", len(found) - len(files))
        files = self.unique_outputs(files, self._dest_of)  # logo.jpg e logo.png → logo.png
        self.remove_leftovers(files)
        self.announce_space(files)
        self.logger.info(f"Preset {self._name}: {len(files)} picture(s), in place")
        self.run_parallel(files)

    def _in_chosen_folder(self, file_path: Path) -> bool:
        """A imagem está numa das pastas de `imaging.apply.folders` (vazio: todas)?"""
        rel = file_path.absolute().relative_to(self._src)
        return not self._folders or any(part.lower() in self._folders for part in rel.parent.parts)

    def _dest_of(self, file_path: Path) -> Path:
        """Onde o resultado é gravado."""
        return self.dest_of(file_path, self._recipe)

    def process_file(self, file_path: Path) -> str:
        return self.apply_recipe(file_path, self._dest_of(file_path), self._recipe)
