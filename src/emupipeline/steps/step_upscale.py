"""
Step 7 — Upscale de imagens com o upscayl-bin (EVS-WO-003 T6, D13).

Um upscaler só: o upscayl-bin (fork mantido do Real-ESRGAN-ncnn-vulkan; Vulkan,
roda em AMD/Intel/NVIDIA). O modelo é escolha de config (`upscale.model`), não
de programa. A nitidez final é do ImageMagick (`core.imaging`).

Uma chamada por imagem, em duas fases: o upscayl grava um arquivo temporário,
a nitidez (opcional) gera a versão final, e ela só passa a existir depois de
decodificar inteira. O código de saída do upscayl-bin não basta: com modelo
inexistente ou entrada ilegível ele sai com 0 (conferido no binário real).
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from emupipeline.core import imaging
from emupipeline.core.context import reverify_requested
from emupipeline.core.exec import run as run_program
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import atomic_write
from emupipeline.tools.locate import binary_path, installed_data_dir

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
INSTALL_HINT = "Instale com: emupipeline tools install upscayl"
NCNN_MAGIC = "7767517"  # primeira linha de todo .param do NCNN
TIMEOUT_S = 1800  # por imagem


def upscayl_command(  # noqa: PLR0913 — cada opção do upscayl-bin, nomeada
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
    """Linha de comando do upscayl-bin para uma imagem (usada pelo step e pelo benchmark)."""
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


def available_models(folder: Path) -> list[str]:
    """Modelos NCNN completos (.param + .bin) numa pasta."""
    return sorted(p.stem for p in folder.glob("*.param") if p.with_suffix(".bin").is_file())


def model_problem(folder: Path, model: str) -> str | None:
    """Por que `model` não pode ser usado (None = pode)."""
    param, weights = folder / f"{model}.param", folder / f"{model}.bin"
    if not (param.is_file() and weights.is_file()):
        found = ", ".join(available_models(folder)) or "nenhum"
        return f"Modelo '{model}' não está em {folder}. Disponíveis: {found}"
    with param.open(encoding="utf-8", errors="replace") as fh:
        first = fh.readline().strip()
    if first != NCNN_MAGIC:
        return f"{param} não é um modelo NCNN (primeira linha: {first[:40]!r})"
    return None


@register
class Upscaler(BaseProcessor):
    meta = StepMeta(
        id="upscale_images",
        menu_number=7,
        label="Upscaling de imagens (upscayl / Real-ESRGAN)",
        group="Imagens",
        description="Aumenta a resolução das imagens com redes neurais (GPU com Vulkan).",
        pipeline_order=999,
        destructive=True,
    )
    default_stat_labels = {"upscaled": "ampliadas"}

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
        self._gpu = str(getattr(up, "gpu_id", "auto"))
        self._jobs = str(getattr(up, "threads", "1:2:2"))
        self._post = bool(getattr(up, "post_process", True))
        self._unsharp = str(getattr(up, "unsharp", "0x1.0+1.0+0.02"))
        self._parallel = int(getattr(up, "parallel", 1))
        configured = getattr(up, "models_dir", None)
        self._models_dir: Path | None = Path(configured) if configured else None
        self._binary = ""
        self._src = Path()
        self._out = Path()
        self._reverify = False

    @property
    def threads(self) -> int:
        """Imagens ao mesmo tempo: `upscale.parallel` (uma GPU trabalha melhor com 1)."""
        return self._parallel

    # ------------------------------------------------------------------
    # Preparação
    # ------------------------------------------------------------------

    def _check_tool(self) -> bool:
        found = binary_path("upscayl-bin")
        if found is None:
            self.logger.error(f"upscayl-bin não encontrado. {INSTALL_HINT}")
            return False
        self._binary = found
        return True

    def _check_model(self) -> bool:
        """O modelo existe e é NCNN (o upscayl-bin aceitaria qualquer nome e 'teria sucesso')."""
        folder = self._models_dir or installed_data_dir("upscayl", "models")
        if folder is None or not folder.is_dir():
            self.logger.error(
                f"Modelos do upscaler não encontrados. {INSTALL_HINT} "
                "(ou indique upscale.models_dir)"
            )
            return False
        self._models_dir = folder
        problem = model_problem(folder, self._model)
        if problem:
            self.logger.error(problem)
            return False
        return True

    def run(self, **kwargs: Any) -> None:
        src = self._resolve_dir(
            self.config.get("paths", "upscale_input"), "Pasta de entrada (paths.upscale_input)"
        )
        out = self.config.get("paths", "upscale_output")
        if src is None:
            return
        if not out:
            self.logger.error("paths.upscale_output não configurado.")
            return
        if not (self._check_tool() and self._check_model()):
            return
        self._src, self._out = src.resolve(), Path(str(out)).resolve()
        self._reverify = reverify_requested() and self._mode == ExecutionMode.NORMAL
        files = [
            f
            for f in self.scan(self._src, extensions=IMAGE_EXTS)
            if not f.resolve().is_relative_to(self._out)
        ]
        if not files:
            self.logger.info("Nenhuma imagem para ampliar.")
            return
        self.logger.info(
            f"Upscale de {len(files)} imagem(ns): {self._model}, saída x{self._scale}, "
            f"{self._fmt}" + (f", nitidez {self._unsharp}" if self._post else "")
        )
        self.run_parallel(files)

    # ------------------------------------------------------------------
    # Uma imagem
    # ------------------------------------------------------------------

    def _command(self, src: Path, raw: Path) -> list[str]:
        return upscayl_command(
            self._binary,
            src,
            raw,
            model=self._model,
            models_dir=Path(str(self._models_dir)),
            scale=self._scale,
            fmt=self._fmt,
            tile=self._tile,
            gpu=self._gpu,
            jobs=self._jobs,
        )

    def _existing(self, dest: Path) -> str | None:
        """'skipped_exists' se a saída já existe e serve; None para (re)fazer."""
        if not self._reverify:
            return "skipped_exists"
        checked = imaging.decode_check(dest, parallel=True)
        if checked:
            self.note(detail=f"conferido: {checked}")
            return "skipped_exists"
        self.logger.warning(f"{dest.name} falhou na conferência ({checked}); refazendo.")
        self.discard(dest, reason=f"falhou na conferência: {checked}")
        return None

    def process_file(self, file_path: Path) -> str:  # noqa: PLR0911 — cada saída é um estado do relatório
        dest = (self._out / file_path.resolve().relative_to(self._src)).with_suffix(f".{self._fmt}")
        if dest.exists():
            skipped = self._existing(dest)
            if skipped:
                return skipped

        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="upscale",
                source=str(file_path),
                dest=str(dest),
                reason=f"{self._model} x{self._scale} → {self._fmt}",
            )
        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.debug(f"[DRY] Ampliaria: {file_path.name}")
            return "dry_run"

        dest.parent.mkdir(parents=True, exist_ok=True)
        raw = dest.with_name(f".{dest.stem}.raw.{self._fmt}")
        try:
            result = run_program(self._command(file_path, raw), timeout=TIMEOUT_S)
            said = " ".join(f"{result.stdout or ''} {result.stderr or ''}".split())[-200:]
            if result.returncode != 0:
                self.logger.error(
                    f"{file_path.name}: upscayl-bin saiu com {result.returncode}: {said}"
                )
                return "error"
            if not raw.is_file():
                self.logger.error(f"{file_path.name}: upscayl-bin não gravou a saída ({said})")
                return "error"
            with atomic_write(dest) as tmp:
                if self._post:
                    imaging.unsharp(raw, tmp.absolute(), self._unsharp, parallel=True)
                else:
                    shutil.copyfile(raw, tmp)
                checked = imaging.decode_check(tmp.absolute(), parallel=True)
                if not checked:
                    raise imaging.ImagingError(f"saída não decodifica: {checked}")
        except (imaging.ImagingError, OSError, subprocess.TimeoutExpired) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            self.note(detail=str(exc)[:200])
            return "error"
        finally:
            raw.unlink(missing_ok=True)

        self.note(
            before=file_path.stat().st_size,
            after=dest.stat().st_size,
            detail=f"{self._model} x{self._scale}",
        )
        self.logger.info(f"{file_path.name} → {dest.relative_to(self._out)}")
        return "upscaled"
