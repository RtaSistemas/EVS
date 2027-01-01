"""The version is in one place only: pyproject.toml."""

from __future__ import annotations

import os
import sys
import tomllib
from pathlib import Path

import pytest

import emupipeline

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
    """In a build of a tag (CI), the tag is v + version."""
    ref = os.environ.get("GITHUB_REF", "")
    if not ref.startswith("refs/tags/v"):
        pytest.skip("not a tag build")
    assert ref.removeprefix("refs/tags/") == f"v{_pyproject_version()}"
