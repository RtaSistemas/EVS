"""
ImageMagick: o único motor de imagem do projeto (EVS-WO-003, D13/D14).

Todo `magick` passa por `run_magick`, que:
- acha o programa por `tools.locate` (sem ele: erro com a instrução de
  instalação; não existe caminho alternativo);
- aplica a política do projeto (core/magick/policy.xml: só os formatos usados,
  nada de URL, script ou vetor) e os limites de `imaging.limits`;
- com `parallel=True`, limita o ImageMagick a uma thread (o step já usa todos
  os núcleos com vários arquivos ao mesmo tempo).

Arquivos vão sempre como caminho absoluto (`file_arg`): um nome como
`msl:x` ou `-write` nunca vira opção ou formato.
"""

from __future__ import annotations

import functools
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.exec import run as run_program
from emupipeline.core.verify import Failed, Result, Verified

if TYPE_CHECKING:
    from collections.abc import Sequence

    from emupipeline.core.presets import Chain

POLICY_DIR = Path(__file__).with_name("magick")
INSTALL_HINT = "Instale com: emupipeline tools install imagemagick"
TIMEOUT_S = 300

# "0x1.0+1.0+0.02": raio x sigma [+ quantidade [+ limiar]] (sintaxe do -unsharp).
_UNSHARP = re.compile(r"^\d+(\.\d+)?x\d+(\.\d+)?(\+\d+(\.\d+)?){0,2}$")


class ImagingError(RuntimeError):
    """O ImageMagick não está disponível ou não conseguiu processar a imagem."""


@dataclass(frozen=True)
class ImageStats:
    """Medidas da triagem (core/triage.py)."""

    format: str
    width: int
    height: int
    colors: int  # cores diferentes
    mean: float  # brilho médio, 0–1
    stddev: float  # desvio do brilho, 0–1 (≈ 0: imagem vazia)
    sharpness: float  # quanto a imagem muda ao ser borrada (≈ 0: sem detalhe)


@dataclass(frozen=True)
class ImageInfo:
    """Formato e tamanho de uma imagem."""

    format: str
    width: int
    height: int


def _binary() -> str:
    from emupipeline.tools.locate import binary_path, tool_status

    path = binary_path("magick")
    if path is None:
        status = tool_status("imagemagick", with_version=False)
        note = status.binaries["magick"].note if "magick" in status.binaries else ""
        raise ImagingError(f"ImageMagick (magick) não encontrado. {note} {INSTALL_HINT}".strip())
    return path


def _limits_env(parallel: bool) -> dict[str, str]:
    from emupipeline.core.config import get_config

    limits = get_config().schema.imaging.limits
    env = {
        "MAGICK_CONFIGURE_PATH": str(POLICY_DIR),
        "MAGICK_MEMORY_LIMIT": limits.memory,
        "MAGICK_MAP_LIMIT": limits.map,
        "MAGICK_DISK_LIMIT": limits.disk,
        "MAGICK_TIME_LIMIT": str(limits.time),
        "MAGICK_WIDTH_LIMIT": str(limits.width),
        "MAGICK_HEIGHT_LIMIT": str(limits.height),
        "MAGICK_AREA_LIMIT": limits.area,
    }
    if parallel:
        env["MAGICK_THREAD_LIMIT"] = "1"
    return env


def run_magick(
    args: Sequence[str], *, parallel: bool = False, timeout: float = TIMEOUT_S, text: bool = True
) -> subprocess.CompletedProcess[Any]:
    """Roda `magick <args>` com a política e os limites do projeto."""
    return run_program([_binary(), *args], timeout=timeout, env=_limits_env(parallel), text=text)


def file_arg(path: Path, *, fmt: str | None = None) -> str:
    """Caminho absoluto para o `magick`; com `fmt`, o formato vai explícito (webp:/x)."""
    if not path.is_absolute():
        raise ValueError(f"caminho de imagem precisa ser absoluto: {path}")
    return f"{fmt}:{path}" if fmt else str(path)


def _error(result: subprocess.CompletedProcess[str]) -> str:
    text = " ".join((result.stderr or "").split()) or " ".join((result.stdout or "").split())
    return text[-300:] or f"magick saiu com código {result.returncode}"


def identify(path: Path, *, parallel: bool = False) -> ImageInfo:
    """Formato, largura e altura (primeiro quadro)."""
    result = run_magick(
        ["identify", "-format", "%m %w %h\n", file_arg(path) + "[0]"], parallel=parallel
    )
    if result.returncode != 0:
        raise ImagingError(_error(result))
    fmt, width, height = result.stdout.split()[:3]
    return ImageInfo(fmt, int(width), int(height))


