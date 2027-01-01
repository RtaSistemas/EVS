"""
Apply a preset to a picture, in place: the common part of the steps image_presets and
image_normalize.

The new version replaces the previous one only after a full decode, and the previous one goes to
`.emupipeline-original/`. Simulate and audit skip the same files as the real run.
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
_SEE_THROUGH = {".png", ".webp"}  # they have transparency with soft edges (GIF does not)
_FORMAT = {".jpg": "jpeg", ".jpeg": "jpeg"}


@dataclass(frozen=True)
class Recipe:
    """What to apply: the preset and its key in the record of what was done."""

    name: str
    chain: presets.Chain
    key: str


class PresetStep(BaseProcessor):
    """Base of the steps that apply a preset to the pictures of `paths.images`."""

    applied = "applied"  # status of a processed picture
    known = "already_done"  # and the one of a picture that already had this preset
    action = "apply_preset"  # in the audit report

    def space_factor(self, src: Path) -> float:
        """The output can be PNG: from a JPEG, much larger."""
        return 2.0

    def is_right(self, file_path: Path, dest: Path, recipe: Recipe) -> bool:
        """Is the picture already as the preset would leave it? (Step image_presets: the person
        asked, apply it.)"""
        return False

    def dest_of(self, file_path: Path, recipe: Recipe) -> Path:
        """With a transparent background, JPEG, BMP, and GIF become PNG (they have poor transparency
        or none)."""
        if recipe.chain.has("transparent") and file_path.suffix.lower() not in _SEE_THROUGH:
            return file_path.with_suffix(".png")
        return file_path

    def apply_recipe(self, file_path: Path, dest: Path, recipe: Recipe) -> str:
        """Apply `recipe` to `file_path`, write to `dest`, and return the status."""
        if self.already_done(file_path, recipe.key):
            return self.known
        if problem := verify.quick_problem(file_path):
            self.logger.warning(f"{file_path.name}: {problem}; not changed.")
            self.note(detail=problem)
            return "skipped_bad_picture"
        if imaging.is_animated(file_path):  # it would become its first frame
            return "skipped_animated"
        if self.is_right(file_path, dest, recipe):
            if self._mode == ExecutionMode.NORMAL:
                self.mark_done(file_path, recipe.key)
            return "already_right"
        return self._act(file_path, dest, recipe)

    def _act(self, file_path: Path, dest: Path, recipe: Recipe) -> str:
        """The picture changes: report, simulate, or write, as the mode tells."""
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
                raise imaging.ImagingError(f"cannot decode the output: {checked}")

        before = freed_size(file_path)
        try:
            self.replace_in_place(
                file_path, dest, write, reason=f"preset {recipe.name}", done_key=recipe.key
            )
        except imaging.NothingLeftError as exc:
            self.logger.warning(f"{file_path.name}: {exc}; not changed.")
            self.note(detail=str(exc))
            return "skipped_nothing_left"
        except (imaging.ImagingError, OSError) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            self.note(detail=str(exc)[:200])
            return "error"
        self.note(before=before, after=dest.stat().st_size, detail=recipe.name)
        return self.applied
