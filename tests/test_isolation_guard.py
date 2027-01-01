"""
The test suite does not read or write the folders of the real configuration (WO-001 T6).

Runs the full suite in a subprocess, from a folder that has a "real" config.yaml, and with a "real"
settings database (WO-006), the two with their folders in a sentinel. At the end, the sentinel must
be empty and the database must be the same.

The root of the repository also gets this config.yaml, but only when there is none there (as in the
CI). We never replace the config.yaml of a developer.
"""

from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INNER = "EMUPIPELINE_ISOLATION_GUARD_INNER"

_REAL_CONFIG = """\
global:
  base_dir: "{base}"
paths:
  dat_file: "dats/test.dat"
  input_roms: "roms"
  input_imgs: "images"
  output_roms: "out/roms"
  output_imgs: "out/images"
  output_xml: "out/gamelist.xml"
  output_dats: "out/dats"
  output_reports: "out/reports"
  output_logs: "out/logs"
"""


def _parts() -> list[list[str]]:
    """
    The same set as the test job of the CI, in parts that do not depend on each other.

    The integration (real tools: ImageMagick, upscayl, ffmpeg…) runs in its own job.
    """
    tests = ROOT / "tests"
    files = sorted(str(p) for p in (tests / "unit").rglob("test_*.py"))
    e2e = tests / "e2e"
    browser = str(e2e / "test_panel_browser.py")  # the slowest one: in two halves, and first
    slow = "events_closed or wcag"
    parts = [[browser, "-k", slow], [browser, "-k", f"not ({slow})"]]
    parts += [files[i::3] for i in range(3)]
    parts += [[str(p)] for p in sorted(e2e.glob("test_*.py")) if str(p) != browser]
    parts.append([str(tests / "conventions")])
    return parts


def _pytest(part: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", *part, "-q", "-p", "no:cacheprovider", "-o", "addopts="],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
    )


def test_the_parts_cover_every_test_file() -> None:
    """The division of the suite must not leave a file out."""
    covered = {Path(f) for part in _parts() for f in part if f.endswith(".py")}
    for folder in ("unit", "e2e"):
        missing = set((ROOT / "tests" / folder).rglob("test_*.py")) - covered
        assert not missing


@pytest.mark.slow
def test_suite_never_touches_the_real_config_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.environ.get(INNER):
        pytest.skip("internal run of the guard")

    sentinel = tmp_path / "sentinel"
    sentinel.mkdir()
    fake_cwd = tmp_path / "cwd"
    fake_cwd.mkdir()
    config_text = _REAL_CONFIG.format(base=sentinel)
    (fake_cwd / "config.yaml").write_text(config_text, encoding="utf-8")

    repo_config = ROOT / "config.yaml"
    wrote_repo_config = not repo_config.exists()
    if wrote_repo_config:
        repo_config.write_text(config_text, encoding="utf-8")

    # The "real" settings database (EVS-WO-006), with the same sentinel folders.
    import yaml

    from emupipeline.core import settings

    real_db = tmp_path / "xdg" / "emupipeline" / "settings.db"
    monkeypatch.setenv("EMUPIPELINE_SETTINGS", str(real_db))
    settings.save({**yaml.safe_load(config_text), "schema_version": 4}, source="real computer")
    db_before = real_db.read_bytes()

    env = {k: v for k, v in os.environ.items() if not k.startswith("EMUPIPELINE_")}
    env["XDG_CONFIG_HOME"] = str(tmp_path / "xdg")
    env[INNER] = "1"
    try:
        # In parts at the same time: one after the other needed 3 and a half minutes.
        with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
            results = list(pool.map(lambda part: _pytest(part, fake_cwd, env), _parts()))
    finally:
        if wrote_repo_config:
            repo_config.unlink(missing_ok=True)

    failed = [r.stdout[-3000:] + r.stderr[-2000:] for r in results if r.returncode]
    assert not failed, "\n".join(failed)
    touched = sorted(str(p.relative_to(sentinel)) for p in sentinel.rglob("*"))
    assert touched == [], f"the test suite wrote to the folders of the real config: {touched}"
    assert real_db.read_bytes() == db_before, (
        "the test suite changed the real configuration database"
    )


def test_the_system_tools_folder_is_not_the_real_one() -> None:
    """As root, a test would overwrite the record of the tools in /opt."""
    from emupipeline.tools import locate
    from emupipeline.tools.prefix import resolve_prefix

    prefix = resolve_prefix("system")
    for folder in (prefix.root, prefix.bin_dir, *locate.managed_roots()):
        assert not folder.is_relative_to("/opt") and not folder.is_relative_to("/usr"), folder
