"""A versão existe num lugar só: pyproject.toml."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

import emupipeline

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover — Python 3.10
    tomllib = pytest.importorskip("tomli")

ROOT = Path(__file__).resolve().parents[2]


def _pyproject_version() -> str:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def test_package_version_matches_pyproject() -> None:
    assert emupipeline.__version__ == _pyproject_version()


def test_cli_version_flag(capsys: pytest.CaptureFixture[str], monkeypatch) -> None:
    from emupipeline import cli

    monkeypatch.setattr(sys, "argv", ["emupipeline", "--version"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"emupipeline {_pyproject_version()}"


def test_tag_matches_version() -> None:
    """Num build de tag (CI), a tag é v + versão."""
    ref = os.environ.get("GITHUB_REF", "")
    if not ref.startswith("refs/tags/v"):
        pytest.skip("não é build de tag")
    assert ref.removeprefix("refs/tags/") == f"v{_pyproject_version()}"
