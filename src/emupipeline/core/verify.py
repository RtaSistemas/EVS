"""
Verificação de conteúdo antes de descartar um original (EVS-WO-001, T3; decisão D2).

Cada função lê o arquivo de verdade e devolve `Verified` ou `Failed(motivo)`.
Tamanho ou código de saída 0 não bastam: um arquivo truncado passa nos dois.

| Formato        | Como                                                            |
|----------------|-----------------------------------------------------------------|
| PNG/JPEG/WebP  | ImageMagick decodifica tudo, aviso = erro (`core.imaging`)       |
| Vídeo          | `ffprobe`: um stream de vídeo; quantos de vídeo/áudio/legenda e a duração (± 1 s) iguais aos da origem |
| CHD            | `chdman verify -i`                                              |
| RVZ            | `dolphin-tool verify -a sha1`: o mesmo disco que a origem        |
| CSO/ZSO        | `basic`: cabeçalho CISO/ZISO; `full`: descomprime e compara SHA-256 |

Nunca levanta exceção: qualquer problema vira `Failed`.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from emupipeline.core import limits
from emupipeline.core.exec import run as run_program
from emupipeline.core.hashing import file_digest, file_sha256
from emupipeline.tools.locate import binary_or_name

DURATION_TOLERANCE_S = 1.0


@dataclass(frozen=True)
class Verified:
    """O arquivo passou na verificação."""

    detail: str = ""

    def __str__(self) -> str:
        return self.detail  # vai nas mensagens para o usuário

    def __bool__(self) -> bool:
        return True


@dataclass(frozen=True)
class Failed:
    """O arquivo não passou; `reason` explica por quê."""

    reason: str

    def __str__(self) -> str:
        return self.reason  # vai nas mensagens para o usuário

    def __bool__(self) -> bool:
        return False


Result = Verified | Failed


def _run(cmd: list[str], timeout: float | None) -> subprocess.CompletedProcess[str]:
    return run_program(cmd, timeout=timeout)


def _tail(text: str, n: int = 200) -> str:
    return " ".join(text.split())[-n:]


# ---------------------------------------------------------------------------
# Imagens
# ---------------------------------------------------------------------------


def image(path: Path) -> Result:
    """Decodifica a imagem inteira pelo ImageMagick (core.imaging.decode_check)."""
    from emupipeline.core.imaging import decode_check

    return decode_check(path)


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
        raise RuntimeError(_tail(r.stderr) or f"ffprobe stopped with {r.returncode}")
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None  # "N/A": o container não informa a duração


# Tipos de stream que a saída tem de manter, um a um (anexo e dados não entram: o MP4
# não os guarda e o step optimize_videos nem os mapeia).
STREAM_TYPES = ("video", "audio", "subtitle")


def _stream_counts(path: Path) -> dict[str, int]:
    """Quantos streams de cada tipo de STREAM_TYPES o arquivo tem."""
    r = _run(
        [
            binary_or_name("ffprobe"),
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        timeout=120,
    )
    if r.returncode != 0:
        raise RuntimeError(_tail(r.stderr) or f"ffprobe stopped with {r.returncode}")
    types = r.stdout.split()
    return {kind: types.count(kind) for kind in STREAM_TYPES}


def _stream_mismatch(path: Path, source: Path | None) -> str | None:
    """Motivo para reprovar pelos streams (sem vídeo; contagem diferente da origem)."""
    streams = _stream_counts(path)
    if not streams["video"]:
        return "ffprobe did not find a video stream"
    if source is not None:
        expected = _stream_counts(source)
        for kind in STREAM_TYPES:
            if streams[kind] != expected[kind]:
                return f"{streams[kind]} {kind} stream(s); the source has {expected[kind]}"
    return None


def video(path: Path, source: Path | None = None) -> Result:
    """
    Vídeo legível, com stream de vídeo; com a origem: os mesmos números de streams de
    vídeo, áudio e legenda (uma faixa de áudio ou legenda perdida reprova) e a mesma
    duração.
    """
    try:
        mismatch = _stream_mismatch(path, source)
        if mismatch is not None:
            return Failed(mismatch)
        new = _duration(path)
        old = _duration(source) if source is not None else None
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return Failed(f"ffprobe failed: {exc}")
    if old is None:
        return Verified("no duration in the source; there is a video stream")
    if new is None:
        return Failed("the output does not give its duration")
    if abs(new - old) > DURATION_TOLERANCE_S:
        return Failed(f"duration {new:.1f} s; the source has {old:.1f} s")
    return Verified(f"duration {new:.1f} s")


# ---------------------------------------------------------------------------
# Imagens de disco
# ---------------------------------------------------------------------------


def _limit() -> int:
    """compress.timeout_min da execução em andamento (minutos; 0 = sem limite)."""
    from emupipeline.core.run_context import run_config

    return run_config().schema.compress.timeout_min


def _too_long() -> str:
    return limits.exceeded(_limit(), "compress.timeout_min")


def _tool_verify(tool: str, path: Path) -> Result:
    try:
        r = _run([binary_or_name(tool), "verify", "-i", str(path)], limits.seconds(_limit()))
    except subprocess.TimeoutExpired:
        return Failed(f"{tool} verify: {_too_long()}")
    except (OSError, subprocess.SubprocessError) as exc:
        return Failed(f"{tool} verify did not run: {exc}")
    if r.returncode != 0:
        output = f"{r.stderr}\n{r.stdout}"  # separados: sem colar a última e a primeira palavra
        return Failed(f"{tool} verify: {_tail(output) or r.returncode}")
    return Verified(f"{tool} verify ok")


def chd(path: Path, source: Path | None = None) -> Result:
    """
    `chdman verify` (confere os hashes gravados no próprio CHD).

    Com a ISO de origem e um CHD de DVD, também prova que é o mesmo disco: o SHA-1 dos
    dados é o da ISO. No CHD de CD não há o que comparar (o setor é guardado noutro formato).
    """
    checked = _tool_verify("chdman", path)
    if not checked or source is None or source.suffix.lower() != ".iso":
        return checked
    return _same_dvd(path, source, checked)


def _same_dvd(path: Path, source: Path, checked: Result) -> Result:
    """O SHA-1 dos dados de um CHD de DVD é o da ISO? `checked` se o CHD é de CD."""
    try:
        r = _run([binary_or_name("chdman"), "info", "-i", str(path)], limits.seconds(_limit()))
        digest = re.search(r"^Data SHA1:\s+([0-9a-f]{40})", r.stdout, re.MULTILINE)
        if r.returncode != 0 or digest is None:
            return Failed("chdman info did not give the SHA-1 of the disc")
        if "Tag='DVD" not in r.stdout:
            return checked
        ours = file_digest(source, "sha1")  # pragma: no mutate — "SHA1" é o mesmo
        if ours != digest[1]:
            return Failed("the disc in the CHD is different from the source")
    except subprocess.TimeoutExpired:
        return Failed(f"chdman info: {_too_long()}")
    except (OSError, subprocess.SubprocessError) as exc:
        return Failed(f"cannot compare with the source: {exc}")
    return Verified("same disc as the source (SHA-1)")


def dolphin_user_dir() -> tempfile.TemporaryDirectory[str]:
    """
    Pasta de uso do dolphin-tool (`-u`), só para uma chamada.

    Sem ela, ele cria arquivos na pasta do emulador Dolphin do usuário.
    """
    return tempfile.TemporaryDirectory(prefix="emupipeline-dolphin-")


def _disc_sha1(path: Path) -> str:
    """
    SHA-1 do disco inteiro dentro de `path` (ISO, GCZ, WBFS, RVZ), pelo dolphin-tool.

    Raises:
        RuntimeError: ele não leu o arquivo.
    """
    with dolphin_user_dir() as user:
        r = _run(
            [binary_or_name("dolphin-tool"), "verify", "-i", str(path), "-a", "sha1", "-u", user],
            limits.seconds(_limit()),
        )
    digest = r.stdout.strip()
    if re.fullmatch("[0-9a-f]{40}", digest):
        return digest  # mesmo que ele caia ao encerrar: a comparação decide
    if r.returncode != 0:
        raise RuntimeError(_tail(f"{r.stderr}\n{r.stdout}") or str(r.returncode))
    raise RuntimeError("did not give the SHA-1")


def rvz(path: Path, source: Path | None = None) -> Result:
    """
    O disco no RVZ é o mesmo da origem (SHA-1 do conteúdo, calculado pelo dolphin-tool).

    O código de saída não serve: o `dolphin-tool verify` sai com 0 até para um RVZ
    corrompido no meio.
    """
    if source is None:
        return Failed("the check of an RVZ needs the source file")
    digests = []
    for file in (path, source):
        try:
            digests.append(_disc_sha1(file))
        except subprocess.TimeoutExpired:
            return Failed(f"dolphin-tool verify: {_too_long()}")
        except RuntimeError as exc:
            return Failed(f"dolphin-tool verify of {file.name}: {exc}")
        except (OSError, subprocess.SubprocessError) as exc:
            return Failed(f"dolphin-tool verify did not run: {exc}")
    if digests[0] != digests[1]:
        return Failed("the disc in the RVZ is different from the source")
    return Verified("same disc as the source (SHA-1)")


def _same_when_decompressed(path: Path, source: Path) -> Result:
    """Descomprime o CSO/ZSO num temporário ao lado e compara o SHA-256 com o da origem."""
    with tempfile.TemporaryDirectory(prefix=".verify_", dir=path.parent) as tmp:
        raw = Path(tmp) / "raw.iso"
        try:
            r = _run(
                [binary_or_name("maxcso"), "--decompress", str(path), "-o", str(raw)],
                limits.seconds(_limit()),
            )
        except subprocess.TimeoutExpired:
            return Failed(f"maxcso: {_too_long()}")
        except (OSError, subprocess.SubprocessError) as exc:
            return Failed(f"maxcso did not run: {exc}")
        if r.returncode != 0 or not raw.exists():
            return Failed(f"maxcso --decompress: {_tail(r.stderr) or r.returncode}")
        if file_sha256(raw) != file_sha256(source):
            return Failed("the decompressed contents are different from the source")
    return Verified("decompressed = source (SHA-256)")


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
        return Failed(f"cannot read it: {exc}")
    if magic not in (b"CISO", b"ZISO"):
        return Failed(f"the header is not valid: {magic!r}")
    if size <= 24:
        return Failed("file with no data")
    if level == "basic":
        return Verified(f"header {magic.decode()}")
    if level != "full":
        return Failed(f"unknown check level: {level!r} (use basic or full)")
    if source is None:
        return Failed("the full check needs the source file")
    return _same_when_decompressed(path, source)


def disc_image(fmt: str, path: Path, source: Path | None = None, *, level: str = "basic") -> Result:
    """Despacha pelo formato de saída do step de compressão."""
    if fmt == "chd":
        return chd(path, source)
    if fmt == "rvz":
        return rvz(path, source)
    if fmt in ("cso", "zso"):
        return cso(path, source, level=level)
    return Failed(f"there is no check for this format: {fmt}")


_TAIL = 64 * 1024  # onde procurar o fim da imagem (alguns programas gravam algo depois dele)


def quick_problem(path: Path) -> str | None:
    """
    Por que o arquivo não pode ser uma imagem inteira (None: parece uma).

    Só lê o começo e o fim: acha o vazio, a página da internet salva como .png e o
    download cortado. Um estrago no meio só a leitura inteira acha (`imaging.decode_check`).
    """
    try:
        with path.open("rb") as fh:
            head = fh.read(12)
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - _TAIL))  # pragma: no mutate — 1: o começo já está em head
            tail = fh.read()
    except OSError as exc:
        return f"cannot read it: {exc}"
    if not head:
        return "empty"
    if head.startswith(b"\x89PNG"):
        whole = b"IEND" in tail
    elif head.startswith(b"\xff\xd8\xff"):
        whole = b"\xff\xd9" in tail
    elif head.startswith(b"RIFF") and head.endswith(b"WEBP"):
        whole = size >= int.from_bytes(head[4:8], "little") + 8
    else:
        whole = True
        if not head.startswith((b"GIF8", b"BM")) and head[4:8] != b"ftyp":
            return "not a picture"
    return None if whole else "cut"
