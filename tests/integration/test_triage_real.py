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

# nome → (comando para gerar, classes esperadas)
LABELS: dict[str, tuple[list[str], str]] = {
    "nitida.png": (["-size", "800x600", "xc:white", *SHAPES], ""),
    "nitida_metade.png": (["-size", "800x600", "xc:white", *SHAPES, "-resize", "50%"], "small"),
    "borrada.png": (["-size", "800x600", "xc:white", *SHAPES, "-blur", "0x12"], "blurry"),
    "degrade.png": (["-size", "800x600", "gradient:navy-orange"], "blurry"),
    "vazia.png": (["-size", "800x600", "xc:gray50"], "blank"),
    "sprite.png": (
        ["-size", "48x40", "xc:white", "-fill", "blue", "-draw", "rectangle 4,4 20,20"],
        "pixel_art small",
    ),
}


def test_calibration_set(tmp_project: Path, config_factory: Any) -> None:
    folder = tmp_project / "calibracao"
    folder.mkdir()
    config_factory({"imaging": {"triage": {"folder": str(folder)}}})
    for name, (cmd, _) in LABELS.items():
        r = imaging.run_magick([*cmd, f"png:{folder / name}"])
        assert r.returncode == 0, r.stderr

    from emupipeline.steps.step_triage import ImageTriage

    ImageTriage().run()

    (report,) = (tmp_project / "output" / "reports").glob("triagem-*.csv")
    rows = {Path(r["arquivo"]).name: r for r in csv.DictReader(report.open(encoding="utf-8"))}
    got = {name: rows[name]["classes"] for name in LABELS}
    assert got == {name: expected for name, (_, expected) in LABELS.items()}
    # A mesma imagem em outro tamanho é duplicata da original.
    assert rows["nitida.png"]["grupo_duplicado"] != ""
    assert rows["nitida.png"]["grupo_duplicado"] == rows["nitida_metade.png"]["grupo_duplicado"]
    assert rows["sprite.png"]["grupo_duplicado"] == ""
