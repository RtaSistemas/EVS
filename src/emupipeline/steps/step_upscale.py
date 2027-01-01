"""
Step upscale_images — upscale of pictures with upscayl-bin (EVS-WO-003 T6, D13).

One upscaler only: upscayl-bin (maintained fork of Real-ESRGAN-ncnn-vulkan; Vulkan, runs on
AMD/Intel/NVIDIA). The model is a selection of the config (`upscale.model`), not of the program.
ImageMagick does the final sharpness (`core.imaging`).

One call for each picture, in two phases: upscayl writes a temporary file, and the sharpness
(optional) makes the final version, which exists only after a full decode. The exit code of
upscayl-bin is not sufficient: with a model that does not exist or an unreadable input it ends with
0 (checked with the real program).

In place (EVS-WO-005): reads and writes in `paths.images`; the previous picture goes to
`.emupipeline-original/`. The record `core.done` prevents a second enlargement (2× does not become
4× in the next run): with any settings, and also after a different step (preset, normalize, convert)
changes the picture in place. To enlarge with a different model, restore the original (emupipeline
trash restore).
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core import done, imaging, limits, presets, triage, verify
from emupipeline.core.exec import run as run_program
from emupipeline.core.exec import was_stopped
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.progress import freed_size
from emupipeline.core.registry import register
from emupipeline.core.step_interface import After, StepMeta
from emupipeline.tools.locate import binary_path, installed_data_dir

if TYPE_CHECKING:
    from collections.abc import Iterator

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
INSTALL_HINT = "Install it with: emupipeline tools install upscayl"
NCNN_MAGIC = "7767517"  # first line of each .param of NCNN


def upscayl_command(  # noqa: PLR0913 — each option of upscayl-bin, with its name
    binary: str,
    src: Path,
    out: Path,
    *,
    model: str,
    models_dir: Path,
    scale: int,
    fmt: str,
    tile: int = 0,
    gpu: str = "auto",
    jobs: str = "1:2:2",
) -> list[str]:
    """Command line of upscayl-bin for a picture (the step and the benchmark use it)."""
    model_scale = re.search(r"x(\d)", model)
    cmd = [
        binary,
        "-i",
        str(src),
        "-o",
        str(out),
        "-n",
        model,
        "-m",
        str(models_dir),
        "-z",
        model_scale.group(1) if model_scale else "4",
        "-s",
        str(scale),
        "-f",
        fmt,
        "-t",
        str(tile),
        "-j",
        jobs,
    ]
    if gpu != "auto":
        cmd += ["-g", gpu]
    return cmd


def device_options(up: Any) -> dict[str, str]:
    """`gpu` and `jobs` of upscayl_command from `upscale` (step and benchmark)."""
    return {"gpu": str(getattr(up, "gpu_id", "auto")), "jobs": str(getattr(up, "threads", "1:2:2"))}


def available_models(folder: Path) -> list[str]:
    """Complete NCNN models (.param + .bin) in a folder."""
    return sorted(p.stem for p in folder.glob("*.param") if p.with_suffix(".bin").is_file())


def model_problem(folder: Path, model: str) -> str | None:
    """Why `model` cannot be used (None = it can)."""
    param, weights = folder / f"{model}.param", folder / f"{model}.bin"
    if not (param.is_file() and weights.is_file()):
        found = ", ".join(available_models(folder)) or "none"
        return f"The model '{model}' is not in {folder}. Available: {found}"
    with param.open(encoding="utf-8", errors="replace") as fh:
        first = fh.readline().strip()
    if first != NCNN_MAGIC:
        return f"{param} is not an NCNN model (first line: {first[:40]!r})"
    return None


@contextmanager
def models_folder(folder: Path) -> Iterator[Path]:
    """
    `folder` with a path that upscayl-bin accepts (it needs "models" in the path).

    A folder of the user with a different name is used through a temporary link `models`.
    """
    if "models" in str(folder):
        yield folder
        return
    with tempfile.TemporaryDirectory(prefix="emupipeline-") as tmp:
        link = Path(tmp) / "models"
        link.symlink_to(folder.resolve(), target_is_directory=True)
        yield link


@register
class Upscaler(BaseProcessor):
    meta = StepMeta(
        id="upscale_images",
        label="Enlarge pictures",
        group="Pictures",
        description=(
            "Increases the resolution of pictures with neural networks (GPU with Vulkan)."
        ),
        pipeline_order=999,
        destructive=True,
        needs=("paths.images",),
        position=54,
        after=(After("organize_images", "the new pictures go into the library only in that step"),),
    )
    default_stat_labels = {
        "upscaled": "enlarged (neural network)",
        "nearest_scaled": "pixel art (nearest neighbor)",
        "skipped_large_enough": "skipped — large already",
        "skipped_too_large": "skipped — the enlarged picture would be too large for the format",
        "already_done": "enlarged already",
        "dry_run_pixel_art": "  of these, pixel art (nearest neighbor)",
    }
    default_skip_hints = {
        "already_done": "a second enlargement would add to the first. For a different model "
        "or scale, restore the original first (emupipeline trash restore)",
    }

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("Upscaler", mode=mode, audit=audit)
        up = self.config.get("upscale")
        self._model = str(getattr(up, "model", "realesrgan-x4plus"))
        self._scale = int(getattr(up, "scale", 2))
        self._fmt = str(getattr(up, "output_format", "webp"))
        self._tile = int(getattr(up, "tile", 0))
        self._device = device_options(up)
        self._post_name = getattr(up, "post_preset", None)
        self._route = bool(getattr(up, "route", False))
        self._limit = int(getattr(up, "timeout_min", 0))
        self._max_side = int(getattr(up, "max_long_side", 0))
        self.skip_hints["skipped_large_enough"] = (
            f"the longest side is more than {self._max_side} px. Change this in "
            "upscale.max_long_side (0 = no limit)"
        )
        self._largest = imaging.max_side(self._fmt) // self._scale
        self.skip_hints["skipped_too_large"] = (
            f"with x{self._scale} in {self._fmt}, the longest side can be {self._largest} px. "
            "Change this in upscale.scale or upscale.output_format"
        )
        self._post: presets.Chain | None = None
        self._pixel = presets.parse([{"nearest_scale": {"factor": self._scale}}])
        self._thresholds = triage.Thresholds.from_config(self.config.get("imaging").triage)
        self._parallel = int(getattr(up, "parallel", 1))
        configured = getattr(up, "models_dir", None)
        self._models_dir: Path | None = Path(configured) if configured else None
        self._binary = ""
        # What changes the result: with a different value, the picture is enlarged again.
        self._key = ""

    @property
    def threads(self) -> int:
        """
        Pictures at the same time: `upscale.parallel` (a GPU works better with 1).

        Simulate and audit only measure the pictures, on the CPU: they use the normal workers.
        """
        return self._parallel if self._mode == ExecutionMode.NORMAL else super().threads

    @property
    def _many(self) -> bool:
        """More than one picture at the same time: ImageMagick uses one core only for each."""
        return self.threads > 1

    # ------------------------------------------------------------------
    # Preparation
    # ------------------------------------------------------------------

    def _check_tool(self) -> bool:
        found = binary_path("upscayl-bin")
        if found is None:
            self.logger.error(f"Cannot find upscayl-bin. {INSTALL_HINT}")
            return False
        self._binary = found
        return True

    def _check_model(self) -> bool:
        """The model exists and is NCNN (upscayl-bin would accept any name and 'succeed')."""
        folder = self._models_dir or installed_data_dir("upscayl", "models")
        if folder is None or not folder.is_dir():
            self.logger.error(
                f"Cannot find the models of the upscaler. {INSTALL_HINT} (or set "
                "upscale.models_dir)"
            )
            return False
        self._models_dir = folder
        problem = model_problem(folder, self._model)
        if problem:
            self.logger.error(problem)
            return False
        return True

    def space_factor(self, src: Path) -> float:
        """The output has scale² times the pixels of the input (and the PNG can grow with them)."""
        return float(self._scale**2)

    def run(self, **kwargs: Any) -> None:
        if not self.require_tools():  # D13: without the tool, stop here (each mode)
            return
        src = self._resolve_dir(
            self.config.get("paths", "images"), "Folder of pictures (paths.images)"
        )
        if src is None:
            return
        if not (self._check_tool() and self._check_model()):
            return
        self._post = presets.resolve(self._post_name) if self._post_name else None
        self._key = done.settings_key(
            {"model": self._model, "scale": self._scale, "fmt": self._fmt,
             "post": self._post_name, "route": self._route}
        )  # fmt: skip
        files = self.scan(src.resolve(), extensions=IMAGE_EXTS)
        files = self.unique_outputs(files, lambda p: p.with_suffix(f".{self._fmt}"))
        self.remove_leftovers(files)
        self.announce_space(files)
        if not files:
            self.logger.info(f"There are no pictures in {src}.")
            return
        self.logger.info(
            f"Enlarging {len(files)} picture(s) in place: {self._model}, x{self._scale}, "
            f"{self._fmt}"
            + (f", then {self._post_name}" if self._post else "")
            + (", method from the triage" if self._route else "")
        )
        with models_folder(Path(str(self._models_dir))) as self._models_dir:
            self.run_parallel(files)

    # ------------------------------------------------------------------
    # One picture
    # ------------------------------------------------------------------

    def _command(self, src: Path, raw: Path) -> list[str]:
        return upscayl_command(
            self._binary,
            src,
            raw,
            model=self._model,
            models_dir=Path(str(self._models_dir)),
            scale=self._scale,
            fmt="png",  # lossless until the end: the only compression is the one of the final file
            tile=self._tile,
            **self._device,
        )

    def _route_for(self, file_path: Path) -> str:  # noqa: PLR0911 — each return is a status of the report
        """neural | nearest | skipped_… (the reason to not enlarge)."""
        if problem := verify.quick_problem(file_path):
            self.logger.warning(f"{file_path.name}: {problem}; not enlarged.")
            self.note(detail=problem)
            return "skipped_bad_picture"
        if imaging.is_animated(file_path):  # it would become its first frame
            return "skipped_animated"
        # From the header: to measure or enlarge a very large picture only to skip it is expensive.
        info = imaging.identify(file_path.absolute(), parallel=self._many)
        side = max(info.width, info.height)
        if self._max_side and side > self._max_side:
            return "skipped_large_enough"
        if side > self._largest:
            self.note(detail=f"{info.width}x{info.height}")
            return "skipped_too_large"
        if min(info.width, info.height) < 2:  # 1 pixel: the network invents the color
            return "nearest"
        if not self._route:
            return "neural"
        store = self._mode == ExecutionMode.NORMAL  # simulate and audit only read the cache
        base = Path(self.config.base_dir)
        stats, _ = triage.facts(file_path, base, parallel=self._many, store=store)
        classes = triage.classify(stats, self._thresholds)
        return "nearest" if "pixel_art" in classes else "neural"

    def _nearest(self, file_path: Path, dest: Path) -> str:
        """Pixel art: enlargement by an integer with the nearest neighbor (the neural network blurs
        sprites)."""
        before = freed_size(file_path)

        def write(tmp: Path) -> None:
            imaging.apply(
                file_path.absolute(),
                tmp.absolute(),
                self._pixel,
                fmt=self._fmt,
                parallel=self._many,
                lossless=True,
            )
            _must_decode(tmp, parallel=self._many)

        try:
            self.replace_in_place(
                file_path, dest, write, reason=f"upscale x{self._scale}", done_key=self._key
            )
        except (imaging.ImagingError, OSError) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            return "error"
        self.note(before=before, after=dest.stat().st_size, detail=f"nearest x{self._scale}")
        return "nearest_scaled"

    def process_file(self, file_path: Path) -> str:  # noqa: PLR0911 — each return is a status of the report
        # Without a key: what the upscale enlarged is not enlarged again, also with a different
        # scale or model (the enlargements would add).
        if self.already_done(file_path):
            return "already_done"
        dest = file_path.with_suffix(f".{self._fmt}")

        # Only reads, in each mode: the simulation counts what the real run will do.
        try:
            route = self._route_for(file_path)
        except (
            imaging.ImagingError,
            OSError,
        ) as exc:  # unreadable: it does not become an enlarged picture
            self.logger.error(f"{file_path.name}: {exc}")
            self.note(detail=str(exc)[:200])
            return "error"
        if route.startswith("skipped"):
            return route
        how = "nearest neighbor" if route == "nearest" else self._model

        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="upscale",
                source=str(file_path),
                dest=str(dest),
                reason=f"{how} x{self._scale} → {self._fmt}",
            )
        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.debug(f"[DRY] Would enlarge: {file_path.name} ({how})")
            if route == "nearest":
                self.update_stat("dry_run_pixel_art")
            return "dry_run"

        if route == "nearest":
            return self._nearest(file_path, dest)
        return self._neural(file_path, dest)

    def _neural(self, file_path: Path, dest: Path) -> str:  # noqa: PLR0911 — each return is a status of the report
        """upscayl-bin → preset (optional) → decode → in place (the previous one is kept)."""
        before = freed_size(file_path)
        raw = dest.with_name(f".{dest.stem}.raw.png")
        # upscayl-bin does not read the rotation mark or CMYK: it gets the picture ready.
        ready = dest.with_name(f".{dest.stem}.src.png")
        try:
            imaging.apply(
                file_path.absolute(), ready.absolute(), _AS_IS, fmt="png", parallel=self._many
            )
            result = run_program(self._command(ready, raw), timeout=limits.seconds(self._limit))
            said = " ".join(f"{result.stdout or ''} {result.stderr or ''}".split())[-200:]
            if was_stopped(result.returncode):
                self.logger.warning(
                    f"{file_path.name}: interrupted (Ctrl+C); the original was kept"
                )
                return "interrupted"
            if result.returncode != 0:
                self.logger.error(
                    f"{file_path.name}: upscayl-bin stopped with {result.returncode}: {said}"
                )
                return "error"
            if not raw.is_file():
                self.logger.error(
                    f"{file_path.name}: upscayl-bin did not write the output ({said})"
                )
                return "error"

            _must_decode(raw, parallel=self._many)
            checked = imaging.same_picture(
                ready.absolute(), raw.absolute(), scale=self._scale, parallel=self._many
            )
            if not checked:
                raise imaging.ImagingError(
                    f"{checked}. The original was kept. The cause can be the memory or the "
                    "driver of the GPU: try a smaller upscale.tile (example: 128)"
                )

            def write(tmp: Path) -> None:
                post = self._post if self._post is not None else _AS_IS
                imaging.apply(
                    raw.absolute(), tmp.absolute(), post, fmt=self._fmt, parallel=self._many
                )
                _must_decode(tmp, parallel=self._many)

            self.replace_in_place(
                file_path, dest, write, reason=f"upscale {self._model}", done_key=self._key
            )
        except subprocess.TimeoutExpired:
            why = limits.exceeded(self._limit, "upscale.timeout_min")
            self.logger.error(f"{file_path.name}: {why}")
            self.note(detail=why)
            return "error"
        except (imaging.ImagingError, OSError) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            self.note(detail=str(exc)[:200])
            return "error"
        finally:
            raw.unlink(missing_ok=True)
            ready.unlink(missing_ok=True)

        self.note(before=before, after=dest.stat().st_size, detail=f"{self._model} x{self._scale}")
        self.logger.info(f"{file_path.name} → {dest.name} (enlarged in place)")
        return "upscaled"


_AS_IS = presets.Chain()  # no operation: it only changes the format


def _must_decode(tmp: Path, *, parallel: bool) -> None:
    """Raise if the output does not fully decode (the original stays as it is)."""
    checked = imaging.decode_check(tmp.absolute(), parallel=parallel)
    if not checked:
        raise imaging.ImagingError(f"cannot decode the output: {checked}")
