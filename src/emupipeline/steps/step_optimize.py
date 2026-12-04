"""
Step 8 — Otimização de vídeos com FFmpeg H.265/H.264.

Mudanças v5:
  - atomic_write: arquivo corrompido nunca substitui o original
  - smart_skip via ffprobe antes de qualquer processamento
  - Controle de oversubscription: python_workers = global_threads // 2
    para deixar metade dos cores para os processos ffmpeg
  - Deleção do original SEPARADA e APÓS commit bem-sucedido
  - Timeout de processo com kill de grupo (sem zombies)
  - ExecutionMode: dry_run e audit
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from typing import TYPE_CHECKING, Any

from emupipeline.core import verify
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.progress import human_duration, size_change
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import atomic_write, remove_stale_partials
from emupipeline.tools.locate import binary_or_name

if TYPE_CHECKING:
    from pathlib import Path

# Mapeamento codec → nome que o ffprobe retorna
_CODEC_NAMES: dict[str, set[str]] = {
    "libx265": {"hevc", "h265"},
    "libx264": {"h264", "avc"},
}

# Nome mostrado ao usuário
_CODEC_PRETTY: dict[str, str] = {"libx265": "H.265", "libx264": "H.264"}


@register
class VideoOptimizer(BaseProcessor):
    meta = StepMeta(
        id="optimize_videos",
        menu_number=8,
        label="Otimizar vídeos (FFmpeg H.265)",
        group="Vídeo & Metadados",
        description="Reencoda vídeos para H.265/H.264 com smart-skip.",
        pipeline_order=80,
        destructive=True,
    )

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("VideoOptimizer", mode=mode, audit=audit)

        vid = self.config.get("videos")
        self.codec = getattr(vid, "codec", "libx265")
        self.crf = getattr(vid, "crf", 28)
        self.preset = getattr(vid, "preset", "fast")
        self.smart_skip = getattr(vid, "smart_skip", True)
        self.delete_original = getattr(vid, "delete_original", True)
        self._extensions: set[str] = set(
            getattr(vid, "extensions", [".mp4", ".avi", ".mkv", ".mov", ".webm"])
        )
        self._target_codecs = _CODEC_NAMES.get(self.codec, set())
        pretty = _CODEC_PRETTY.get(self.codec, self.codec)
        self.stat_labels.update(
            {
                "skipped_codec": f"pulados — já estão em {pretty}",
                "optimized": f"reencodados para {pretty}",
            }
        )

        global_threads = self.threads
        self._python_workers = self._python_workers_formula(global_threads)
        self._ffmpeg_threads = str(max(1, global_threads // self._python_workers))

    @property
    def _target_codec_names(self) -> set[str]:
        """Nomes de codec que ffprobe retorna para o codec alvo configurado."""
        return self._target_codecs

    @staticmethod
    def _python_workers_formula(global_threads: int) -> int:
        """Metade dos workers para Python; outra metade fica livre para ffmpeg."""
        return max(1, global_threads // 2)

    def run(self, **kwargs: Any) -> None:
        videos_dir = self._resolve_dir(
            self.config.get("paths", "videos_dir"), "Diretório de vídeos"
        )
        if videos_dir is None:
            return
        if self._mode == ExecutionMode.NORMAL:
            n = remove_stale_partials(videos_dir)
            if n:
                self.logger.info(
                    f"{n} temporário(s) antigo(s) de execuções interrompidas removido(s)."
                )
        files = self.scan(videos_dir, extensions=self._extensions)
        self.run_parallel(files, threads=self._python_workers)

    def process_file(self, file_path: Path) -> str:  # noqa: C901, PLR0911 — função longa já existente; dividir pede testes por ramo (pendente)
        final_out = file_path.with_suffix(".mp4")

        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="optimize_video",
                source=str(file_path),
                dest=str(final_out),
                reason=f"→ {self.codec} crf={self.crf}",
                would_delete=self.delete_original and file_path != final_out,
            )

        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.debug(f"[DRY] Reencodaria: {file_path.name}")
            return "dry_run"

        # Smart-skip: verifica codec atual via ffprobe (apenas em modo NORMAL)
        current: str | None = None
        if self.smart_skip:
            current = self._probe_codec(file_path)
            if current and current.lower() in self._target_codecs:
                self.note(detail=f"codec atual: {current}")
                return "skipped_codec"

        try:
            before = file_path.stat().st_size
            start = time.monotonic()
            reason = f"reencodado para {_CODEC_PRETTY.get(self.codec, self.codec)}"
            # .mp4 de origem: a saída tem o mesmo nome; o antigo vai para a lixeira.
            with atomic_write(
                final_out, discard_existing=lambda old: self.discard(old, reason=reason)
            ) as tmp:
                self._run_ffmpeg(file_path, tmp)
                # ffmpeg pode sair com 0 e gerar arquivo vazio. Sem esta checagem,
                # um .mp4 seria trocado por 0 bytes.
                if tmp.stat().st_size == 0:
                    raise RuntimeError("ffmpeg terminou sem erro, mas gerou um arquivo vazio")
                # D2: confere o vídeo novo antes de ele tomar o lugar de qualquer coisa.
                checked = verify.video(tmp, file_path)
                if not checked:
                    raise RuntimeError(f"a saída não passou na conferência: {checked}")
            after = final_out.stat().st_size
            self._report_done(file_path, before, after, current, time.monotonic() - start)

            # Deleção SEPARADA e APÓS commit bem-sucedido
            if (
                self.delete_original
                and file_path != final_out
                and final_out.exists()
                and final_out.stat().st_size > 0
            ):
                self.discard(file_path, reason=reason)

            return "optimized"

        except subprocess.TimeoutExpired:
            self.logger.error(f"Timeout ao processar: {file_path.name}")
            self.note(detail="timeout do ffmpeg")
            return "error"
        except RuntimeError as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            self.note(detail=str(exc)[-200:])
            return "error"
        except Exception as exc:
            self.logger.error(f"Erro inesperado em {file_path.name}: {exc}", exc_info=True)
            self.note(detail=f"{type(exc).__name__}: {exc}")
            return "error"

    def _report_done(
        self, src: Path, before: int, after: int, codec_in: str | None, seconds: float
    ) -> None:
        """Uma linha no log e os tamanhos para o resumo e o relatório."""
        pretty = _CODEC_PRETTY.get(self.codec, self.codec)
        self.note(before=before, after=after, detail=f"{codec_in or '?'} → {pretty}")
        line = f"{src.name}: {size_change(before, after)} em {human_duration(seconds)}"
        if after > before:
            self.logger.warning(f"{line} — ficou maior que o original")
        else:
            self.logger.info(line)

    def _probe_codec(self, path: Path) -> str | None:
        try:
            r = subprocess.run(  # noqa: S603 — argumentos em lista, sem shell
                [
                    binary_or_name("ffprobe"),
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=codec_name",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            return r.stdout.strip() or None
        except Exception:  # noqa: BLE001 — erro de um item vira estado 'error'; nunca derruba o lote
            return None

    def _run_ffmpeg(self, src: Path, tmp: Path) -> None:
        cmd = [
            binary_or_name("ffmpeg"),
            "-y",
            "-i",
            str(src),
            "-c:v",
            self.codec,
            "-crf",
            str(self.crf),
            "-preset",
            self.preset,
            "-threads",
            self._ffmpeg_threads,
            "-c:a",
            "copy",
            str(tmp),
        ]
        self.logger.debug(f"ffmpeg: {' '.join(cmd)}")

        proc = subprocess.Popen(  # noqa: S603 — argumentos em lista, sem shell
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,  # grupo de processo separado
        )
        try:
            _, stderr = proc.communicate(timeout=3600)
        except subprocess.TimeoutExpired:
            # Mata todo o grupo de processo (evita zombies)
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                self.logger.debug(f"Processo ffmpeg {proc.pid} já terminou antes do SIGKILL")
            proc.wait()
            raise

        if proc.returncode != 0:
            err_msg = (stderr or b"").decode(errors="replace")[-300:]
            raise RuntimeError(f"ffmpeg falhou ({proc.returncode}): {err_msg}")
