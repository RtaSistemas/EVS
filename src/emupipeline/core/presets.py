"""
Presets de pós-processamento de imagem (EVS-WO-003 T9, decisão D8).

Um preset é uma lista de operações de um registro FECHADO. Cada operação tem
parâmetros tipados com faixa (ou lista de valores) e é ela que monta os
argumentos do ImageMagick. Nenhum texto do usuário chega ao `magick`: o que vem
do config é validado aqui e convertido; o resto é recusado com o nome do campo.

    imaging:
      presets:
        minha_capa:
          - auto_level
          - unsharp: {sigma: 0.8, amount: 0.8}
          - strip
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence


@dataclass(frozen=True)
class Param:
    """Parâmetro de uma operação: número numa faixa, ou um valor de uma lista."""

    name: str
    kind: type
    default: Any
    minimum: float = 0
    maximum: float = 0
    choices: tuple[str, ...] = ()
    odd: bool = False

    def check(self, value: Any, op: str) -> Any:
        """O valor convertido, ou ValueError com o nome do campo."""
        where = f"{op}.{self.name}"
        if self.choices:
            if value not in self.choices:
                raise ValueError(
                    f"{where}: use one of {', '.join(self.choices)} (the value was {value!r})"
                )
            return value
        if self.kind is bool:
            if not isinstance(value, bool):
                raise ValueError(f"{where}: use true or false (the value was {value!r})")
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{where}: must be a number (the value was {value!r})")
        if self.kind is int and int(value) != value:
            raise ValueError(f"{where}: must be an integer (the value was {value!r})")
        if not self.minimum <= value <= self.maximum:
            raise ValueError(
                f"{where}: from {self.minimum:g} to {self.maximum:g} (the value was {value!r})"
            )
        if self.odd and int(value) % 2 == 0:
            raise ValueError(f"{where}: must be an odd number (the value was {value!r})")
        return self.kind(value)


@dataclass(frozen=True)
class Operation:
    """Uma operação do registro: nome, parâmetros e montagem dos argumentos."""

    name: str
    build: Callable[[dict[str, Any]], list[str]]
    params: tuple[Param, ...] = ()


def _g(x: float) -> str:
    return f"{x:g}"


def _per_channel(args: list[str], on: bool) -> list[str]:
    return ["-channel", "RGB", *args, "+channel"] if on else args


def _transparent(v: dict[str, Any]) -> list[str]:
    """
    Fundo `color` → transparente, só o que encosta na borda da imagem.

    O branco de dentro (letras, olhos de um desenho) é do logo e fica; `inside` tira a
    cor da imagem inteira. Um contorno de 1 pixel liga os cantos: um ponto de partida basta.
    """
    fuzz = ["-fuzz", f"{_g(v['fuzz'])}%"]
    if v["inside"]:
        return [*fuzz, "-transparent", v["color"]]
    ring = ["-alpha", "set", "-compose", "Copy", "-bordercolor", v["color"], "-border", "1"]
    clear = ["-fill", "none", "-floodfill", "+0+0", v["color"]]
    return [*ring, *fuzz, *clear, "-shave", "1x1", "-compose", "Over"]


_FIT = {"inside": ">", "cover": "^", "exact": "!"}

OPERATIONS: dict[str, Operation] = {
    op.name: op
    for op in (
        Operation(
            "unsharp",
            lambda v: [
                "-unsharp",
                f"{_g(v['radius'])}x{_g(v['sigma'])}+{_g(v['amount'])}+{_g(v['threshold'])}",
            ],
            (
                Param("radius", float, 0, 0, 10),
                Param("sigma", float, 1.0, 0.1, 10),
                Param("amount", float, 1.0, 0, 5),
                Param("threshold", float, 0.02, 0, 1),
            ),
        ),
        Operation(
            "adaptive_sharpen",
            lambda v: ["-adaptive-sharpen", f"{_g(v['radius'])}x{_g(v['sigma'])}"],
            (Param("radius", float, 0, 0, 10), Param("sigma", float, 1.0, 0.1, 10)),
        ),
        Operation("auto_level", lambda v: ["-auto-level"]),
        Operation("auto_gamma", lambda v: ["-auto-gamma"]),
        Operation("white_balance", lambda v: ["-white-balance"]),
        Operation("despeckle", lambda v: ["-despeckle"]),
        Operation(
            # Mediana: tira ruído e blocos de JPEG sem borrar bordas como o wavelet.
            "median",
            lambda v: ["-statistic", "median", f"{v['size']}x{v['size']}"],
            (Param("size", int, 3, 3, 9, odd=True),),
        ),
        Operation("srgb", lambda v: ["-colorspace", "sRGB"]),
        Operation("strip", lambda v: ["-strip"]),
        Operation(
            "contrast_stretch",
            # Por canal tira a dominante de cor (capa amarelada); o ajuste conjunto não tira.
            lambda v: _per_channel(
                ["-contrast-stretch", f"{_g(v['black'])}%x{_g(v['white'])}%"], v["per_channel"]
            ),
            (
                Param("black", float, 0.5, 0, 50),
                Param("white", float, 0.5, 0, 50),
                Param("per_channel", bool, False),
            ),
        ),
        Operation(
            "modulate",
            lambda v: ["-modulate", f"{_g(v['brightness'])},{_g(v['saturation'])},{_g(v['hue'])}"],
            (
                Param("brightness", float, 100, 0, 200),
                Param("saturation", float, 100, 0, 200),
                Param("hue", float, 100, 0, 200),
            ),
        ),
        Operation(
            "denoise",
            lambda v: ["-wavelet-denoise", f"{_g(v['strength'])}%"],
            (Param("strength", float, 5, 0, 50),),
        ),
        Operation(
            "deskew",
            lambda v: ["-deskew", f"{_g(v['threshold'])}%"],
            (Param("threshold", float, 40, 0, 100),),
        ),
        Operation(
            "trim",
            lambda v: ["-fuzz", f"{_g(v['fuzz'])}%", "-trim", "+repage"],
            (Param("fuzz", float, 5, 0, 50),),
        ),
        Operation(
            "transparent",
            _transparent,
            (
                Param("color", str, "white", choices=("white", "black")),
                Param("fuzz", float, 5, 0, 50),
                Param("inside", bool, False),
            ),
        ),
        Operation(
            "resize",
            lambda v: ["-resize", f"{v['width']}x{v['height']}{_FIT[v['fit']]}"],
            (
                Param("width", int, 640, 1, 20000),
                Param("height", int, 480, 1, 20000),
                Param("fit", str, "inside", choices=tuple(_FIT)),
            ),
        ),
        Operation(
            "extent",
            lambda v: [
                "-gravity",
                v["gravity"],
                "-background",
                v["background"],
                "-extent",
                f"{v['width']}x{v['height']}",
            ],
            (
                Param("width", int, 640, 1, 20000),
                Param("height", int, 480, 1, 20000),
                Param(
                    "gravity", str, "center", choices=("center", "north", "south", "east", "west")
                ),
                Param("background", str, "none", choices=("none", "white", "black")),
            ),
        ),
        Operation(
            "nearest_scale",
            lambda v: ["-filter", "point", "-scale", f"{v['factor'] * 100}%"],
            (Param("factor", int, 2, 2, 16),),
        ),
    )
}


@dataclass(frozen=True)
class Chain:
    """Operações já validadas, prontas para o ImageMagick (core.imaging.apply)."""

    steps: tuple[tuple[str, tuple[tuple[str, Any], ...]], ...] = field(default=())

    def has(self, *names: str) -> bool:
        """A cadeia tem alguma destas operações?"""
        return any(name in names for name, _ in self.steps)

    def args(self, *, without: str | None = None) -> list[str]:
        """Argumentos do `magick`, na ordem das operações (menos a operação `without`)."""
        out: list[str] = []
        for name, values in self.steps:
            if name != without:
                out += OPERATIONS[name].build(dict(values))
        return out


def parse(spec: Sequence[str | Mapping[str, Mapping[str, Any]]]) -> Chain:
    """
    Valida uma lista do config e devolve a cadeia.

    Raises:
        ValueError: operação desconhecida, parâmetro desconhecido ou valor fora da faixa.
    """
    if not spec:
        raise ValueError("empty preset: give one operation or more")
    steps = []
    for item in spec:
        if isinstance(item, str):
            name, given = item, {}
        elif isinstance(item, dict) and len(item) == 1:
            name, raw = next(iter(item.items()))
            given = dict(raw or {})
        else:
            raise ValueError(
                f"this preset item is not valid: {item!r} (use 'name' or {{name: {{…}}}})"
            )
        op = OPERATIONS.get(name)
        if op is None:
            raise ValueError(
                f"unknown operation: {name!r}. Known operations: {', '.join(sorted(OPERATIONS))}"
            )
        known = {p.name: p for p in op.params}
        extra = sorted(set(given) - set(known))
        if extra:
            raise ValueError(f"{name}: unknown parameter {', '.join(extra)}")
        values = tuple((p.name, p.check(given.get(p.name, p.default), name)) for p in op.params)
        steps.append((name, values))
    return Chain(tuple(steps))


# Presets prontos (o config pode criar outros com nomes novos).
BUILTIN: dict[str, list[Any]] = {
    "sharpen_light": [{"unsharp": {"sigma": 0.8, "amount": 0.8, "threshold": 0.01}}],
    "sharpen_strong": [{"unsharp": {"sigma": 1.2, "amount": 1.5, "threshold": 0.01}}],
    "sharpen_upscaled": [{"unsharp": {"sigma": 1.0, "amount": 1.0, "threshold": 0.02}}],
    "pixel_art": [{"nearest_scale": {"factor": 2}}],
    "transparent_logo": [{"trim": {"fuzz": 5}}, {"transparent": {"color": "white"}}, "strip"],
    # Restauração: escolhidas pelo erro contra a imagem limpa, em arte real estragada de
    # propósito (docs/EVIDENCE.md, step image_presets) e em desenhos (test_presets_real.py).
    # Contraste POR CANAL tira a dominante amarela; white-balance e wavelet pioravam.
    # despeckle, não mediana: ela apagava o detalhe e piorava um JPEG comum.
    # deskew fica de fora do old_scan: numa imagem reta ele gira ~0,2° e aumenta a tela
    # (medido: piora). Quem tem scan torto acrescenta `deskew` num preset próprio.
    "old_scan": [
        {"trim": {"fuzz": 5}}, "despeckle",
        {"contrast_stretch": {"black": 0.1, "white": 0.1, "per_channel": True}}, "srgb", "strip",
    ],
    "faded_cover": [
        {"contrast_stretch": {"black": 0.1, "white": 0.1, "per_channel": True}}, "srgb", "strip",
    ],
    "bad_jpeg": ["despeckle", "strip"],
    # Normalizar para o frontend (step image_normalize), para uma tela de 1920x1080.
    # Logo: corta a margem e deixa o fundo branco transparente (sai em PNG).
    "normalize_cover": [{"resize": {"width": 1024, "height": 1024}}, "srgb", "strip"],
    "normalize_logo": [{"trim": {"fuzz": 5}}, {"transparent": {"color": "white"}},
                        {"resize": {"width": 800, "height": 320}}, "strip"],
    "normalize_screen": [{"resize": {"width": 1280, "height": 960}}, "srgb", "strip"],
}  # fmt: skip


# The names before version 5.2 (D41). The configuration migrates (schema 10). The record of the
# files that are done keeps the old name: a new one would apply each preset a second time.
RENAMED: dict[str, str] = {
    "nitidez_suave": "sharpen_light",
    "nitidez_forte": "sharpen_strong",
    "nitidez_upscale": "sharpen_upscaled",
    "logo_transparente": "transparent_logo",
    "scan_antigo": "old_scan",
    "capa_desbotada": "faded_cover",
    "jpeg_ruim": "bad_jpeg",
    "normalizar_capa": "normalize_cover",
    "normalizar_logo": "normalize_logo",
    "normalizar_tela": "normalize_screen",
}


def done_name(name: str) -> str:
    """The name that identifies the preset in the record of the files that are done."""
    return {new: old for old, new in RENAMED.items()}.get(name, name)


def resolve(name: str) -> Chain:
    """O preset `name`: do config da execução (imaging.presets) ou embutido."""
    from emupipeline.core.run_context import run_config

    user = run_config().schema.imaging.presets
    spec = user.get(name) or BUILTIN.get(name)
    if spec is None:
        known = sorted({*BUILTIN, *user})
        raise ValueError(f"the preset {name!r} does not exist. Available: {', '.join(known)}")
    return parse(spec)
