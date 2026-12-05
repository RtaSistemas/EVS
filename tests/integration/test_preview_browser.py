"""
Prévia de preset num navegador de verdade (EVS-WO-003 T11), com o ImageMagick real.
Precisa de Node + playwright (Chromium); sem eles, é pulado.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.test_panel_browser import _free_port, _node_playwright

SCRIPT = Path(__file__).with_name("browser") / "preview_check.js"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

pytestmark = pytest.mark.integration


@pytest.mark.skipif(not _node_playwright(), reason="Node + playwright não instalados")
def test_preview_shows_before_and_after(config_factory: Any, tmp_project: Path) -> None:
    config_factory()
    imgs = tmp_project / "output" / "images"
    imgs.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURES / "valid.png", imgs / "sf2.png")
    port = _free_port()
    server = subprocess.Popen(  # noqa: S603 — argumentos em lista, sem shell
        [sys.executable, "-m", "emupipeline", "--web", "--no-browser", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=dict(os.environ),  # EMUPIPELINE_SETTINGS: o banco do teste
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.2)
        result = subprocess.run(  # noqa: S603 — argumentos em lista, sem shell
            [shutil.which("node") or "node", str(SCRIPT), f"http://127.0.0.1:{port}/"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    finally:
        server.terminate()
        server.wait(timeout=10)
    report = json.loads(result.stdout.strip().splitlines()[-1])
    assert report["problems"] == [], report
    assert report["width"] == "80%"
