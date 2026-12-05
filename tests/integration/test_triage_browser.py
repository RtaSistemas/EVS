"""
Triagem com miniaturas no painel (EVS-WO-007 T3), com o ImageMagick real.
Precisa de Node + playwright (Chromium) e do `magick`; sem eles, é pulado.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.test_panel_browser import _node_playwright, _run_with_panel

SCRIPT = Path(__file__).with_name("browser") / "triage_check.js"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

pytestmark = pytest.mark.integration


@pytest.mark.skipif(not _node_playwright(), reason="Node + playwright não instalados")
@pytest.mark.skipif(shutil.which("magick") is None, reason="ImageMagick não instalado")
def test_triage_thumbnails_load_in_the_panel(config_factory: Any, tmp_project: Path) -> None:
    config_factory()
    images = tmp_project / "output" / "images"
    reports = tmp_project / "output" / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    rows = ["arquivo,classes,grupo_duplicado,largura,altura,cores,desvio,nitidez,dhash"]
    for name, classes, group in (("snes/a.png", "blank", ""), ("snes/b.png", "", "1"),
                                 ("snes/c.png", "", "1")):  # fmt: skip
        (images / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURES / "valid.png", images / name)
        rows.append(f"{images / name},{classes},{group},64,64,5,0.01,0.01,00ff")
    (reports / "triagem-20200101-000000.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    report = _run_with_panel(SCRIPT)
    assert report["problems"] == [], report
    assert "1 vazias" in report["summary"] and "1 grupo(s) de duplicadas" in report["summary"]
    assert report["images"] == 3
    assert any(h.startswith("Duplicadas") for h in report["headings"])
