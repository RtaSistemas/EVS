"""
O CI roda o que existe (débito técnico 2, 2026-12-10).

Os testes de navegador eram pulados em silêncio no CI (sem Playwright), e um
script de navegador podia existir sem teste que o chamasse. Aqui isso vira falha.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests"
CI = ROOT / ".github" / "workflows" / "ci.yml"
REQUIRE = "EMUPIPELINE_REQUIRE_BROWSER"


def _jobs() -> dict[str, Any]:
    jobs: dict[str, Any] = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]
    return jobs


def _job_text(job: dict[str, Any]) -> str:
    return yaml.safe_dump(job, allow_unicode=True)


def test_every_browser_script_is_run_by_a_test() -> None:
    scripts = sorted(TESTS.rglob("browser/*.js"))
    assert scripts, "nenhum script de navegador encontrado"
    code = "\n".join(p.read_text(encoding="utf-8") for p in TESTS.rglob("test_*.py"))
    orphans = [str(s.relative_to(ROOT)) for s in scripts if f'"{s.name}"' not in code]
    assert orphans == [], f"script de navegador sem teste que o rode: {orphans}"


def test_browser_tests_do_not_skip_silently() -> None:
    """Quem precisa de navegador usa o fixture `browser_ready` (falha no CI se faltar)."""
    offenders = [
        str(p.relative_to(ROOT))
        for p in TESTS.rglob("test_*.py")
        if "skipif(not " + "_node_playwright()" in p.read_text(encoding="utf-8")
    ]
    assert offenders == [], f"use o fixture browser_ready em vez de skipif: {offenders}"


def test_ci_installs_a_pinned_playwright_and_requires_the_browser() -> None:
    jobs = [j for j in _jobs().values() if "playwright" in _job_text(j)]
    assert len(jobs) == 1, "um job do CI instala o Playwright"
    job = jobs[0]
    text = _job_text(job)
    assert 'npm install -g "playwright@${PLAYWRIGHT_VERSION}"' in text
    assert "playwright install --with-deps chromium" in text
    assert job.get("env", {}).get(REQUIRE) == "1"
    # Os testes trocam XDG_CACHE_HOME por uma máquina falsa; sem um lugar fixo, o
    # Playwright procura o Chromium lá e não acha (CI de 17fb42c).
    # Definido num step (GITHUB_ENV): o `env` do job não aceita o contexto `runner`.
    assert 'PLAYWRIGHT_BROWSERS_PATH=$RUNNER_TEMP/pw-browsers" >> "$GITHUB_ENV"' in text
    assert "tests/integration/" in text and "tests/e2e/test_panel_browser.py" in text


def test_env_outside_steps_uses_only_allowed_contexts() -> None:
    """`env` do workflow e do job não aceitam `runner.*`: o GitHub recusa o arquivo.

    Foi o que aconteceu no CI de 1aff39b: nenhum job rodou.
    """
    workflow = yaml.safe_load(CI.read_text(encoding="utf-8"))
    envs = [workflow.get("env", {})] + [j.get("env", {}) for j in _jobs().values()]
    bad = [f"{k}: {v}" for env in envs for k, v in env.items() if "runner." in str(v)]
    assert bad == [], f"contexto `runner` fora de um step: {bad}"


def test_the_playwright_version_is_pinned_exactly() -> None:
    version = yaml.safe_load(CI.read_text(encoding="utf-8"))["env"].get("PLAYWRIGHT_VERSION")
    assert version and re.fullmatch(r"\d+\.\d+\.\d+", str(version))


def test_every_job_runs_on_a_fixed_system_version() -> None:
    """`ubuntu-latest` muda sozinho: virou 26.04 e o apt deixou de achar ffmpeg (CI de 4650e1a)."""
    loose = []
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for name, job in (yaml.safe_load(wf.read_text(encoding="utf-8")).get("jobs") or {}).items():
            image = str(job.get("runs-on", ""))
            if image.endswith("-latest"):
                loose.append(f"{wf.name}:{name} ({image})")
    assert loose == [], f"fixe a versão do sistema (ex.: ubuntu-24.04): {loose}"


def test_the_binary_is_built_with_the_stable_python() -> None:
    """D28: o binário (e o futuro AppImage) sai do Python 3.13, a versão mais madura."""
    steps = _jobs()["build-binary"]["steps"]
    versions = [s["with"]["python-version"] for s in steps if "python-version" in s.get("with", {})]
    assert versions == ["3.13"]
