"""
Painel num navegador de verdade (WO-001 T15): sem erro de console e sem violação
de CSP ao abrir o painel e rodar uma simulação.

Precisa de Node e do pacote "playwright" do Node (com o Chromium). Sem eles, é
pulado. No ambiente de desenvolvimento: `npm i -g playwright && npx playwright
install chromium`.
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("browser") / "panel_check.js"


def _node_playwright() -> bool:
    node = shutil.which("node")
    if node is None:
        return False
    probe = subprocess.run(
        [node, "-e", "require('playwright')"], capture_output=True, timeout=30, check=False
    )
    return probe.returncode == 0


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.skipif(not _node_playwright(), reason="Node + playwright não instalados")
def test_panel_has_no_console_errors_or_csp_violations(config_factory) -> None:
    cfg = config_factory()
    port = _free_port()
    server = subprocess.Popen(
        [sys.executable, "-m", "emupipeline", "--web", "--no-browser", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={**__import__("os").environ, "EMUPIPELINE_CONFIG": str(cfg.path)},
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.2)
        result = subprocess.run(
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
    assert report["fontsOk"] is True
    assert "SIMULA" in report["badge"]
