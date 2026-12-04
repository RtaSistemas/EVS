"""
Uma ferramenta por função e uma implementação por função (EVS-WO-003, D13/D14).

Cada teste lê o código com `ast` e falha apontando arquivo e linha. Para mudar
uma regra daqui, mude primeiro a decisão em docs/DECISIONS.md.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "emupipeline"


def _py(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*.py") if "__pycache__" not in p.parts)


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT))


def _attr_calls(module: str, names: set[str], *, allowed: set[str]) -> list[str]:
    """Chamadas `module.name(...)` fora dos arquivos permitidos."""
    bad = []
    for path in _py(SRC):
        rel = _rel(path)
        if rel in allowed:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == module
                and node.func.attr in names
            ):
                bad.append(f"{rel}:{node.lineno} {module}.{node.func.attr}")
    return bad


def test_file_hashes_only_in_core_hashing() -> None:
    bad = _attr_calls(
        "hashlib",
        {"sha256", "sha1", "md5", "sha512", "new", "file_digest"},
        allowed={"src/emupipeline/core/hashing.py"},
    )
    assert not bad, f"Use emupipeline.core.hashing (D14): {bad}"


def test_external_programs_only_through_core_exec() -> None:
    bad = _attr_calls(
        "subprocess",
        {"run", "Popen", "call", "check_call", "check_output"},
        allowed={"src/emupipeline/core/exec.py"},
    )
    assert not bad, f"Use emupipeline.core.exec (D14): {bad}"


def test_which_only_in_tools_locate() -> None:
    bad = _attr_calls("shutil", {"which"}, allowed={"src/emupipeline/tools/locate.py"})
    assert not bad, f"Use tools.locate.binary_path (D14): {bad}"


def test_human_size_only_in_core_progress() -> None:
    pattern = re.compile(r"^_?human(_size)?$|^_fmt_size$")
    bad = []
    for path in _py(SRC):
        if _rel(path) == "src/emupipeline/core/progress.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.FunctionDef) and pattern.match(node.name):
                bad.append(f"{_rel(path)}:{node.lineno} def {node.name}")
    assert not bad, f"Use core.progress.human_size (D14): {bad}"


# O único "except ImportError" aceito: avisar que o extra [web] não está instalado.
# Não é fallback: o comando para com a instrução de instalação.
ALLOW_IMPORT_ERROR = {"src/emupipeline/cli.py"}


def test_no_optional_fallbacks() -> None:
    bad = []
    for path in _py(SRC):
        rel = _rel(path)
        if rel in ALLOW_IMPORT_ERROR:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ExceptHandler) and node.type is not None:
                names = [
                    n.id
                    for n in ast.walk(node.type)
                    if isinstance(n, ast.Name) and n.id in ("ImportError", "ModuleNotFoundError")
                ]
                if names:
                    bad.append(f"{rel}:{node.lineno} except {names[0]}")
    assert not bad, f"Sem caminho alternativo quando falta uma dependência (D13): {bad}"


def test_open_folder_uses_only_xdg_open() -> None:
    bad = []
    for path in _py(SRC):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.List) and node.elts:
                first = node.elts[0]
                if isinstance(first, ast.Constant) and first.value == "open":
                    bad.append(f"{_rel(path)}:{node.lineno}")
    assert not bad, f"macOS está fora do escopo; só xdg-open (D13): {bad}"


def test_no_pillow_anywhere() -> None:
    """ImageMagick é o único motor de imagem (D13); nem os testes usam Pillow."""
    bad = []
    for folder in (SRC, ROOT / "tests"):
        for path in _py(folder):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                if any(n == "PIL" or n.startswith("PIL.") for n in names):
                    bad.append(f"{_rel(path)}:{node.lineno}")
    assert not bad, f"Use emupipeline.core.imaging (ImageMagick): {bad}"


def test_magick_only_in_core_imaging() -> None:
    bad = []
    for path in _py(SRC):
        rel = _rel(path)
        if rel == "src/emupipeline/core/imaging.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "magick"
                and getattr(node.func, "id", getattr(node.func, "attr", ""))
                in ("binary_path", "binary_or_name")
            ):
                bad.append(f"{rel}:{node.lineno}")
    assert not bad, f"Chame o ImageMagick só por core.imaging (D14): {bad}"


# Varreduras recursivas que não são de pastas do usuário (EVS-WO-004 T0).
ALLOW_RECURSIVE_WALK = {
    "src/emupipeline/core/paths.py": "o varredor único",
    "src/emupipeline/tools/installer.py": "pasta temporária do próprio instalador",
    "src/emupipeline/core/transaction.py": "pasta de preparo da própria transação",
    "src/emupipeline/catalog/scanner.py": "os.walk com poda própria (pula ocultas e ignoradas)",
}


def test_recursive_walk_only_in_core_paths() -> None:
    """Pasta do usuário se percorre só por core.paths.walk_files (pula pastas ocultas)."""
    bad = []
    for path in _py(SRC):
        if _rel(path) in ALLOW_RECURSIVE_WALK:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            is_walk = node.func.attr == "walk" and getattr(node.func.value, "id", "") == "os"
            if node.func.attr == "rglob" or is_walk:
                bad.append(f"{_rel(path)}:{node.lineno}")
    assert not bad, f"Use core.paths.walk_files (D14, WO-004): {bad}"
