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
INSTALL_HINT = "Instale com: emupipeline tools install imagemagick"
GRACE_S = 30  # além de imaging.limits.time: o magick para sozinho antes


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
        raise ValueError(f"caminho de imagem precisa ser absoluto: {path}")
    if "%" in str(path):
        raise ValueError(f"caminho com % não vai para o magick: {path}")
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
                        raise ImagingError(f"não consegui gravar {final}: {err}") from None
        finally:
            if self._tmp is not None:
                self._tmp.cleanup()

    def _private(self, path: Path) -> Path:
        """Um nome novo, sem `%`, na pasta temporária (criada na primeira vez)."""
        if self._tmp is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="emupipeline-magick-")
        if "%" in self._tmp.name:
            raise ImagingError(
                f"a pasta temporária {self._tmp.name} tem %: o magick não lê nomes com %"
                f" ({path.name}); escolha outra em TMPDIR"
            )
        self._count += 1
        return Path(self._tmp.name) / f"{self._count}{path.suffix.replace('%', '')}"

    def src(self, path: Path) -> Path:
        """Caminho que o magick pode ler com o conteúdo de `path`."""
        if "%" not in str(path):
            return path
        safe = self._private(path)
        try:
            # os.link não segue link simbólico no Linux: um link relativo (o step 5
            # cria assim) ficaria quebrado, ou apontando para outro arquivo, aqui.
            os.link(path.resolve(), safe)
        except OSError:
            try:
                shutil.copyfile(path, safe)
            except OSError as err:
                raise ImagingError(
                    f"o magick não lê nome com % e não consegui ligar nem copiar {path}: {err}"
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
    return text[-300:] or f"magick saiu com código {result.returncode}"


# same_picture: diferença aceita (0 a 1) = esta parte da variação da original, com um piso.
_SAME_SHARE = 0.6
_SAME_FLOOR = 0.05

_SAMPLE_SIDE = 512  # amostra para contar cores (pixels de lado)
_FEW_COLORS = 4096  # até aqui, conta as da imagem inteira (limite de pixel_art_max_colors)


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
        return Failed(f"magick não rodou: {exc}")
    # Aviso também reprova: um JPEG truncado só gera aviso e sai com 0, mesmo
    # com -regard-warnings (ImageMagick 7.1.2).
    if result.returncode != 0 or (result.stderr or "").strip():
        return Failed(f"imagem inválida: {_error(result)}")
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


def same_picture(src: Path, out: Path, *, scale: int | None) -> Result:
    """
    `out` é a imagem `src` ampliada `scale` vezes? Compara o tamanho e o desenho.
    Com `scale` None, só o desenho (o tamanho pode ser qualquer um).

    Uma GPU com defeito (ou sem memória) grava uma imagem preta ou com lixo, que decodifica
    sem erro. As duas são reduzidas ao mesmo tamanho: o erro entre elas tem de ser bem
    menor que a variação da original (uma saída de uma cor só erra pelo menos isso).
    """
    if scale is not None:
        before, after = identify(src, parallel=True), identify(out, parallel=True)
        want = (before.width * scale, before.height * scale)
        if (after.width, after.height) != want:
            return Failed(f"saiu com {after.width}x{after.height}; esperava {want[0]}x{want[1]}")
    view = ["-background", "#808080", "-alpha", "remove", "-alpha", "off"]
    view += ["-colorspace", "sRGB", "-resize", "128x128!"]
    with _SafeNames() as names:
        a, b = file_arg(names.src(src)) + "[0]", file_arg(names.src(out)) + "[0]"
        spread = _checked([a, *view, "-format", "%[fx:standard_deviation]", "info:"], parallel=True)
        diff = _checked(
            ["(", a, *view, ")", "(", b, *view, ")", "-metric", "RMSE", "-compare",
             "-format", "%[distortion]", "info:"], parallel=True,
        )  # fmt: skip
    error, limit = float(diff.stdout), max(_SAME_FLOOR, _SAME_SHARE * float(spread.stdout))
    if error > limit:
        return Failed(
            f"a saída não parece a mesma imagem (diferença {error:.2f}; aceito até {limit:.2f})"
        )
    return Verified(f"mesma imagem (diferença {error:.3f})")


def _checked(args: Sequence[str], *, parallel: bool) -> subprocess.CompletedProcess[str]:
    """Roda o magick; qualquer falha (código, tempo, programa) vira ImagingError."""
    try:
        result = run_magick(args, parallel=parallel)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ImagingError(f"magick não rodou: {exc}") from None
    if result.returncode != 0:
        raise ImagingError(_error(result))
    return result


WEBP_MAX_SIDE = 16383  # o formato não guarda mais que isso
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
    Medidas para a triagem.

    Cores: exatas até `_FEW_COLORS`; acima disso, pelo menos as contadas numa amostra do
    meio da imagem (contar todas em 12 MP leva meio minuto, e só importa se são poucas).

    Nitidez = RMSE entre a imagem (em cinza, até 512 px) e ela mesma borrada
    (0x2): imagem nítida muda muito, imagem já borrada quase nada.
    """
    with _SafeNames() as names:
        return _measure(file_arg(names.src(path)), parallel=parallel)


def _many_colors(arg: str, info: ImageInfo, *, parallel: bool) -> int | None:
    """Cores na amostra do meio, se já passam de `_FEW_COLORS`; None: é preciso contar tudo."""
    side = _SAMPLE_SIDE
    if info.width * info.height <= side * side:
        return None
    x, y = max(0, (info.width - side) // 2), max(0, (info.height - side) // 2)
    sample = run_magick(
        ["identify", "-format", "%k", f"{arg}[{side}x{side}+{x}+{y}]"], parallel=parallel
    )
    if sample.returncode != 0:
        raise ImagingError(_error(sample))
    colors = int(sample.stdout.split()[0])
    return colors if colors > _FEW_COLORS else None


def _measure(arg: str, *, parallel: bool) -> ImageStats:
    """As chamadas de `measure` (`arg` já é o argumento do magick)."""
    first = f"{arg}[0]"
    colors = _many_colors(arg, _identify(arg, parallel=parallel), parallel=parallel) or "%k"
    r = run_magick(
        [
            "identify",
            "-format",
            f"%m %w %h {colors} %[fx:mean] %[fx:standard_deviation]\n",
            first,
        ],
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
    with _SafeNames() as names:
        first = file_arg(names.src(path)) + "[0]"
        r = run_magick(
            [first, "-colorspace", "gray", "-resize", "9x8!", "-depth", "8", "gray:-"],
            parallel=parallel,
            text=False,
        )
    px = bytes(r.stdout)
    if r.returncode != 0 or len(px) != 72:
        err = bytes(r.stderr).decode(errors="replace")[-200:]
        why = err or f"o magick devolveu {len(px)} bytes; esperava 72 (9x8 em cinza)"
        raise ImagingError(f"dHash: {why}")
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

    `lossless`: WebP sem perda (pixel art: a compressão comum borra as bordas).
    """
    with _SafeNames() as names:
        steps = [a for arg in chain.args() for a in (_STRIP if arg == "-strip" else (arg,))]
        args = [
            *_source(names, src, parallel=parallel),
            *steps,
            *_output_args(fmt, lossless=lossless),
            file_arg(names.dest(dest), fmt=fmt),
        ]
        _checked(args, parallel=parallel)