def decode_check(path: Path, *, parallel: bool = False) -> Result:
    """
    Decodifica a imagem inteira; qualquer aviso também reprova.

    Pega arquivo truncado ou corrompido, que o cabeçalho sozinho não mostra.
    Sem ImageMagick, o resultado é Failed (nunca "aprovado sem conferir").
    """
    try:
        result = run_magick(
            [
                "-regard-warnings",
                file_arg(path),
                "-format",
                "%m %w %h\n",
                "-write",
                "info:-",
                "null:",
            ],
            parallel=parallel,
        )
    except ImagingError as exc:
        return Failed(str(exc))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Failed(f"magick não rodou: {exc}")
    # Aviso também reprova: um JPEG truncado só gera aviso e sai com 0, mesmo
    # com -regard-warnings (ImageMagick 7.1.2).
    if result.returncode != 0 or (result.stderr or "").strip():
        return Failed(f"imagem inválida: {_error(result)}")
    fmt, width, height = (result.stdout.split() + ["?", "?", "?"])[:3]
    return Verified(f"{fmt} {width}x{height}")


def to_webp(src: Path, dest: Path, *, quality: int, parallel: bool = False) -> None:
    """
    Converte `src` para WebP em `dest` (formato explícito, qualquer extensão).

    Transparência é achatada sobre branco, como o conversor sempre fez.
    """
    result = run_magick(
        [
            file_arg(src) + "[0]",
            "-background",
            "white",
            "-alpha",
            "remove",
            "-alpha",
            "off",
            "-quality",
            str(int(quality)),
            "-define",
            "webp:method=4",
            file_arg(dest, fmt="webp"),
        ],
        parallel=parallel,
    )
    if result.returncode != 0:
        raise ImagingError(_error(result))


def unsharp(src: Path, dest: Path, spec: str, *, parallel: bool = False) -> None:
    """Grava em `dest` a imagem `src` com `-unsharp <spec>` (mesmo formato de `src`)."""
    if not _UNSHARP.match(spec):
        raise ValueError(f"unsharp inválido: {spec!r} (formato: RxSIGMA[+QUANT[+LIMIAR]])")
    fmt = src.suffix.lstrip(".").lower() or "png"
    result = run_magick(
        [file_arg(src), "-unsharp", spec, file_arg(dest, fmt=fmt)], parallel=parallel
    )
    if result.returncode != 0:
        raise ImagingError(_error(result))


def rmse(a: Path, b: Path) -> float:
    """
    Erro quadrático médio normalizado (0 = iguais, 1 = opostas) entre duas imagens.

    O `magick compare` sai com 1 quando as imagens diferem; só 2 é erro.
    """
    result = run_magick(["compare", "-metric", "RMSE", file_arg(a), file_arg(b), "null:"])
    match = re.search(r"\(([0-9.eE+-]+)\)", result.stderr or "")
    if result.returncode > 1 or match is None:
        raise ImagingError(_error(result))
    return float(match.group(1))


def measure(path: Path, *, parallel: bool = False) -> ImageStats:
    """
    Medidas para a triagem, em duas chamadas.

    Nitidez = RMSE entre a imagem (em cinza, até 512 px) e ela mesma borrada
    (0x2): imagem nítida muda muito, imagem já borrada quase nada.
    """
    first = file_arg(path) + "[0]"
    r = run_magick(
        ["identify", "-format", "%m %w %h %k %[fx:mean] %[fx:standard_deviation]\n", first],
        parallel=parallel,
    )
    if r.returncode != 0:
        raise ImagingError(_error(r))
    fmt, w, h, k, mean, sd = r.stdout.split()[:6]
    blur = run_magick(
        [
            first,
            "-resize",
            "512x512>",
            "-colorspace",
            "gray",
            "(",
            "+clone",
            "-blur",
            "0x2",
            ")",
            "-metric",
            "RMSE",
            "-compare",
            "-format",
            "%[distortion]",
            "info:",
        ],
        parallel=parallel,
    )
    if blur.returncode != 0:
        raise ImagingError(_error(blur))
    return ImageStats(fmt, int(w), int(h), int(k), float(mean), float(sd), float(blur.stdout))


def dhash(path: Path, *, parallel: bool = False) -> int:
    """
    Hash perceptual de 64 bits (dHash): cinza 9x8, cada bit diz se um pixel é
    mais claro que o vizinho da direita. Imagens parecidas têm hashes próximos.
    """
    r = run_magick(
        [file_arg(path) + "[0]", "-colorspace", "gray", "-resize", "9x8!", "-depth", "8", "gray:-"],
        parallel=parallel,
        text=False,
    )
    px = bytes(r.stdout or b"")
    if r.returncode != 0 or len(px) != 72:
        raise ImagingError(f"dHash: {bytes(r.stderr or b'').decode(errors='replace')[-200:]}")
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


@functools.lru_cache(maxsize=1)
def version() -> str:
    """Versão do ImageMagick (chave do cache da triagem)."""
    r = run_magick(["-version"])
    match = re.search(r"ImageMagick (\S+)", r.stdout or "")
    return match.group(1) if match else "desconhecida"


def apply(src: Path, dest: Path, chain: Chain, *, fmt: str, parallel: bool = False) -> None:
    """Grava em `dest` (formato `fmt`) a imagem `src` com as operações do preset validado."""
    result = run_magick(
        [file_arg(src) + "[0]", *chain.args(), file_arg(dest, fmt=fmt)], parallel=parallel
    )
    if result.returncode != 0:
        raise ImagingError(_error(result))
