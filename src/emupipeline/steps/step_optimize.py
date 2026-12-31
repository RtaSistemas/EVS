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

import json
import re
import signal
import subprocess
import time
from typing import TYPE_CHECKING, Any

from emupipeline.core import done, limits, space, verify
from emupipeline.core.exec import run as run_program
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.progress import human_duration, size_change
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import remove_stale_partials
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
        label="Reduzir vídeos (H.265)",
        group="Vídeo & Metadados",
        description="Reencoda vídeos para H.265/H.264 com smart-skip.",
        pipeline_order=80,
        destructive=True,
        needs=("paths.videos",),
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
        self._limit = int(getattr(vid, "timeout_min", 0))
        self.skip_hints["skipped_codec"] = "para recodificar assim mesmo: videos.smart_skip=false"
        self._extensions: set[str] = set(
            getattr(vid, "extensions", [".mp4", ".avi", ".mkv", ".mov", ".webm"])
        )
        self._target_codecs = _CODEC_NAMES.get(self.codec, set())
        pretty = _CODEC_PRETTY.get(self.codec, self.codec)
        self.stat_labels.update(
            {
                "skipped_codec": f"pulados — já estão em {pretty}",
                "optimized": f"reencodados para {pretty}",
                "interrupted": "interrompidos (Ctrl+C)",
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
        if not self.require_tools():  # D13: sem o ffmpeg, para aqui (todo modo)
            return
        videos_dir = self._resolve_dir(
            self.config.get("paths", "videos"), "Pasta de vídeos (paths.videos)"
        )
        if videos_dir is None:
            return
        files = self.scan(videos_dir, extensions=self._extensions)
        if self._mode == ExecutionMode.NORMAL:
            # Só nas pastas em que o step grava (as dos vídeos) e só os do programa.
            outs = [f.with_suffix(".mp4") for f in files]
            n = sum(
                remove_stale_partials(d, legacy_dests=outs)
                for d in sorted({f.parent for f in files})
            )
            if n:
                self.logger.info(
                    f"{n} temporário(s) antigo(s) de execuções interrompidas removido(s)."
                )
        # intro.avi vira intro.mp4: se já existe outro intro.mp4, um deles fica de fora.
        files = self.unique_outputs(files, lambda p: p.with_suffix(".mp4"))
        self.announce_space(files)
        self.run_parallel(files, threads=self._python_workers)

    def process_file(self, file_path: Path) -> str:  # noqa: C901, PLR0911 — função longa já existente; dividir pede testes por ramo (pendente)
        final_out = file_path.with_suffix(".mp4")

        # Smart-skip: lê o codec atual (ffprobe, só leitura) em todo modo, para simular
        # e auditar contarem o mesmo que a execução real.
        current: str | None = None
        if self.smart_skip:
            current = self._probe_codec(file_path)
            if current and current.lower() in self._target_codecs:
                self.note(detail=f"codec atual: {current}")
                return "skipped_codec"

        # Uma tentativa anterior com estas opções já saiu maior: não gasta horas de novo.
        key = done.settings_key({"codec": self.codec, "crf": self.crf, "preset": self.preset})
        if self.already_done(file_path, key):
            self.note(detail="numa tentativa anterior, o novo saiu maior")
            return "kept_smaller"

        left_out = self._left_out(file_path)
        if left_out:
            self.logger.warning(
                f"{file_path.name}: {left_out} não cabe(m) no MP4 e fica(m) só no original."
            )

        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="optimize_video",
                source=str(file_path),
                dest=str(final_out),
                reason=f"→ {self.codec} crf={self.crf}",
                would_delete=True,
            )

        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.debug(f"[DRY] Reencodaria: {file_path.name}")
            return "dry_run"

        try:
            before = file_path.stat().st_size
            start = time.monotonic()
            reason = f"reencodado para {_CODEC_PRETTY.get(self.codec, self.codec)}"

            def write(tmp: Path) -> None:
                self._run_ffmpeg(file_path, tmp)
                # ffmpeg pode sair com 0 e gerar arquivo vazio. Sem esta checagem,
                # um .mp4 seria trocado por 0 bytes.
                if tmp.stat().st_size == 0:
                    raise RuntimeError("ffmpeg terminou sem erro, mas gerou um arquivo vazio")
                # D2: confere o vídeo novo antes de ele tomar o lugar de qualquer coisa.
                checked = verify.video(tmp, file_path)
                if not checked:
                    raise RuntimeError(f"a saída não passou na conferência: {checked}")

                if tmp.stat().st_size >= before:
                    raise _NotSmaller(f"o novo teria {size_change(before, tmp.stat().st_size)}")

            # No lugar (WO-005): o vídeo anterior (mesmo .mp4, ou o .avi/.mkv) vai para
            # .emupipeline-original só depois de o novo passar na conferência.
            self.replace_in_place(file_path, final_out, write, reason=reason)
            after = final_out.stat().st_size
            self._report_done(file_path, before, after, current, time.monotonic() - start)
            return "optimized"

        except _NotSmaller as exc:
            self.mark_done(file_path, key)
            self.logger.info(f"{file_path.name}: {exc}; o original ficou")
            self.note(detail=str(exc))
            return "kept_smaller"
        except _Interrupted:
            # Ctrl+C (ou SIGTERM) chega também ao ffmpeg: não é um defeito do arquivo.
            self.logger.warning(f"{file_path.name}: interrompido (Ctrl+C); o original ficou")
            self.note(detail="interrompido")
            return "interrupted"
        except subprocess.TimeoutExpired:
            why = limits.exceeded(self._limit, "videos.timeout_min")
            self.logger.error(f"{file_path.name}: {why}")
            self.note(detail=why)
            return "error"
        except (RuntimeError, space.NotEnoughSpace) as exc:
            self.logger.error(f"{file_path.name}: {exc}")
            self.note(detail=str(exc)[:200])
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
        self.logger.info(f"{src.name}: {size_change(before, after)} em {human_duration(seconds)}")

    def _left_out(self, path: Path) -> str:
        """O que o arquivo tem e o MP4 não guarda: anexos (fontes) e faixas de dados."""
        try:
            r = run_program(
                [
                    binary_or_name("ffprobe"),
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_type,codec_name,codec_tag_string:stream_tags=filename",
                    "-of",
                    "json",
                    str(path),
                ],
                timeout=30,
            )
            streams = json.loads(r.stdout)["streams"]
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            return ""  # ilegível: o ffmpeg vai dizer por quê
        attached = [s for s in streams if s.get("codec_type") == "attachment"]
        names = [str(s["tags"]["filename"]) for s in attached if s.get("tags", {}).get("filename")]
        # Capítulos (bin_data) e código de tempo (tmcd) o ffmpeg recria ou não fazem falta.
        data = [
            s
            for s in streams
            if s.get("codec_type") == "data"
            and s.get("codec_name") != "bin_data"
            and s.get("codec_tag_string") != "tmcd"
        ]
        parts = []
        if attached:
            shown = f" ({', '.join(names)})" if names else ""
            parts.append(f"{len(attached)} anexo(s){shown}")
        if data:
            parts.append(f"{len(data)} faixa(s) de dados")
        return " e ".join(parts)

    def _probe_codec(self, path: Path) -> str | None:
        try:
            r = run_program(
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
            # Todas as faixas de vídeo, áudio e legenda (sem -map, o ffmpeg leva uma de
            # cada e a conferência reprova). Anexos e dados ficam: o MP4 não os guarda.
            "-map",
            "0:v",
            "-map",
            "0:a?",
            "-map",
            "0:s?",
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
            # A saída é sempre .mp4: legenda de texto vira mov_text. Legenda em imagem
            # (PGS, VobSub) não cabe no MP4; o ffmpeg falha e o original fica.
            "-c:s",
            "mov_text",
            str(tmp),
        ]
        self.logger.debug(f"ffmpeg: {' '.join(cmd)}")

        # No timeout o ffmpeg é morto e TimeoutExpired sobe (core.exec).
        result = run_program(cmd, timeout=limits.seconds(self._limit), text=False)
        if result.returncode != 0:
            stderr = (result.stderr or b"").decode(errors="replace")
            if _interrupted(result.returncode, stderr):
                raise _Interrupted
            raise RuntimeError(f"ffmpeg falhou ({result.returncode}): {_ffmpeg_reason(stderr)}")


_STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)
_SIGNAL_LINE = re.compile(r"received signal (\d+)")


