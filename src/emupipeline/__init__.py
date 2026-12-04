"""EmuPipeline v5 — Pipeline modular para organização de bibliotecas de emulação."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

# A versão existe só no pyproject.toml. O binário (PyInstaller) leva os metadados
# com --copy-metadata emupipeline; sem eles, cai no valor abaixo.
try:
    __version__ = version("emupipeline")
except PackageNotFoundError:  # pragma: no cover — só fora de uma instalação
    __version__ = "0+unknown"

__author__ = "EmuPipeline Contributors"
__license__ = "MIT"

__all__ = ["__version__"]
