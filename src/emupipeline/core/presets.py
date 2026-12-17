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
                raise ValueError(f"{where}: use um de {', '.join(self.choices)} (veio {value!r})")
            return value
        if self.kind is bool:
            if not isinstance(value, bool):
                raise ValueError(f"{where}: use true ou false (veio {value!r})")
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{where}: precisa ser número (veio {value!r})")
        if self.kind is int and int(value) != value:
            raise ValueError(f"{where}: precisa ser inteiro (veio {value!r})")
        if not self.minimum <= value <= self.maximum:
            raise ValueError(f"{where}: entre {self.minimum:g} e {self.maximum:g} (veio {value!r})")
        if self.odd and int(value) % 2 == 0:
            raise ValueError(f"{where}: precisa ser ímpar (veio {value!r})")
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
            lambda v: ["-fuzz", f"{_g(v['fuzz'])}%", "-transparent", v["color"]],
            (
                Param("color", str, "white", choices=("white", "black")),
                Param("fuzz", float, 5, 0, 50),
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

    def args(self) -> list[str]:
        """Argumentos do `magick`, na ordem das operações."""
        out: list[str] = []
        for name, values in self.steps:
            out += OPERATIONS[name].build(dict(values))
        return out


def parse(spec: Sequence[str | Mapping[str, Mapping[str, Any]]]) -> Chain:
    """
    Valida uma lista do config e devolve a cadeia.

    Raises:
        ValueError: operação desconhecida, parâmetro desconhecido ou valor fora da faixa.
    """
    if not spec:
        raise ValueError("preset vazio: liste ao menos uma operação")
    steps = []
    for item in spec:
        if isinstance(item, str):
            name, given = item, {}
        elif isinstance(item, dict) and len(item) == 1:
            name, raw = next(iter(item.items()))
            given = dict(raw or {})
        else:
            raise ValueError(f"item de preset inválido: {item!r} (use 'nome' ou {{nome: {{…}}}})")
        op = OPERATIONS.get(name)
        if op is None:
            raise ValueError(
                f"operação desconhecida: {name!r}. Conhecidas: {', '.join(sorted(OPERATIONS))}"
            )
        known = {p.name: p for p in op.params}
        extra = sorted(set(given) - set(known))
        if extra:
            raise ValueError(f"{name}: parâmetro desconhecido {', '.join(extra)}")
        values = tuple((p.name, p.check(given.get(p.name, p.default), name)) for p in op.params)
        steps.append((name, values))
    return Chain(tuple(steps))


# Presets prontos (o config pode criar outros com nomes novos).
BUILTIN: dict[str, list[Any]] = {
    "nitidez_suave": [{"unsharp": {"sigma": 0.8, "amount": 0.8, "threshold": 0.01}}],
    "nitidez_forte": [{"unsharp": {"sigma": 1.2, "amount": 1.5, "threshold": 0.01}}],
    "nitidez_upscale": [{"unsharp": {"sigma": 1.0, "amount": 1.0, "threshold": 0.02}}],
    "pixel_art": [{"nearest_scale": {"factor": 2}}],
    "logo_transparente": [{"trim": {"fuzz": 5}}, {"transparent": {"color": "white"}}, "strip"],
    # Restauração (T12): cadeias escolhidas medindo o erro (RMSE) contra a imagem
    # limpa em imagens estragadas de propósito (tests/integration/test_presets_real.py).
    # Contraste POR CANAL tira a dominante amarela; white-balance e wavelet pioravam.
    # deskew saiu do scan_antigo: numa imagem reta ele gira ~0,2° e aumenta a tela
    # (medido: piora). Quem tem scan torto acrescenta `deskew` num preset próprio.
    "scan_antigo": [
        {"trim": {"fuzz": 5}}, {"median": {"size": 3}},
        {"contrast_stretch": {"per_channel": True}}, "srgb", "strip",
    ],
    "capa_desbotada": [
        {"contrast_stretch": {"per_channel": True}}, {"modulate": {"saturation": 105}},
        "srgb", "strip",
    ],
    "jpeg_ruim": [{"median": {"size": 3}}, "strip"],
    # Normalizar para o frontend (step image_normalize): variante por aparelho no
    # sufixo (_deck: tela 1280x800; _tv: 1920x1080). Logo: corta a margem e deixa
    # o fundo branco transparente (sai em PNG).
    **{
        f"normalizar_{kind}_{device}": chain
        for device, scale in (("deck", 1), ("tv", 2))
        for kind, chain in (
            ("capa", [{"resize": {"width": 512 * scale, "height": 512 * scale}}, "srgb",
                      "strip"]),
            ("logo", [{"trim": {"fuzz": 5}}, {"transparent": {"color": "white"}},
                      {"resize": {"width": 400 * scale, "height": 160 * scale}}, "strip"]),
            ("tela", [{"resize": {"width": 640 * scale, "height": 480 * scale}}, "srgb",
                      "strip"]),
        )
    },
}  # fmt: skip


def for_device(name: str, device: str, known: set[str] | dict[str, Any]) -> str | None:
    """O preset `name_device` se existir; senão `name`; None se nenhum existir."""
    for candidate in (f"{name}_{device}", name):
        if candidate in known:
            return candidate
    return None


def resolve(name: str) -> Chain:
    """O preset `name`: do config da execução (imaging.presets) ou embutido."""
    from emupipeline.core.run_context import run_config

    user = run_config().schema.imaging.presets
    spec = user.get(name) or BUILTIN.get(name)
    if spec is None:
        known = sorted({*BUILTIN, *user})
        raise ValueError(f"preset {name!r} não existe. Disponíveis: {', '.join(known)}")
    return parse(spec)
