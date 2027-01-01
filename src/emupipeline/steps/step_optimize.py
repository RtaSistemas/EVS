"""
Step optimize_videos — Otimização de vídeos com FFmpeg H.265/H.264.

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

import re
import subprocess
import time
from typing import TYPE_CHECKING, Any

from emupipeline.core import done, limits, space, verify
from emupipeline.core.exec import STOP_SIGNALS, was_stopped
from emupipeline.core.exec import run as run_program
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.media import Media, last_frame, probe
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.progress import human_duration, size_change
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.tools.locate import binary_or_name

if TYPE_CHECKING:
    from pathlib import Path

# Codec escolhido → os que o smart-skip deixa como estão (nomes do ffprobe). O AV1 é mais
# eficiente que o H.265: reencodar só perderia qualidade.
_CODEC_NAMES: dict[str, set[str]] = {
    "libx265": {"hevc", "h265", "av1"},
    "libx264": {"h264", "avc"},
}

# Áudio que o MP4 guarda e os players tocam: copiado. O resto (PCM, ADPCM, WMA…) vira AAC.
_MP4_AUDIO = {"aac", "mp3", "mp2", "ac3", "eac3", "dts", "opus", "vorbis", "flac", "alac"}

# Nome mostrado ao usuário
_CODEC_PRETTY: dict[str, str] = {"libx265": "H.265", "libx264": "H.264"}


@register
class VideoOptimizer(BaseProcessor):
    meta = StepMeta(
        id="optimize_videos",
        label="Optimize videos (H.265)",
        group="Videos & Metadata",
        description="Encodes videos to H.265/H.264 and skips the videos that are ready.",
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
        self.skip_hints["skipped_codec"] = "to encode them also: videos.smart_skip=false"
        self._extensions: set[str] = set(
            getattr(vid, "extensions", [".mp4", ".avi", ".mkv", ".mov", ".webm"])
        )
        self._good_codecs = _CODEC_NAMES.get(self.codec, set())
        pretty = _CODEC_PRETTY.get(self.codec, self.codec)
        better = " or AV1" if "av1" in self._good_codecs else ""
        self.stat_labels.update(
            {
                "skipped_codec": f"skipped — already in {pretty}{better}",
                "already_done": "encoded with these options already",
                "optimized": f"encoded to {pretty}",
            }
        )

        global_threads = self.threads
        self._python_workers = self._python_workers_formula(global_threads)
        self._ffmpeg_threads = str(max(1, global_threads // self._python_workers))

    @staticmethod
    def _python_workers_formula(global_threads: int) -> int:
        """Metade dos workers para Python; outra metade fica livre para ffmpeg."""
        return max(1, global_threads // 2)

    def run(self, **kwargs: Any) -> None:
        if not self.require_tools():  # D13: sem o ffmpeg, para aqui (todo modo)
            return
        videos_dir = self._resolve_dir(
            self.config.get("paths", "videos"), "Folder of videos (paths.videos)"
        )
        if videos_dir is None:
            return
        files = self.scan(videos_dir, extensions=self._extensions)
        self.remove_leftovers(files, dests=[f.with_suffix(".mp4") for f in files])
        # intro.avi vira intro.mp4: se já existe outro intro.mp4, um deles fica de fora.
        files = self.unique_outputs(files, lambda p: p.with_suffix(".mp4"))
        self.announce_space(files)
        self.run_parallel(files, threads=self._python_workers)

    def process_file(self, file_path: Path) -> str:
        """Lê as faixas do vídeo, decide, e só então reencoda (ou relata, ou simula)."""
        try:
            media = None if file_path.stat().st_size == 0 else probe(file_path)
        except (OSError, subprocess.SubprocessError) as exc:  # a ferramenta, não o arquivo
            return self._failed(file_path, f"ffprobe did not run: {exc}")
        if media is None or media.video is None:
            return self._bad(file_path, _why_bad(file_path, media))
        current = media.video.codec

        # Smart-skip em todo modo, para simular e auditar contarem como a execução real.
        if self.smart_skip and current.lower() in self._good_codecs:
            self.note(detail=f"current codec: {current}")
            return "skipped_codec"
        if state := self._known(file_path):
            return state
        if left_out := _left_out(media):
            self.logger.warning(
                f"{file_path.name}: {left_out} cannot go into an MP4 and stay(s) only in the "
                "original."
            )
        return self._act(file_path, media)

    def _key(self, result: str) -> str:
        """Chave do registro (core.done): as opções que mudam o vídeo, e o que deu nele."""
        options = {"codec": self.codec, "crf": self.crf, "preset": self.preset}
        return done.settings_key(options if result == "kept" else {**options, "result": result})

    def _known(self, file_path: Path) -> str:
        """O que uma execução anterior com estas opções já descobriu deste vídeo."""
        if self.already_done(file_path, self._key("kept")):  # não gasta horas de novo
            self.note(detail="in a run before this one, the new file was larger")
            return "kept_smaller"
        if self.already_done(file_path, self._key("bad")):
            return self._bad(file_path, "cut (found in a run before this one)")
        if self.already_done(file_path, self._key("made")):
            return "already_done"
        return ""

    def _bad(self, file_path: Path, why: str) -> str:
        """O defeito é do arquivo: pula com o motivo e não conta para parar o lote."""
        self.logger.warning(f"{file_path.name}: {why}; not changed.")
        self.note(detail=why)
        return "skipped_bad_video"

    def _failed(self, file_path: Path, why: str) -> str:
        self.logger.error(f"{file_path.name}: {why}")
        self.note(detail=why[:200])
        return "error"

    def _act(self, file_path: Path, media: Media) -> str:  # noqa: PLR0911 — um estado por desfecho
        final_out = file_path.with_suffix(".mp4")
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="optimize_video",
                source=str(file_path),
                dest=str(final_out),
                reason=f"→ {self.codec} crf={self.crf}",
                would_delete=True,
            )

        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.debug(f"[DRY] Would encode: {file_path.name}")
            return "dry_run"

        try:
            before = file_path.stat().st_size
            start = time.monotonic()
            reason = f"encoded to {_CODEC_PRETTY.get(self.codec, self.codec)}"

            # No lugar (WO-005): o vídeo anterior (mesmo .mp4, ou o .avi/.mkv) vai para
            # .emupipeline-original só depois de o novo passar na conferência.
            # Com o smart-skip, o codec já diz que foi feito: não lê a saída para registrar.
            made = None if self.smart_skip else self._key("made")
            self.replace_in_place(
                file_path, final_out, lambda tmp: self._write_new(file_path, media, tmp),
                reason=reason, done_key=made,
            )  # fmt: skip
            after = final_out.stat().st_size
            self._report_done(file_path, before, after, media, time.monotonic() - start)
            return "optimized"

        except _NotSmaller as exc:
            self.mark_done(file_path, self._key("kept"))
            self.logger.info(f"{file_path.name}: {exc}; the original was kept")
            self.note(detail=str(exc))
            return "kept_smaller"
        except _BadVideo as exc:
            self.mark_done(file_path, self._key("bad"))
            return self._bad(file_path, str(exc))
        except _Interrupted:
            # Ctrl+C (ou SIGTERM) chega também ao ffmpeg: não é um defeito do arquivo.
            self.logger.warning(f"{file_path.name}: interrupted (Ctrl+C); the original was kept")
            self.note(detail="interrupted")
            return "interrupted"
        except subprocess.TimeoutExpired:
            return self._failed(file_path, limits.exceeded(self._limit, "videos.timeout_min"))
        except (RuntimeError, space.NotEnoughSpace) as exc:
            return self._failed(file_path, str(exc))
        except Exception as exc:
            self.logger.error(f"Unexpected error in {file_path.name}: {exc}", exc_info=True)
            self.note(detail=f"{type(exc).__name__}: {exc}")
            return "error"

    def _write_new(self, file_path: Path, media: Media, tmp: Path) -> None:
        """Grava o vídeo novo em `tmp` e confere; levanta se ele não pode tomar o lugar."""
        before = file_path.stat().st_size
        self._run_ffmpeg(file_path, tmp, media)
        # ffmpeg pode sair com 0 e gerar arquivo vazio. Sem esta checagem,
        # um .mp4 seria trocado por 0 bytes.
        if tmp.stat().st_size == 0:
            raise RuntimeError("ffmpeg stopped without an error, but made an empty file")
        # D2: confere o vídeo novo antes de ele tomar o lugar de qualquer coisa.
        checked = verify.video(tmp, file_path)
        if not checked:
            if cut := self._cut_short(file_path, media):
                raise _BadVideo(cut)
            raise RuntimeError(f"the output did not pass the check: {checked}")

        if tmp.stat().st_size >= before:
            raise _NotSmaller(f"the new file would have {size_change(before, tmp.stat().st_size)}")

    def _report_done(
        self, src: Path, before: int, after: int, media: Media, seconds: float
    ) -> None:
        """Uma linha no log e os tamanhos para o resumo e o relatório."""
        was = media.video.codec if media.video else "?"
        detail = f"{was} → {_CODEC_PRETTY.get(self.codec, self.codec)}"
        sounds = sorted({a.codec for a in media.of("audio") if a.codec not in _MP4_AUDIO})
        if sounds:
            detail += f", audio {', '.join(sounds)} → AAC"
        self.note(before=before, after=after, detail=detail)
        self.logger.info(
            f"{src.name}: {size_change(before, after)} in {human_duration(seconds)} ({detail})"
        )

    def _cut_short(self, path: Path, media: Media) -> str:
        """O vídeo acaba antes do que o cabeçalho diz (download ou cópia pela metade)?"""
        end = last_frame(path)
        if end is None or media.duration is None:
            return ""
        if media.duration - end <= verify.DURATION_TOLERANCE_S:
            return ""
        return f"cut: it has {end:.0f} s of {media.duration:.0f} s"

    def _run_ffmpeg(self, src: Path, tmp: Path, media: Media) -> None:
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
            *_per_stream(media),
            str(tmp),
        ]
        self.logger.debug(f"ffmpeg: {' '.join(cmd)}")

        # No timeout o ffmpeg é morto e TimeoutExpired sobe (core.exec).
        result = run_program(cmd, timeout=limits.seconds(self._limit), text=False)
        if result.returncode != 0:
            stderr = (result.stderr or b"").decode(errors="replace")
            if _interrupted(result.returncode, stderr):
                raise _Interrupted
            raise RuntimeError(f"ffmpeg failed ({result.returncode}): {_ffmpeg_reason(stderr)}")


def _per_stream(media: Media) -> list[str]:
    """O que uma faixa pede além do geral (na saída, a n-ésima de cada tipo)."""
    args: list[str] = []
    for n, video in enumerate(media.of("video")):
        if video.is_cover:  # uma imagem: copiada como capa, não vira um vídeo
            args += [f"-c:v:{n}", "copy", f"-disposition:v:{n}", "attached_pic"]
        elif video.width % 2 or video.height % 2:  # o encoder só aceita tamanho par
            args += [f"-filter:v:{n}", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
    for n, audio in enumerate(media.of("audio")):
        if audio.codec not in _MP4_AUDIO:
            args += [f"-c:a:{n}", "aac", f"-b:a:{n}", "192k"]
    return args


def _why_bad(path: Path, media: Media | None) -> str:
    """Por que `path` não é um vídeo que dê para reencodar."""
    if path.stat().st_size == 0:
        return "empty"
    if media is None:
        return "not a video, or cut"
    return "has no video" + (" (audio only)" if media.of("audio") else "")


def _left_out(media: Media) -> str:
    """O que o arquivo tem e o MP4 não guarda: anexos (fontes) e faixas de dados."""
    attached = media.of("attachment")
    names = [s.filename for s in attached if s.filename]
    # Capítulos (bin_data) e código de tempo (tmcd) o ffmpeg recria ou não fazem falta.
    data = [s for s in media.of("data") if s.codec != "bin_data" and s.tag != "tmcd"]
    parts = []
    if attached:
        shown = f" ({', '.join(names)})" if names else ""
        parts.append(f"{len(attached)} attachment(s){shown}")
    if data:
        parts.append(f"{len(data)} data track(s)")
    return " and ".join(parts)


_SIGNAL_LINE = re.compile(r"received signal (\d+)")


class _Interrupted(Exception):  # noqa: N818 — é um estado, não um erro do arquivo
    """O ffmpeg parou por Ctrl+C (SIGINT) ou SIGTERM."""


class _BadVideo(Exception):  # noqa: N818 — é um estado do arquivo, não uma falha
    """O vídeo de origem está cortado."""


class _NotSmaller(Exception):  # noqa: N818 — é um estado, não um erro do arquivo
    """O vídeo novo não ficou menor: trocar perderia qualidade e espaço."""


def _interrupted(returncode: int, stderr: str) -> bool:
    """O ffmpeg saiu por Ctrl+C/SIGTERM? Morto pelo sinal (código negativo) ou saindo
    com 255 e "received signal 2" (ele trata o sinal e sai sozinho)."""
    if was_stopped(returncode):
        return True
    found = _SIGNAL_LINE.search(stderr)
    return returncode == 255 and found is not None and int(found.group(1)) in STOP_SIGNALS


_REASON_LINES = 2  # o ffmpeg termina com o motivo; a linha antes dá o contexto
_REASON_CHARS = 300


def _ffmpeg_reason(stderr: str) -> str:
    """As últimas linhas com texto do stderr do ffmpeg, inteiras e no máximo 300 caracteres
    (cortado no fim, com "…"); o andamento e a lista de faixas antes delas ficam de fora."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    text = " — ".join(lines[-_REASON_LINES:]) or "(no message)"
    if len(text) > _REASON_CHARS:
        text = text[: _REASON_CHARS - 1] + "…"
    return text
