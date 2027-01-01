"""
Aplicar um preset numa imagem, no lugar: a parte comum dos steps image_presets e image_normalize.

A nova versão só substitui a anterior depois de decodificar inteira, e a anterior
vai para `.emupipeline-original/`. Simular e auditar pulam os mesmos arquivos que a
execução real.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from emupipeline.core import imaging, verify
from emupipeline.core.execution_mode import ExecutionMode
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.progress import freed_size

if TYPE_CHECKING:
    from pathlib import Path

    from emupipeline.core import presets

EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_SEE_THROUGH = {".png", ".webp"}  # guardam transparência com bordas suaves (o GIF, não)
_FORMAT = {".jpg": "jpeg", ".jpeg": "jpeg"}


@dataclass(frozen=True)
class Recipe:
    """O que aplicar: o preset e a chave dele no registro do que já foi feito."""

    name: str
    chain: presets.Chain
    key: str


class PresetStep(BaseProcessor):
    """Base dos steps que aplicam um preset nas imagens de `paths.images`."""

    applied = "applied"  # estado de uma imagem processada
    known = "already_done"  # e o de uma que já tinha este preset
    action = "apply_preset"  # no relatório de auditoria

    def space_factor(self, src: Path) -> float:
        """A saída pode ser PNG: de um JPEG, bem maior."""
        return 2.0

    def is_right(self, file_path: Path, dest: Path, recipe: Recipe) -> bool:
        """A imagem já está como o preset a deixaria? (No step image_presets, a pessoa pediu: aplica.)"""
        return False

    def dest_of(self, file_path: Path, recipe: Recipe) -> Path:
        """Com fundo transparente, JPEG, BMP e GIF viram PNG (guardam mal ou não guardam)."""
        if recipe.chain.has("transparent") and file_path.suffix.lower() not in _SEE_THROUGH:
            return file_path.with_suffix(".png")
        return file_path

    def apply_recipe(self, file_path: Path, dest: Path, recipe: Recipe) -> str:
        """Aplica `recipe` em `file_path`, grava em `dest` e devolve o estado."""
        if self.already_done(file_path, recipe.key):
            return self.known
        if problem := verify.quick_problem(file_path):
            self.logger.warning(f"{file_path.name}: {problem}; ficou como estava.")
            self.note(detail=problem)
            return "skipped_bad_picture"
        if imaging.is_animated(file_path):  # viraria o primeiro quadro
            return "skipped_animated"
        if self.is_right(file_path, dest, recipe):
            if self._mode == ExecutionMode.NORMAL:
                self.mark_done(file_path, recipe.key)
            return "already_right"
        return self._act(file_path, dest, recipe)

    def _act(self, file_path: Path, dest: Path, recipe: Recipe) -> str:
        """A imagem muda: relata, simula ou grava, conforme o modo."""
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action=self.action, source=str(file_path), dest=str(dest), reason=recipe.name,
                would_delete=True,
            )  # fmt: skip
        if self._mode == ExecutionMode.DRY_RUN:
            return "dry_run"
        return self._write(file_path, dest, recipe)

    def _write(self, file_path: Path, dest: Path, recipe: Recipe) -> str:
        fmt = _FORMAT.get(dest.suffix.lower(), dest.suffix.lstrip(".").lower())

        def write(tmp: Path) -> None:
            imaging.apply(
                file_path.absolute(), tmp.absolute(), recipe.chain, fmt=fmt, parallel=True
            )
            checked = imaging.decode_check(tmp.absolute(), parallel=True)
            if not checked:
                raise imaging.ImagingError(f"saída não decodifica: {checked}")

        before = freed_size(file_path)
        try:
            self.replace_in_place(
                file_path, dest, write, reason=f"preset {recipe.name}", done_key=recipe.key
            )
        except imaging.NothingLeftError as exc:
            self.logger.warning(f"{file_path.name}: {exc}; ficou como estava.")
            self.note(detail=str(exc))
            return "skipped_nothing_left"
        except (imaging.ImagingError, OSError) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            self.note(detail=str(exc)[:200])
            return "error"
        self.note(before=before, after=dest.stat().st_size, detail=recipe.name)
        return self.applied