class _Interrupted(Exception):  # noqa: N818 — é um estado, não um erro do arquivo
    """O ffmpeg parou por Ctrl+C (SIGINT) ou SIGTERM."""


class _NotSmaller(Exception):  # noqa: N818 — é um estado, não um erro do arquivo
    """O vídeo novo não ficou menor: trocar perderia qualidade e espaço."""


def _interrupted(returncode: int, stderr: str) -> bool:
    """O ffmpeg saiu por Ctrl+C/SIGTERM? Morto pelo sinal (código negativo) ou saindo
    com 255 e "received signal 2" (ele trata o sinal e sai sozinho)."""
    if returncode in tuple(-s for s in _STOP_SIGNALS):
        return True
    found = _SIGNAL_LINE.search(stderr)
    return returncode == 255 and found is not None and int(found.group(1)) in _STOP_SIGNALS


_REASON_LINES = 2  # o ffmpeg termina com o motivo; a linha antes dá o contexto
_REASON_CHARS = 300


def _ffmpeg_reason(stderr: str) -> str:
    """As últimas linhas com texto do stderr do ffmpeg, inteiras e no máximo 300 caracteres
    (cortado no fim, com "…"); o andamento e a lista de faixas antes delas ficam de fora."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    text = " — ".join(lines[-_REASON_LINES:]) or "(sem mensagem)"
    if len(text) > _REASON_CHARS:
        text = text[: _REASON_CHARS - 1] + "…"
    return text
