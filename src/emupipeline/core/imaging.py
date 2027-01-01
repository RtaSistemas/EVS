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
`msl:x` ou `-write` nunca vira opção ou formato. Nome com `%` nunca chega ao
magick (ele troca `%d`/`%o`/`%x` pelo número da cena: `50%d off.png` vira
`500 off.png`): `_SafeNames` dá a ele um nome sem `%` numa pasta temporária.
"""

from __future__ import annotations

import functools
import itertools
import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.exec import run as run_program
from emupipeline.core.verify import Failed, Result, Verified

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import TracebackType

    from emupipeline.core.config_schema import ImagingLimits
    from emupipeline.core.presets import Chain

POLICY_DIR = Path(__file__).with_name("magick")
INSTALL_HINT = "Install it with: emupipeline tools install imagemagick"
GRACE_S = 30  # além de imaging.limits.time: o magick para sozinho antes


class ImagingError(RuntimeError):
    """O ImageMagick não está disponível ou não conseguiu processar a imagem."""


class NothingLeftError(ImagingError):
    """O preset apagaria a imagem inteira: não é defeito, a imagem fica como estava."""


@dataclass(frozen=True)
class ImageStats:
    """Medidas da triagem (core/triage.py)."""

    format: str
    width: int
    height: int
    colors: int  # cores diferentes
    stddev: float  # desvio do brilho, 0–1 (≈ 0: imagem vazia)
    contrast: float  # do ponto mais escuro ao mais claro, 0–1
    sharpness: (
        float  # detalhe fino ÷ detalhe médio (nítida: acima de 0,55; borrada: abaixo de 0,45)
    )
    hard_edges: bool  # as cores mudam de uma vez, sem meio-tom (pixel art)
    look: bytes  # a imagem em 16x16 (os R, os G e os B), para achar as parecidas


@dataclass(frozen=True)
class ImageInfo:
    """Formato e tamanho de uma imagem."""

    format: str
    width: int
    height: int


def _binary() -> str:
    from emupipeline.tools.locate import binary_path, missing_tool

    path = binary_path("magick")
    if path is None:
        # A mesma mensagem do step que confere no início (D13): motivo e instalação.
        raise ImagingError(str(missing_tool("imagemagick")))
    return path


def _limits() -> ImagingLimits:
    """Os limites da execução em andamento (um salvar no meio não muda o que ela usa)."""
    from emupipeline.core.run_context import run_config

    return run_config().schema.imaging.limits


def _limits_env(parallel: bool) -> dict[str, str]:
    limits = _limits()
    env = {
        "MAGICK_CONFIGURE_PATH": str(POLICY_DIR),
        "MAGICK_MEMORY_LIMIT": limits.memory,
        "MAGICK_MAP_LIMIT": limits.map,
        "MAGICK_DISK_LIMIT": limits.disk,
        "MAGICK_TIME_LIMIT": str(limits.time),  # 0 = sem limite ("unlimited" aborta na hora)
        "MAGICK_WIDTH_LIMIT": str(limits.width),
        "MAGICK_HEIGHT_LIMIT": str(limits.height),
        "MAGICK_AREA_LIMIT": limits.area,
    }
    if parallel:
        env["MAGICK_THREAD_LIMIT"] = "1"
    return env


def run_magick(
    args: Sequence[str], *, parallel: bool = False, text: bool = True
) -> subprocess.CompletedProcess[Any]:
    """Roda `magick <args>` com a política e os limites do projeto."""
    limit = _limits().time
    return run_program(
        [_binary(), *args],
        timeout=limit + GRACE_S if limit else None,
        env=_limits_env(parallel),
        text=text,
    )


def file_arg(path: Path, *, fmt: str | None = None) -> str:
    """
    Caminho absoluto para o `magick`; com `fmt`, o formato vai explícito (webp:/x).

    Recusa `%` no caminho: o magick o expandiria (use `_SafeNames`).
    """
    if not path.is_absolute():
        raise ValueError(f"a picture path must be absolute: {path}")
    if "%" in str(path):
        raise ValueError(f"a path with % cannot go to magick: {path}")
    return f"{fmt}:{path}" if fmt else str(path)


class _SafeNames:
    """
    Nomes sem `%` para o magick (ele expande `%d`, `%o`, `%x` nos nomes).

    `src(p)`: um link físico de `p` (cópia, se o link não é possível) numa pasta
    temporária própria. `dest(p)`: um nome na mesma pasta; ao sair sem erro, o
    arquivo gravado vai para `p`. Caminho sem `%` passa como está. A pasta
    temporária some ao sair, com ou sem erro.
    """

    def __init__(self) -> None:
        self._tmp: tempfile.TemporaryDirectory[str] | None = None
        self._outputs: list[tuple[Path, Path]] = []
        self._count = 0

    def __enter__(self) -> _SafeNames:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if exc_type is None:
                for staged, final in self._outputs:
                    try:
                        shutil.move(staged, final)
                    except OSError as err:
                        raise ImagingError(f"cannot write {final}: {err}") from None
        finally:
            if self._tmp is not None:
                self._tmp.cleanup()

    def _private(self, path: Path) -> Path:
        """Um nome novo, sem `%`, na pasta temporária (criada na primeira vez)."""
        if self._tmp is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="emupipeline-magick-")
        if "%" in self._tmp.name:
            raise ImagingError(
                f"the temporary folder {self._tmp.name} has a %: magick does not read names "
                f"with % ({path.name}); select a different folder in TMPDIR"
            )
        self._count += 1
        return Path(self._tmp.name) / f"{self._count}{path.suffix.replace('%', '')}"

    def src(self, path: Path) -> Path:
        """Caminho que o magick pode ler com o conteúdo de `path`."""
        if "%" not in str(path):
            return path
        safe = self._private(path)
        try:
            # os.link não segue link simbólico no Linux: um link relativo (o step organize_images
            # cria assim) ficaria quebrado, ou apontando para outro arquivo, aqui.
            os.link(path.resolve(), safe)
        except OSError:
            try:
                shutil.copyfile(path, safe)
            except OSError as err:
                raise ImagingError(
                    "magick does not read a name with %, and it was not possible to link or "
                    f"copy {path}: {err}"
                ) from None
        return safe

    def dest(self, path: Path) -> Path:
        """Caminho onde o magick grava; vai para `path` ao sair sem erro."""
        if "%" not in str(path):
            return path
        safe = self._private(path)
        self._outputs.append((safe, path))
        return safe


def _error(result: subprocess.CompletedProcess[str]) -> str:
    text = " ".join((result.stderr or "").split()) or " ".join((result.stdout or "").split())
    return text[-300:] or f"magick stopped with code {result.returncode}"


# same_picture: diferença aceita (0 a 1) = esta parte da variação da original, com um piso.
_SAME_SHARE = 0.6
_SAME_FLOOR = 0.05

_SAMPLE_SIDE = 512  # as medidas da triagem são feitas neste tamanho (pixels de lado)
_FEW_COLORS = 4096  # até aqui, olha os contornos (limite de pixel_art_max_colors)


def identify(path: Path, *, parallel: bool = False) -> ImageInfo:
    """Formato, largura e altura (primeiro quadro), só pelo cabeçalho do arquivo."""
    with _SafeNames() as names:
        return _identify(file_arg(names.src(path)), parallel=parallel)


def _identify(arg: str, *, parallel: bool) -> ImageInfo:
    """`identify` com o arquivo já como argumento do magick."""
    result = run_magick(
        ["identify", "-ping", "-format", "%m %w %h\n", f"{arg}[0]"], parallel=parallel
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
        with _SafeNames() as names:
            result = run_magick(
                [
                    "-regard-warnings",
                    file_arg(names.src(path)),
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
        return Failed(f"magick did not run: {exc}")
    # Aviso também reprova: um JPEG truncado só gera aviso e sai com 0, mesmo
    # com -regard-warnings (ImageMagick 7.1.2).
    if result.returncode != 0 or (result.stderr or "").strip():
        return Failed(f"the picture is not valid: {_error(result)}")
    fmt, width, height = (result.stdout.split() + ["?", "?", "?"])[:3]
    return Verified(f"{fmt} {width}x{height}")


def is_animated(path: Path) -> bool:
    """
    A imagem tem mais de um quadro (GIF, WebP animado, APNG)?

    Pelo conteúdo, não pela extensão. Os steps gravam uma imagem só: uma animação viraria
    o primeiro quadro, e por isso eles a deixam como está.
    """
    with path.open("rb") as fh:
        head = fh.read(65536)  # pragma: no mutate — só o começo interessa; 1 byte a mais é igual
    if head.startswith(b"\x89PNG"):  # APNG: o acTL vem antes dos dados; o magick não o lê
        return b"acTL" in head.partition(b"IDAT")[0]
    if head[:4] == b"RIFF" and head[8:16] == b"WEBPVP8X":
        return bool(head[20] & 0x02)
    if not head.startswith(b"GIF8"):
        return False
    with _SafeNames() as names:
        args = ["identify", "-ping", "-format", "%n\n", file_arg(names.src(path))]
        result = _checked(args, parallel=True)
    return int(result.stdout.split()[0]) > 1


def _source(names: _SafeNames, path: Path, *, parallel: bool) -> list[str]:
    """
    A imagem como ela é vista: girada conforme a marca de rotação (EXIF) e em sRGB.

    Quem lê a saída (ES-DE, upscayl-bin) ignora a marca, e o `-strip` a apagava: a foto
    ficava deitada. CMYK (JPEG de gráfica) sai sem o perfil dele, que não vale em RGB.
    """
    first = file_arg(names.src(path)) + "[0]"
    args = [first, "-auto-orient"]
    if _is_jpeg(path):  # dos formatos lidos, só o JPEG guarda CMYK
        ask = ["identify", "-ping", "-format", "%[colorspace]\n", first]
        if "CMYK" in _checked(ask, parallel=parallel).stdout:
            args += ["+profile", "icc", "-colorspace", "sRGB"]
    return args


def _is_jpeg(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(2) == b"\xff\xd8"
    except OSError:
        return False  # o magick diz o que houve com o arquivo


def same_picture(src: Path, out: Path, *, scale: int | None, parallel: bool = True) -> Result:
    """
    `out` é a imagem `src` ampliada `scale` vezes? Compara o tamanho e o desenho.
    Com `scale` None, só o desenho (o tamanho pode ser qualquer um).

    Uma GPU com defeito (ou sem memória) grava uma imagem preta ou com lixo, que decodifica
    sem erro. As duas são reduzidas ao mesmo tamanho: o erro entre elas tem de ser bem
    menor que a variação da original (uma saída de uma cor só erra pelo menos isso).
    """
    if scale is not None:
        before, after = identify(src, parallel=parallel), identify(out, parallel=parallel)
        want = (before.width * scale, before.height * scale)
        if (after.width, after.height) != want:
            return Failed(
                f"the result is {after.width}x{after.height}; the correct size is "
                f"{want[0]}x{want[1]}"
            )
    view = ["-background", "#808080", "-alpha", "remove", "-alpha", "off"]
    view += ["-colorspace", "sRGB", "-resize", "128x128!"]
    with _SafeNames() as names:
        a, b = file_arg(names.src(src)) + "[0]", file_arg(names.src(out)) + "[0]"
        spread = _checked(
            [a, *view, "-format", "%[fx:standard_deviation]", "info:"], parallel=parallel
        )
        diff = _checked(
            ["(", a, *view, ")", "(", b, *view, ")", "-metric", "RMSE", "-compare",
             "-format", "%[distortion]", "info:"], parallel=parallel,
        )  # fmt: skip
    error, limit = float(diff.stdout), max(_SAME_FLOOR, _SAME_SHARE * float(spread.stdout))
    if error > limit:
        return Failed(
            f"the output does not look like the same picture (difference {error:.2f}; the "
            f"limit is {limit:.2f})"
        )
    return Verified(f"same picture (difference {error:.3f})")


def _checked(args: Sequence[str], *, parallel: bool) -> subprocess.CompletedProcess[str]:
    """Roda o magick; qualquer falha (código, tempo, programa) vira ImagingError."""
    try:
        result = run_magick(args, parallel=parallel)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ImagingError(f"magick did not run: {exc}") from None
    if result.returncode != 0:
        raise ImagingError(_error(result))
    return result


WEBP_MAX_SIDE = 16383  # o formato não guarda mais que isso


def max_side(fmt: str) -> int:
    """O maior lado, em pixels, que uma imagem gravada em `fmt` pode ter."""
    limits = _limits()
    most = min(limits.width, limits.height)
    return min(most, WEBP_MAX_SIDE) if fmt == "webp" else most


# Cor com contorno nítido (letra vermelha em fundo escuro), por ~2% a mais de espaço.
_SHARP = ("-define", "webp:use-sharp-yuv=true")
_TRY_LOSSLESS = 0.35  # WebP maior que esta parte do original: a arte é de cor chapada


def to_webp(src: Path, dest: Path, *, quality: int, parallel: bool = False) -> None:
    """
    Converte `src` para WebP em `dest` (formato explícito, qualquer extensão).

    A transparência é mantida (o WebP guarda canal alfa): um logo continua sem fundo.
    Arte de cor chapada fica sem perda quando isso dá o arquivo menor.
    """
    with _SafeNames() as names:
        source = _source(names, src, parallel=parallel)
        _checked(
            [
                *source,
                "-quality",
                str(int(quality)),
                *_SHARP,
                "-define",
                "webp:method=4",
                file_arg(names.dest(dest), fmt="webp"),
            ],
            parallel=parallel,
        )
        if _is_jpeg(src) or not dest.exists():
            return
        lossy = dest.stat().st_size
        if lossy <= _TRY_LOSSLESS * src.stat().st_size:
            return
        with tempfile.TemporaryDirectory() as folder:
            whole = Path(folder) / "o"  # pragma: no mutate — nome de um arquivo temporário
            lossless = ["-define", "webp:lossless=true", file_arg(whole, fmt="webp")]
            _checked([*source, *lossless], parallel=parallel)
            if whole.stat().st_size < lossy:
                shutil.copyfile(whole, dest)


def resize(
    src: Path, dest: Path, geometry: str, *, fmt: str = "png", parallel: bool = False
) -> None:
    """Grava em `dest` (formato `fmt`) o primeiro quadro de `src` no tamanho `geometry`."""
    with _SafeNames() as names:
        args = [file_arg(names.src(src)) + "[0]", "-resize", geometry]
        _checked([*args, file_arg(names.dest(dest), fmt=fmt)], parallel=parallel)


def rmse(a: Path, b: Path) -> float:
    """
    Erro quadrático médio normalizado (0 = iguais, 1 = opostas) entre duas imagens.

    O `magick compare` sai com 1 quando as imagens diferem; só 2 é erro.
    """
    with _SafeNames() as names:
        args = ["compare", "-metric", "RMSE", file_arg(names.src(a)), file_arg(names.src(b))]
        result = run_magick([*args, "null:"])
    match = re.search(r"\(([0-9.eE+-]+)\)", result.stderr)
    if result.returncode > 1 or match is None:
        raise ImagingError(_error(result))
    return float(match.group(1))


def measure(path: Path, *, parallel: bool = False) -> ImageStats:
    """
    Medidas para a triagem, com uma leitura da imagem (em pé, sobre cinza onde é transparente).

    - Cores: de uma amostra espalhada de até 512 px (exatas numa imagem até esse tamanho).
    - Nitidez: quanto a imagem (em cinza, até 512 px) muda borrada de leve (0x1), dividido
      por quanto muda borrada mais forte (0x2). Não depende do contraste: uma capa escura e
      nítida e uma capa clara e nítida dão o mesmo.
    """
    with _SafeNames() as names:
        return _measure(file_arg(names.src(path)) + "[0]", parallel=parallel)


_LOOK_SIDE = 16
_LOOK_BYTES = _LOOK_SIDE * _LOOK_SIDE * 3
# Depois de reduzir: na imagem inteira, metade do tempo da triagem ia nisto.
_OPAQUE = ("-background", "#808080", "-alpha", "remove", "-alpha", "off",
           "-colorspace", "sRGB")  # fmt: skip


def _changed_by_blur(sigma: int) -> list[str]:
    """Escreve quanto a última imagem da lista muda ao ser borrada (e deixa a lista igual)."""
    return ["(", "+clone", "(", "+clone", "-blur", f"0x{sigma}", ")", "-metric", "RMSE",
            "-compare", "-format", "%[distortion] ", "-write", "info:-", "+delete", ")"]  # fmt: skip


def _measure(first: str, *, parallel: bool) -> ImageStats:
    """A chamada de `measure`: as medidas em texto e, no fim, os pixels 16x16."""
    small = f"{_SAMPLE_SIDE}x{_SAMPLE_SIDE}>"
    r = run_magick(
        [first, "-auto-orient", "-format", "%m %w %h ", "-write", "info:-",
         "(", "+clone", "-sample", small, *_OPAQUE, "-format", "%k ", "-write", "info:-",
         "+delete", ")",
         "-resize", small, *_OPAQUE,
         "(", "+clone", "-colorspace", "gray", "-format",
         "%[fx:standard_deviation] %[fx:maxima-minima] ", "-write", "info:-",
         *_changed_by_blur(1), *_changed_by_blur(2), "+delete", ")",
         "-resize", f"{_LOOK_SIDE}x{_LOOK_SIDE}!", "-channel", "RGB", "-separate",
         "-append", "-depth", "8", "gray:-"],
        parallel=parallel,
        text=False,
    )  # fmt: skip
    out = bytes(r.stdout)
    fields = out[:-_LOOK_BYTES].split()
    if r.returncode != 0 or len(fields) != 8:
        err = bytes(r.stderr).decode(errors="replace").strip()[-200:]
        raise ImagingError(err or "magick did not give the size")
    fmt, w, h, k = fields[0].decode(), int(fields[1]), int(fields[2]), int(fields[3])
    spread, contrast, fine, coarse = map(float, fields[4:])
    hard = k <= _FEW_COLORS and _hard_edges(first, w, h, parallel=parallel)
    sharpness = fine / coarse if coarse else 0.0
    return ImageStats(fmt, w, h, k, spread, contrast, sharpness, hard, out[-_LOOK_BYTES:])


_ROWS = 128  # linhas da imagem lidas para ver os contornos
_EDGE = 32  # diferença de brilho (de 255) que conta como contorno
_NATIVE_SIDE = 1024  # acima disto nenhum console desenhava: pixel art só se foi ampliada
_SOFT_EDGES = 0.4  # contornos com um meio-tom no meio: pixel art mede até 0,16; capa, 0,45 ou mais
_SOFT_LINES = 0.25  # o mesmo, entre duas áreas lisas (a borda suave de um logo): até 0,19 × 0,40
_BUSY = 0.015  # mudanças de cor por pixel da linha: pixel art mede 0,02 ou mais
_GRADIENT = 0.05  # mudanças de até 3 níveis: pixel art mede até 0,02


def _hard_edges(first: str, width: int, height: int, *, parallel: bool) -> bool:
    """
    As cores mudam de uma vez, como em pixel art?

    Poucas cores não bastam: uma foto em tons de cinza tem no máximo 256, e um PNG
    reduzido a 256 cores também. Neles o contorno passa por um meio-tom.
    """
    rows = min(height, _ROWS)
    r = run_magick(
        [first, "-auto-orient", "-sample", f"{width}x{rows}!", *_OPAQUE, "-colorspace", "gray", "-depth", "8",
         "gray:-"],
        parallel=parallel,
        text=False,
    )  # fmt: skip
    px = bytes(r.stdout)
    if r.returncode != 0 or len(px) != width * rows:
        raise ImagingError(bytes(r.stderr).decode(errors="replace").strip()[-200:])
    return _hard_lines([px[y * width : (y + 1) * width] for y in range(rows)])


def _hard_lines(lines: list[bytes]) -> bool:
    """`_hard_edges` a partir das linhas em cinza."""
    width = len(lines[0])
    block = changes = slight = 0
    for line in lines:
        for x, (a, b) in enumerate(itertools.pairwise(line), 1):
            if a != b:
                block = math.gcd(block, x)
                changes += 1
                slight += abs(a - b) <= 3
        if block == 1 and width > _NATIVE_SIDE:
            return False
    if changes * block < _BUSY * width * len(lines):  # meia dúzia de retângulos não é um desenho
        return False
    if block > 1:  # todo pixel virou um bloco: pixel art ampliada um número inteiro de vezes
        return True
    return slight <= _GRADIENT * changes and _few_half_tones(lines)


def _few_half_tones(lines: list[bytes]) -> bool:
    """Quase todo contorno vai de uma cor à outra sem um meio-tom no pixel do meio?"""
    edges = soft = flat = soft_flat = 0
    for line in lines:
        five = zip(line, line[1:], line[2:], line[3:], line[4:], strict=False)  # pragma: no mutate — sem strict é igual  # fmt: skip
        for v, a, b, c, d in five:
            if abs(a - c) < _EDGE:
                continue
            middle = min(a, c) + 4 <= b <= max(a, c) - 4
            edges += 1
            soft += middle
            if v == a and c == d:
                flat += 1
                soft_flat += middle
    return soft <= _SOFT_EDGES * edges and soft_flat <= _SOFT_LINES * flat


@functools.lru_cache(maxsize=1)
def version() -> str:
    """Versão do ImageMagick (chave do cache da triagem)."""
    r = run_magick(["-version"])
    match = re.search(r"ImageMagick (\S+)", r.stdout or "")
    return match.group(1) if match else "unknown"


# O `-strip` do magick apaga também o perfil de cor, e as cores mudavam na tela: os outros
# metadados saem, o perfil fica.
_STRIP = ("+profile", "!icc,*", "+set", "comment")


def _output_args(fmt: str, *, lossless: bool) -> list[str]:
    """Qualidade do WebP (a de `webp.quality`; sem ela o magick usava 75) e o fundo do JPEG."""
    from emupipeline.core.run_context import run_config

    if fmt == "webp" and lossless:
        return ["-define", "webp:lossless=true"]
    if fmt == "webp":
        return ["-quality", str(run_config().schema.webp.quality), *_SHARP]
    if fmt in ("jpg", "jpeg"):  # não guarda transparência: branco no lugar de preto
        return ["-background", "white", "-alpha", "remove"]
    return []


def apply(
    src: Path, dest: Path, chain: Chain, *, fmt: str, parallel: bool = False, lossless: bool = False
) -> None:
    """
    Grava em `dest` (formato `fmt`) a imagem `src` com as operações do preset validado.

    WebP sem perda com `lossless`, com uma origem sem perda ou numa ampliação de pixel art
    (a compressão comum borra as bordas). Uma imagem que já tem transparência não perde
    mais nenhuma cor: o branco que sobrou é do desenho (um logo branco sumia inteiro).

    Raises:
        NothingLeftError: o preset apagaria a imagem inteira.
    """
    lossless = lossless or chain.has("nearest_scale") or _is_lossless_webp(src)
    with _SafeNames() as names:
        source, out = _source(names, src, parallel=parallel), names.dest(dest)
        cleared = chain.has("transparent") and _ask(source[0], "%[opaque]", parallel) == "False"
        chosen = chain.args(without="transparent" if cleared else None)
        steps = [a for arg in chosen for a in (_STRIP if arg == "-strip" else (arg,))]
        args = [*source, *steps, *_output_args(fmt, lossless=lossless)]
        target = file_arg(out, fmt=fmt)
        if not chain.has("trim", "transparent"):
            _checked([*args, target], parallel=parallel)
            return
        # Grava e, na mesma leitura, diz o tamanho e a maior opacidade que sobraram.
        told = ["-write", target, "-alpha", "extract", "-format", "%w %h %[max]\n", "info:"]
        left = _checked([*args, *told], parallel=parallel).stdout.split()
        if left[:2] == ["1", "1"] or left[2:] == ["0"]:
            raise NothingLeftError(
                "the preset would erase the full picture (it has one color only)"
            )


_FITTING = {"trim", "transparent", "resize", "srgb", "strip"}  # o que is_ready sabe conferir


def is_ready(path: Path, chain: Chain, *, parallel: bool) -> bool:
    """
    A imagem já é o que este preset de tamanho faria dela (regravar só perderia qualidade)?

    Só para presets que enquadram (`resize` que reduz, com corte de margem, fundo
    transparente e sRGB): com qualquer outra operação a resposta é não.
    """
    values = {name: dict(params) for name, params in chain.steps}
    if "resize" not in values or not _FITTING.issuperset(values):
        return False
    box = values["resize"]
    with _SafeNames() as names:
        arg = file_arg(names.src(path)) + "[0]"
        ask = ["identify", "-ping", "-format", "%w %h %[orientation] %[colorspace]\n", arg]
        width, height, turn, space = _checked(ask, parallel=parallel).stdout.split()
        fits = (
            box["fit"] == "inside" and int(width) <= box["width"] and int(height) <= box["height"]
        )
        if not fits or turn not in ("TopLeft", "Undefined") or space not in ("sRGB", "Gray"):
            return False
        if "transparent" in values and _ask(arg, "%[opaque]", parallel) != "False":
            return False
        if "trim" not in values:
            return True
        seen = [arg, "-fuzz", f"{values['trim']['fuzz']:g}%", "-format", "%@\n", "info:"]
        kept = str(_checked(seen, parallel=parallel).stdout).strip()
    return kept == f"{width}x{height}+0+0"


def _ask(arg: str, what: str, parallel: bool) -> str:
    """Uma propriedade da imagem, lendo os pixels."""
    args = ["identify", "-format", f"{what}\n", arg]
    return str(_checked(args, parallel=parallel).stdout).strip()


def _is_lossless_webp(path: Path) -> bool:
    """O quadro do WebP é do tipo sem perda (VP8L)? Anda pelos blocos do arquivo."""
    try:
        with path.open("rb") as fh:
            head = fh.read(12)
            if not (head.startswith(b"RIFF") and head.endswith(b"WEBP")):
                return False
            while len(block := fh.read(8)) == 8:
                if block.startswith(b"VP8L"):
                    return True
                size = int.from_bytes(block[4:], "little")
                fh.seek(size + size % 2, 1)
    except OSError:
        pass  # o magick diz o que houve com o arquivo
    return False
