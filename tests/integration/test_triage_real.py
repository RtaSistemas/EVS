"""
Calibração da triagem com o ImageMagick real (EVS-WO-003 T8, D12).

Conjunto sintético gerado na hora (nada de arte de jogo no repositório), cada
imagem com a classe esperada. Os limites padrão de imaging.triage são os que
classificam este conjunto corretamente.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import pytest

from emupipeline.core import imaging

pytestmark = pytest.mark.integration

SHAPES = [
    "-fill", "black", "-draw", "rectangle 100,100 300,300",
    "-draw", "circle 500,300 600,400", "-fill", "red", "-draw", "rectangle 350,50 700,150",
]  # fmt: skip

# Foto com grão, contorno suave e "letras" inclinadas: como uma capa de verdade.
LETTERS = " ".join(
    f"polygon {x},{y} {x + 22},{y + 4} {x + 15},{y + 30} {x - 5},{y + 24}"
    for y in range(40, 560, 52)
    for x in range(40, 760, 44)
)
COVER = [
    "-size", "800x600", "-seed", "7", "xc:gray50", "+noise", "random", "-blur", "0x14",
    "-auto-level", "-attenuate", "0.3", "+noise", "gaussian", "-fill", "black",
    "-draw", "rectangle 0,0 400,600", "-fill", "white", "-draw", LETTERS, "-blur", "0x0.6",
]  # fmt: skip
SPRITE = [
    "-size", "48x40", "xc:white", "-fill", "blue", "-draw", "rectangle 4,4 20,20", "-fill", "red",
    "-draw", "rectangle 24,8 40,12", "-draw", "rectangle 28,20 32,36", "-draw", "line 2,38 20,24",
]  # fmt: skip
CLEAR = ["-size", "800x600", "xc:none", "-fill", "white", "-draw"]

# nome → (comando para gerar, classes esperadas)
LABELS: dict[str, tuple[list[str], str]] = {
    "nitida.png": (["-size", "800x600", "xc:white", *SHAPES], ""),
    "nitida_metade.png": (["-size", "800x600", "xc:white", *SHAPES, "-resize", "50%"], "small"),
    "borrada.png": (["-size", "800x600", "xc:white", *SHAPES, "-blur", "0x12"], "blurry"),
    "degrade.png": (["-size", "800x600", "gradient:navy-orange"], "blurry"),
    "vazia.png": (["-size", "800x600", "xc:gray50"], "blank"),
    "sprite.png": (SPRITE, "pixel_art small"),
    "sprite_20x.png": ([*SPRITE, "-scale", "2000%"], "pixel_art"),
    # Casos reais que saíam errados (step image_triage com as artes do box3d, docs/EVIDENCE.md):
    "capa.png": (COVER, ""),
    "capa_borrada.png": ([*COVER, "-blur", "0x6"], "blurry"),  # a nitidez antiga dizia que não
    "capa_ampliada.png": ([*COVER, "-resize", "12%", "-resize", "800x600!"], "blurry"),
    "capa_cinza.png": ([*COVER, "-colorspace", "gray", "-depth", "8"], ""),  # era pixel art
    "capa_256.png": ([*COVER, "-colors", "256"], ""),  # era pixel art
    "logo_branco.png": ([*CLEAR, "rectangle 100,200 700,400"], ""),
    "marca_esquerda.png": ([*CLEAR, "rectangle 40,40 160,120"], ""),
    "marca_direita.png": ([*CLEAR, "circle 700,500 740,540"], ""),
    "transparente.png": (["-size", "800x600", "xc:none"], "blank"),
}


def test_calibration_set(tmp_project: Path, config_factory: Any) -> None:
    folder = tmp_project / "calibracao"
    folder.mkdir()
    config_factory({"paths": {"images": str(folder)}})
    for name, (cmd, _) in LABELS.items():
        r = imaging.run_magick([*cmd, f"png:{folder / name}"])
        assert r.returncode == 0, r.stderr

    whole = (folder / "capa.png").read_bytes()
    (folder / "cortada.png").write_bytes(whole[: len(whole) // 2])

    from emupipeline.steps.step_triage import ImageTriage

    ImageTriage().run()

    (report,) = (tmp_project / "output" / "reports").glob("triagem-*.csv")
    rows = {Path(r["arquivo"]).name: r for r in csv.DictReader(report.open(encoding="utf-8"))}
    got = {name: rows[name]["classes"] for name in rows}
    assert got == {**{name: expected for name, (_, expected) in LABELS.items()},
                   "cortada.png": "broken"}  # fmt: skip
    # A mesma imagem em outro tamanho, em cinza ou com menos cores é duplicata; formas
    # diferentes em fundo transparente não são (64 moldes do box3d formavam um grupo só).
    groups: dict[str, set[str]] = {}
    for name, row in rows.items():
        groups.setdefault(row["grupo_duplicado"], set()).add(name)
    alone = groups.pop("")
    assert {"marca_esquerda.png", "marca_direita.png", "logo_branco.png", "vazia.png",
            "transparente.png", "degrade.png"} <= alone  # fmt: skip
    assert any({"nitida.png", "nitida_metade.png"} <= g for g in groups.values())
    assert any({"capa.png", "capa_256.png"} <= g for g in groups.values())
    assert {"sprite.png", "sprite_20x.png"} in groups.values()
