"""O que há num arquivo de vídeo, pelo `ffprobe`: as faixas e a duração (só leitura)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from emupipeline.core.exec import run as run_program
from emupipeline.tools.locate import binary_or_name

if TYPE_CHECKING:
    from pathlib import Path

_TIMEOUT_S = 120


@dataclass(frozen=True)
class Stream:
    """Uma faixa do arquivo."""

    kind: str  # video, audio, subtitle, attachment, data
    codec: str
    tag: str = ""
    width: int = 0
    height: int = 0
    is_cover: bool = False  # capa embutida: uma imagem, não um vídeo
    filename: str = ""  # nome de um anexo (fonte de legenda)


@dataclass(frozen=True)
class Media:
    """As faixas, na ordem do arquivo, e a duração que o cabeçalho diz."""

    streams: tuple[Stream, ...]
    duration: float | None = None

    def of(self, kind: str) -> list[Stream]:
        """As faixas de um tipo, na ordem do arquivo."""
        return [s for s in self.streams if s.kind == kind]

    @property
    def video(self) -> Stream | None:
        """A primeira faixa de vídeo que não é a capa."""
        return next((s for s in self.of("video") if not s.is_cover), None)


def probe(path: Path) -> Media | None:
    """
    Lê o cabeçalho de `path`. None: o ffprobe não reconhece o arquivo (não é mídia, ou
    está cortado antes do índice).

    Raises:
        OSError, subprocess.SubprocessError: o ffprobe não rodou (o arquivo pode ser bom).
    """
    result = run_program(
        [
            binary_or_name("ffprobe"), "-v", "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,codec_tag_string,width,height"
            ":stream_disposition=attached_pic:stream_tags=filename",
            "-of", "json", str(path),
        ],
        timeout=_TIMEOUT_S,
    )  # fmt: skip
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return None
    streams = tuple(_stream(s) for s in data.get("streams", []))
    return Media(streams, _number(data.get("format", {}).get("duration")))


def _stream(raw: dict[str, Any]) -> Stream:
    return Stream(
        kind=raw.get("codec_type", ""),
        codec=raw.get("codec_name", ""),
        tag=raw.get("codec_tag_string", ""),
        width=int(raw.get("width", 0)),
        height=int(raw.get("height", 0)),
        is_cover=raw.get("disposition", {}).get("attached_pic") == 1,
        filename=raw.get("tags", {}).get("filename", ""),
    )


def last_frame(path: Path) -> float | None:
    """O instante (s) do último quadro que o arquivo tem de fato. Lê o arquivo inteiro."""
    result = run_program(
        [
            binary_or_name("ffprobe"), "-v", "error", "-select_streams", "v:0",
            "-show_entries", "packet=pts_time", "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        timeout=_TIMEOUT_S,
    )  # fmt: skip
    times = [t for line in result.stdout.split() if (t := _number(line)) is not None]
    return max(times, default=None)


def _number(text: object) -> float | None:
    """Um número do ffprobe; "N/A" e vazio são None."""
    try:
        return float(str(text))
    except ValueError:
        return None
