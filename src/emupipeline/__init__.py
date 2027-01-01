"""EmuPipeline v5 — modular pipeline to organize emulation libraries."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

# The version is only in pyproject.toml. The binary (PyInstaller) has the metadata with
# --copy-metadata emupipeline; without them, the value below is used.
try:
    __version__ = version("emupipeline")
except PackageNotFoundError:  # pragma: no cover — only outside an installation
    __version__ = "0+unknown"

__author__ = "EmuPipeline Contributors"
__license__ = "MIT"

__all__ = ["__version__"]
