"""Tests for emupipeline.tools.prefix."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from emupipeline.tools import locate
from emupipeline.tools import prefix as pf
from emupipeline.tools.locate import SYSTEM_BIN, SYSTEM_ROOT

if TYPE_CHECKING:
    from pathlib import Path


def _osr(tmp_path: Path, text: str) -> pf.OsInfo:
    p = tmp_path / "os-release"
    p.write_text(text, encoding="utf-8")
    return pf.os_info(p)


class TestOsInfo:
    @pytest.mark.parametrize(
        ("text", "family"),
        [
            ('ID=bazzite\nID_LIKE="fedora"\nPRETTY_NAME="Bazzite"\n', "fedora"),
            ("ID=steamos\nID_LIKE=arch\n", "steamos"),
            ("ID=ubuntu\nID_LIKE=debian\n", "debian"),
            ('ID=pop\nID_LIKE="ubuntu debian"\n', "debian"),
            ("ID=cachyos\nID_LIKE=arch\n", "arch"),
            ("ID=void\n", "other"),
        ],
    )
    def test_family(self, tmp_path: Path, text: str, family: str) -> None:
        assert _osr(tmp_path, text).family == family

    def test_missing_file(self, tmp_path: Path) -> None:
        info = pf.os_info(tmp_path / "missing")
        assert info.id == "linux" and info.family == "other"


class TestPrefix:
    def test_default_kind(self, tmp_path: Path) -> None:
        assert pf.default_kind(_osr(tmp_path, "ID=steamos\n")) == "user"
        assert pf.default_kind(_osr(tmp_path, "ID=bazzite\n")) == "system"

    def test_resolve(self, tmp_path: Path) -> None:
        steam = _osr(tmp_path, "ID=steamos\n")
        assert pf.resolve_prefix("auto", steam).kind == "user"
        system = pf.resolve_prefix("system")
        assert (system.root, system.bin_dir) == (locate.SYSTEM_ROOT, locate.SYSTEM_BIN)
        # The real ones (the conftest replaces them with temporary folders).
        assert f"{SYSTEM_ROOT} {SYSTEM_BIN}" == "/opt/emupipeline/tools /usr/local/bin"
        with pytest.raises(ValueError, match="destination"):
            pf.resolve_prefix("elsewhere")

    def test_needs_root(self, tmp_path: Path) -> None:
        free = pf.Prefix("custom", tmp_path / "a" / "tools", tmp_path / "bin")
        assert free.needs_root is False
        assert free.to_dict()["needs_root"] is False

    def test_writable_walks_up_to_existing_parent(self, tmp_path: Path) -> None:
        assert pf._writable(tmp_path / "x" / "y" / "z") is True

    def test_bin_dir_in_path(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PATH", f"/usr/bin:{tmp_path}")
        assert pf.bin_dir_in_path(tmp_path) is True
        assert pf.bin_dir_in_path(tmp_path / "other") is False
