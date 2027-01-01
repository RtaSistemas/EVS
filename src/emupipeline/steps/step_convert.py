"""
Step convert_webp — Conversão PNG/JPG → WebP, no lugar (EVS-WO-005).

- ImageMagick (core.imaging) converte; o WebP é decodificado antes de existir (D2).
- O WebP fica na mesma pasta; o PNG/JPG vai para `.emupipeline-original/` só
  depois disso (antes, um step separado apagava os originais).
- WebP que já existe, decodifica e foi feito deste mesmo PNG (mesmo conteúdo e mesma
  qualidade; registro em core.done): o PNG é guardado sem converter de novo.
  PNG diferente (arte nova vinda do step organize_images) ou WebP que não decodifica: converte de
  novo e o WebP anterior também vai para a pasta de originais.
- WebP que já existe e é outra imagem (o desenho é diferente): ficam os dois, com aviso.
- Não converte, e diz por quê: arquivo que não é uma imagem inteira e imagem maior que o
  WebP aceita.
- threads: o trabalho é do `magick` (um processo por imagem, uma thread cada).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from emupipeline.core import done, imaging, verify
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.hashing import file_sha256
from emupipeline.core.processor import BaseProcessor, ExecutorType
from emupipeline.core.progress import freed_size, size_change
from emupipeline.core.registry import register
from emupipeline.core.step_interface import After, StepMeta


@register
class WebPConverter(BaseProcessor):
    meta = StepMeta(
        id="convert_webp",
        label="Convert to WebP",
        group="Pictures",
        description=(
            "Converts PNG/JPG to WebP in place; the original goes to .emupipeline-original."
        ),
        pipeline_order=60,
        destructive=True,
        needs=("paths.images",),
        after=(
            After("organize_images", "the new pictures go into the library only in that step"),
            After(
                "upscale_images",
                ("to enlarge a WebP is to start from a picture that lost quality already"),
            ),
            After("image_presets", "a preset on a WebP compresses the picture two times"),
            After("image_normalize", "to normalize a WebP compresses the picture two times"),
        ),
    )
    default_stat_labels = {
        "converted": "converted",
        "already_converted": "already had a WebP of this picture (original kept)",
        "skipped_other_picture": (
            "skipped — there is a WebP with the same name and a different picture"
        ),
        "skipped_too_large": "skipped — larger than the maximum size of WebP",
    }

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

    def run(self, **kwargs: Any) -> None:
        if not self.require_tools():  # D13: sem a ferramenta, para aqui (todo modo)
            return
        source_dir = self._resolve_dir(
            self.config.get("paths", "images"), "Folder of pictures (paths.images)"
        )
        if source_dir is None:
            return
        found = self.scan(source_dir, extensions=self._src_exts)
        files = self.unique_outputs(found, lambda p: p.with_suffix(".webp"))
        if self._mode == ExecutionMode.NORMAL:
            for left in set(found) - set(files):  # na próxima execução o par já não existe
                self.mark_done(left, self._left_out(left))
        self.remove_leftovers(files)
        self.announce_space(files)
        self.run_parallel(files)

    @staticmethod
    def _left_out(path: Path) -> str:
        """Chave de "pulado: outro arquivo virou este WebP" (renomeado, a chave é outra)."""
        return done.settings_key({"left_out": path.with_suffix(".webp").name})

    def _has_records(self, path: Path) -> bool:
        """`path` é resultado de algum step (core.done)?"""
        return done.has_records(Path(self.config.base_dir), file_sha256(path))

    @staticmethod
    def _same(picture: Path, webp: Path) -> bool:
        """O WebP é esta imagem, talvez ampliada? (Sem como comparar: não.)"""
        try:
            return bool(imaging.same_picture(picture.absolute(), webp.absolute(), scale=None))
        except imaging.ImagingError:
            return False

    @staticmethod
    def _too_large(picture: Path) -> str | None:
        """O tamanho da imagem, se ela passa do que o WebP aceita."""
        try:
            info = imaging.identify(picture.absolute(), parallel=True)
        except imaging.ImagingError:
            return None
        if max(info.width, info.height) <= imaging.WEBP_MAX_SIDE:
            return None
        return f"{info.width}x{info.height}"

    def _refuse(self, file_path: Path) -> str | None:
        """O status de um arquivo que não vira WebP (estragado, animação), ou None."""
        if problem := verify.quick_problem(file_path):
            self.logger.warning(f"{file_path.name}: {problem}; not converted.")
            self.note(detail=problem)
            return "skipped_bad_picture"
        if imaging.is_animated(file_path):  # viraria o primeiro quadro
            return "skipped_animated"
        return None

    def _keep_webp(self, file_path: Path, dest: Path, key: str) -> str | None:
        """O WebP que já existe fica? O status (o PNG foi guardado, ou ficam os dois), ou None."""
        checked = verify.image(dest)
        if not checked:
            self.logger.warning(f"cannot decode {dest.name} ({checked}); it is made again.")
        elif (known := self.already_done(dest, key)) or not self._has_records(dest):
            # Sem registro nenhum: WebP de uma versão anterior (talvez ampliado e com
            # preset) ou do usuário. Ele fica; refazer perderia esse trabalho.
            if not known and not self._same(file_path, dest):
                self.logger.warning(
                    f"{file_path.name}: {dest.name} is a different picture; the two were kept "
                    "(change the name of one or delete it)."
                )
                return "skipped_other_picture"
            self.discard(file_path, reason=f"{dest.name} was made from this picture already")
            self.note(detail=f"{dest.name} existed already; original kept")
            return "already_converted"
        elif self.already_done(file_path, self._left_out(file_path)):
            self.logger.warning(
                f"{file_path.name}: {dest.name} was made from a different file with this "
                "name; this one was skipped (change the name of one of the two)."
            )
            return "skipped_collision"
        else:
            self.logger.info(
                f"{file_path.name} is different from the source of {dest.name}; it is made again."
            )
        return None

    def _failed(self, file_path: Path, exc: Exception) -> str:
        """O status de uma conversão que falhou, com o motivo no log."""
        if size := self._too_large(file_path):
            self.logger.warning(
                f"{file_path.name}: {size}; the maximum side of a WebP is "
                f"{imaging.WEBP_MAX_SIDE} pixels."
            )
            return "skipped_too_large"
        self.logger.error(f"Error in the conversion of {file_path.name}: {exc}")
        self.note(detail=f"{type(exc).__name__}: {exc}")
        return "error"

    def process_file(self, file_path: Path) -> str:
        dest = file_path.with_suffix(".webp")
        if refused := self._refuse(file_path):
            return refused
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="convert_to_webp",
                source=str(file_path),
                dest=str(dest),
                reason=f"{file_path.suffix.upper()} → WebP q={self.quality}",
                would_delete=True,
            )
        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.debug(f"[DRY] Would convert: {file_path.name}")
            return "dry_run"

        # O WebP lembra de qual PNG (conteúdo) e com qual qualidade foi feito.
        key = done.settings_key({"quality": self.quality, "source": file_sha256(file_path)})
        if dest.exists() and (kept := self._keep_webp(file_path, dest, key)):
            return kept

        def write(tmp: Path) -> None:
            imaging.to_webp(
                file_path.absolute(), tmp.absolute(), quality=self.quality, parallel=True
            )
            checked = imaging.decode_check(tmp.absolute(), parallel=True)
            if not checked:
                raise imaging.ImagingError(f"cannot decode the output: {checked}")

        before = freed_size(
            file_path
        )  # link do step organize_images: 0 (o PNG da caixa continua lá)
        was_link = file_path.is_symlink()
        try:
            self.replace_in_place(
                file_path, dest, write, reason=f"converted to WebP q={self.quality}"
            )
        except Exception as exc:  # noqa: BLE001 — erro de um item vira estado 'error'; nunca derruba o lote
            return self._failed(file_path, exc)
        self.mark_done(dest, key)
        after = dest.stat().st_size
        link = " (it was a link: no space was made free)" if was_link else ""
        self.note(before=before, after=after, detail=f"→ {dest.name}{link}")
        self.logger.debug(f"{file_path.name}: {size_change(before, after)}")
        return "converted"
