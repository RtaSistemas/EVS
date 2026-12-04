"""
Verificação de conteúdo antes de descartar um original (EVS-WO-001, T3; decisão D2).

Cada função lê o arquivo de verdade e devolve `Verified` ou `Failed(motivo)`.
Tamanho ou código de saída 0 não bastam: um arquivo truncado passa nos dois.

| Formato        | Como                                                            |
|----------------|-----------------------------------------------------------------|
| PNG/JPEG/WebP  | Pillow `verify()` e depois `load()` (decodifica os pixels)      |
| Vídeo          | `ffprobe`: duração igual à da origem (± 1 s) e um stream de vídeo |
| CHD            | `chdman verify -i`                                              |
| RVZ            | `dolphin-tool verify -i`                                        |
| CSO/ZSO        | `basic`: cabeçalho CISO/ZISO; `full`: descomprime e compara SHA-256 |

Nunca levanta exceção: qualquer problema vira `Failed`.
"""

from __future__ import annotations

import hashlib
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from emupipeline.tools.locate import binary_or_name

TOOL_TIMEOUT_S = 3600
DURATION_TOLERANCE_S = 1.0


@dataclass(frozen=True)
class Verified:
    """O arquivo passou na verificação."""

    detail: str = ""

    def __bool__(self) -> bool:
        return True


@dataclass(frozen=True)
class Failed:
    """O arquivo não passou; `reason` explica por quê."""

    reason: str

    def __bool__(self) -> bool:
        return False


Result = Verified | Failed


def _run(cmd: list[str], timeout: float = TOOL_TIMEOUT_S) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603 — argumentos em lista, sem shell


def _tail(text: str, n: int = 200) -> str:
    return " ".join(text.split())[-n:]


# ---------------------------------------------------------------------------
# Imagens
# ---------------------------------------------------------------------------


PILLOW_MISSING = "Pillow não instalado (pip install emupipeline[images])"


def pillow_available() -> bool:
    """True se o Pillow pode ser importado (as imagens só são conferidas com ele)."""
    try:
        import PIL  # noqa: F401 — só testa se existe
    except ImportError:
        return False
    return True


def image(path: Path) -> Result:
    """Decodifica a imagem inteira (não basta o cabeçalho)."""
    try:
        from PIL import Image
    except ImportError:
        return Failed(PILLOW_MISSING)
    try:
        with Image.open(path) as img:
            img.verify()  # estrutura do arquivo
        with Image.open(path) as img:
            img.load()  # pixels: pega arquivo truncado
            size = img.size
    except Exception as exc:  # noqa: BLE001 — qualquer erro do Pillow = imagem inválida
        return Failed(f"imagem inválida: {type(exc).__name__}: {exc}")
    return Verified(f"{size[0]}x{size[1]}")


# ---------------------------------------------------------------------------
# Vídeo
# ---------------------------------------------------------------------------


def _duration(path: Path) -> float | None:
    r = _run(
        [
            binary_or_name("ffprobe"),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        timeout=120,
    )
    if r.returncode != 0:
        raise RuntimeError(_tail(r.stderr) or f"ffprobe saiu com {r.returncode}")
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None  # "N/A": o container não informa a duração


def _has_video_stream(path: Path) -> bool:
    r = _run(
        [
            binary_or_name("ffprobe"),
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        timeout=120,
    )
    return r.returncode == 0 and "video" in r.stdout


def video(path: Path, source: Path | None = None) -> Result:
    """Vídeo legível, com stream de vídeo e (se a origem tiver) a mesma duração."""
    try:
        if not _has_video_stream(path):
            return Failed("ffprobe não encontrou stream de vídeo")
        new = _duration(path)
        old = _duration(source) if source is not None else None
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return Failed(f"ffprobe falhou: {exc}")
    if old is None:
        return Verified("sem duração na origem; stream de vídeo presente")
    if new is None:
        return Failed("a saída não informa a duração")
    if abs(new - old) > DURATION_TOLERANCE_S:
        return Failed(f"duração {new:.1f} s; a origem tem {old:.1f} s")
    return Verified(f"duração {new:.1f} s")


# ---------------------------------------------------------------------------
# Imagens de disco
# ---------------------------------------------------------------------------


def _tool_verify(tool: str, path: Path) -> Result:
    try:
        r = _run([binary_or_name(tool), "verify", "-i", str(path)])
    except (OSError, subprocess.SubprocessError) as exc:
        return Failed(f"{tool} verify não rodou: {exc}")
    if r.returncode != 0:
        return Failed(f"{tool} verify: {_tail(r.stderr + r.stdout) or r.returncode}")
    return Verified(f"{tool} verify ok")


def chd(path: Path) -> Result:
    """`chdman verify -i` (confere os hashes gravados no próprio CHD)."""
    return _tool_verify("chdman", path)


def rvz(path: Path) -> Result:
    """`dolphin-tool verify -i`."""
    return _tool_verify("dolphin-tool", path)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def cso(path: Path, source: Path | None = None, *, level: str = "basic") -> Result:  # noqa: PLR0911 — função longa já existente; dividir pede testes por ramo (pendente)
    """
    CSO/ZSO. `basic`: cabeçalho e tamanho. `full`: descomprime para um arquivo
    temporário e compara o SHA-256 com a origem.
    """
    try:
        with path.open("rb") as fh:
            magic = fh.read(4)
        size = path.stat().st_size
    except OSError as exc:
        return Failed(f"não consegui ler: {exc}")
    if magic not in (b"CISO", b"ZISO"):
        return Failed(f"cabeçalho inválido: {magic!r}")
    if size <= 24:
        return Failed("arquivo sem dados")
    if level != "full":
        return Verified(f"cabeçalho {magic.decode()}")
    if source is None:
        return Failed("verificação completa precisa do arquivo de origem")
    with tempfile.TemporaryDirectory(prefix=".verify_", dir=path.parent) as tmp:
        raw = Path(tmp) / "raw.iso"
        try:
            r = _run([binary_or_name("maxcso"), "--decompress", str(path), "-o", str(raw)])
        except (OSError, subprocess.SubprocessError) as exc:
            return Failed(f"maxcso não rodou: {exc}")
        if r.returncode != 0 or not raw.exists():
            return Failed(f"maxcso --decompress: {_tail(r.stderr) or r.returncode}")
        if _sha256(raw) != _sha256(source):
            return Failed("conteúdo descomprimido diferente da origem")
    return Verified("descomprimido = origem (SHA-256)")


def disc_image(fmt: str, path: Path, source: Path | None = None, *, level: str = "basic") -> Result:
    """Despacha pelo formato de saída do step de compressão."""
    if fmt == "chd":
        return chd(path)
    if fmt == "rvz":
        return rvz(path)
    if fmt in ("cso", "zso"):
        return cso(path, source, level=level)
    return Failed(f"formato sem verificação: {fmt}")
