"""
The CI runs what exists (technical debt 2, 2026-12-10).

The browser tests were skipped in the CI without a message (no Playwright), and a browser script
could exist without a test that calls it. Here this becomes a failure.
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
    assert scripts, "found no browser script"
    code = "\n".join(p.read_text(encoding="utf-8") for p in TESTS.rglob("test_*.py"))
    orphans = [str(s.relative_to(ROOT)) for s in scripts if f'"{s.name}"' not in code]
    assert orphans == [], f"browser script without a test that runs it: {orphans}"


def test_browser_tests_do_not_skip_silently() -> None:
    """A test that needs a browser uses the fixture `browser_ready` (it fails in the CI if it is
    missing)."""
    offenders = [
        str(p.relative_to(ROOT))
        for p in TESTS.rglob("test_*.py")
        if "skipif(not " + "_node_playwright()" in p.read_text(encoding="utf-8")
    ]
    assert offenders == [], f"use the fixture browser_ready, not skipif: {offenders}"


def test_ci_installs_a_pinned_playwright_and_requires_the_browser() -> None:
    jobs = [j for j in _jobs().values() if "playwright" in _job_text(j)]
    assert len(jobs) == 1, "a CI job installs Playwright"
    job = jobs[0]
    text = _job_text(job)
    assert 'npm install -g "playwright@${PLAYWRIGHT_VERSION}"' in text
    assert "playwright install --with-deps chromium" in text
    assert job.get("env", {}).get(REQUIRE) == "1"
    # The tests point XDG_CACHE_HOME to a simulated computer; without a fixed place, Playwright
    # searches for Chromium there and does not find it (CI of 17fb42c). Set in a step (GITHUB_ENV):
    # the `env` of the job does not accept the context `runner`.
    assert 'PLAYWRIGHT_BROWSERS_PATH=$RUNNER_TEMP/pw-browsers" >> "$GITHUB_ENV"' in text
    assert "tests/integration/" in text and "tests/e2e/test_panel_browser.py" in text


def test_env_outside_steps_uses_only_allowed_contexts() -> None:
    """The `env` of the workflow and of the job do not accept `runner.*`: GitHub refuses the file.

    This occurred in the CI of 1aff39b: no job ran.
    """
    workflow = yaml.safe_load(CI.read_text(encoding="utf-8"))
    envs = [workflow.get("env", {})] + [j.get("env", {}) for j in _jobs().values()]
    bad = [f"{k}: {v}" for env in envs for k, v in env.items() if "runner." in str(v)]
    assert bad == [], f"context `runner` out of a step: {bad}"


def test_the_playwright_version_is_pinned_exactly() -> None:
    version = yaml.safe_load(CI.read_text(encoding="utf-8"))["env"].get("PLAYWRIGHT_VERSION")
    assert version and re.fullmatch(r"\d+\.\d+\.\d+", str(version))


def test_every_job_runs_on_a_fixed_system_version() -> None:
    """`ubuntu-latest` changes by itself: it became 26.04 and apt did not find ffmpeg (CI of
    4650e1a)."""
    loose = []
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for name, job in (yaml.safe_load(wf.read_text(encoding="utf-8")).get("jobs") or {}).items():
            image = str(job.get("runs-on", ""))
            if image.endswith("-latest"):
                loose.append(f"{wf.name}:{name} ({image})")
    assert loose == [], f"pin the version of the system (example: ubuntu-24.04): {loose}"


def test_the_binary_is_built_with_the_stable_python() -> None:
    """D28: the binary (and the future AppImage) comes from Python 3.13, the most mature version."""
    steps = _jobs()["build-binary"]["steps"]
    versions = [s["with"]["python-version"] for s in steps if "python-version" in s.get("with", {})]
    assert versions == ["3.13"]
