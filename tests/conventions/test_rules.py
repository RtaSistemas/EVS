"""
The rules of CLAUDE.md, checked in the code (EVS-WO-001, T7).

Each test reads the source with `ast` (not regex) and fails with the file and the line. A rule
without a test is lost with time.

The exceptions are in the lists `ALLOW_*` below, each one with its reason.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "emupipeline"
STEPS = SRC / "steps"
TESTS = ROOT / "tests"


def _py(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*.py") if "__pycache__" not in p.parts)


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT))


def _call_name(node: ast.Call) -> str:
    """'print', 'os.remove', '.unlink' (method), 'shutil.rmtree'…"""
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        if isinstance(f.value, ast.Name) and f.value.id in ("os", "shutil"):
            return f"{f.value.id}.{f.attr}"
        return f".{f.attr}"
    return ""


def _functions(tree: ast.AST) -> dict[ast.AST, str]:
    """Node → name of the function that contains it (for messages and lists of exceptions)."""
    owner: dict[ast.AST, str] = {}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for node in ast.walk(fn):
                owner.setdefault(node, fn.name)
    return owner


# ---------------------------------------------------------------------------
# 1. No print() outside the cli.py files
# ---------------------------------------------------------------------------


def test_no_print_outside_cli() -> None:
    bad = []
    for folder in ("core", "steps", "catalog", "tools", "web"):
        for path in _py(SRC / folder):
            if path.name == "cli.py":
                continue
            for node in ast.walk(_tree(path)):
                if isinstance(node, ast.Call) and _call_name(node) == "print":
                    bad.append(f"{_rel(path)}:{node.lineno}")
    assert not bad, f"print() out of cli.py (use self.logger or return text): {bad}"


# ---------------------------------------------------------------------------
# 2. Files of the user are discarded only through the trash
# ---------------------------------------------------------------------------

DELETE_CALLS = {".unlink", ".rmdir", "shutil.rmtree", "os.remove", "os.unlink", "os.rmdir"}

# Modules that can delete: the trash itself, the transactions, and the installer (which only changes
# the folder of the tools that it made).
ALLOW_DELETE_MODULES = {
    "src/emupipeline/core/trash.py": "the trash is the only module that discards files",
    "src/emupipeline/core/transaction.py": "temporary files and staging of the program",
    "src/emupipeline/tools/installer.py": "only the folder of the managed tools",
}

# (file, function) → reason. All of these delete only files that the program made.
ALLOW_DELETE = {
    ("src/emupipeline/core/processor.py", "run_subprocess"): "partial output of the tool",
    ("src/emupipeline/steps/step_compress.py", "run"): ".emupipeline-partial-<game> of the step",
    ("src/emupipeline/steps/step_organize.py", "_place"): "temporary file .tmp-* of the step",
    ("src/emupipeline/steps/step_upscale.py", "_neural"): "temporary file .raw of the step",
    ("src/emupipeline/tools/sources.py", "download_file"): "the .part of the download",
    ("src/emupipeline/web/preview.py", "_prune"): "files of the preview cache",
    ("src/emupipeline/web/preview.py", "make_preview"): (
        '"before" of the cache (without its pair)'
    ),
    ("src/emupipeline/web/preview.py", "render_into_cache"): "temporary file of the cache",
    ("src/emupipeline/web/triage_view.py", "_prune"): "thumbnails of the cache (.cache/thumbs)",
}


def _delete_calls() -> list[tuple[str, str, int, str]]:
    found = []
    for path in _py(SRC):
        tree = _tree(path)
        owner = _functions(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_name(node) in DELETE_CALLS:
                found.append(
                    (_rel(path), owner.get(node, "<module>"), node.lineno, _call_name(node))
                )
    return found


def test_user_files_are_discarded_only_through_trash() -> None:
    bad = [
        f"{f}:{line} {name} em {fn}()"
        for f, fn, line, name in _delete_calls()
        if f not in ALLOW_DELETE_MODULES and (f, fn) not in ALLOW_DELETE
    ]
    assert not bad, (
        "Delete a file of the user only with self.discard() (core/trash.py). If the file is "
        f"from the program, put it in ALLOW_DELETE with the reason: {bad}"
    )


def test_delete_allow_list_has_no_stale_entries() -> None:
    used = {(f, fn) for f, fn, _, _ in _delete_calls()}
    stale = sorted(set(ALLOW_DELETE) - used)
    assert not stale, f"Entries that delete nothing now (remove them from the list): {stale}"


def test_atomic_write_over_user_files_passes_discard_existing() -> None:
    """In steps/, a replacement of an existing file goes through the trash (T2)."""
    allowed = {
        ("step_organize.py", "_flush_sidecars"): "record of the step",
        ("step_dat_split.py", "_write_manifest"): "manifest of the step",
    }
    bad = []
    for path in _py(STEPS):
        tree = _tree(path)
        owner = _functions(tree)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and _call_name(node) in ("atomic_write",)):
                continue
            if any(k.arg == "discard_existing" for k in node.keywords):
                continue
            if (path.name, owner.get(node, "")) not in allowed:
                bad.append(f"{_rel(path)}:{node.lineno}")
    assert not bad, f"atomic_write without discard_existing: {bad}"


# ---------------------------------------------------------------------------
# 3. External programs only through tools.locate
# ---------------------------------------------------------------------------


def test_external_programs_only_through_locate() -> None:
    from emupipeline.tools.manifest import TOOLS

    binaries = {n for spec in TOOLS for b in spec.binaries for n in (b.name, *b.aliases)}
    assert "ffmpeg" in binaries  # the test must see the names
    bad = []
    for path in _py(STEPS):
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Call) and _call_name(node) in ("shutil.which", ".which"):
                bad.append(f"{_rel(path)}:{node.lineno} shutil.which")
            if isinstance(node, ast.List) and node.elts:
                first = node.elts[0]
                if isinstance(first, ast.Constant) and first.value in binaries:
                    bad.append(
                        f"{_rel(path)}:{node.lineno} the command starts with {first.value!r}"
                    )
    assert not bad, f"Use tools.locate.binary_path/binary_or_name: {bad}"


# ---------------------------------------------------------------------------
# 4. No `cfg` imported at the level of the module
# ---------------------------------------------------------------------------


def test_no_module_level_cfg_import() -> None:
    bad = []
    for path in _py(SRC):
        if path.name == "cli.py":
            continue
        for node in _tree(path).body:
            if (
                isinstance(node, ast.ImportFrom)
                and node.module == "emupipeline.core.config"
                and any(a.name == "cfg" for a in node.names)
            ):
                bad.append(f"{_rel(path)}:{node.lineno}")
    assert not bad, (
        f"Import cfg in the function (at the module level, the import reads the config): {bad}"
    )


# ---------------------------------------------------------------------------
# 5 and 6. Destructive steps: guard of the mode before I/O, and tests in the 3 modes
# ---------------------------------------------------------------------------

IO_CALLS = {
    ".mkdir",
    ".write_text",
    ".write_bytes",
    ".discard",
    ".unlink",
    ".symlink_to",
    "shutil.copy2",
    "shutil.move",
    ".replace",
    "atomic_write",
}


def _destructive_steps() -> list[tuple[type, Path]]:
    import inspect

    from emupipeline.core.registry import autodiscover, get_all_steps

    autodiscover()
    out = []
    for cls in get_all_steps().values():
        if getattr(cls.meta, "destructive", False):
            out.append((cls, Path(inspect.getfile(cls))))
    return sorted(out, key=lambda x: x[1].name)


def _mentions_mode(node: ast.AST) -> bool:
    return any(
        isinstance(n, ast.Attribute) and n.attr in ("_mode", "dry_run", "audit_mode")
        for n in ast.walk(node)
    )


def _io_guarded_inside(stmt: ast.stmt) -> bool:
    """True if each I/O call in `stmt` is in an `if` that reads the mode."""

    def visit(node: ast.AST, guarded: bool) -> bool:
        if isinstance(node, ast.Call) and _call_name(node) in IO_CALLS and not guarded:
            return False
        inner = guarded or (isinstance(node, ast.If) and _mentions_mode(node.test))
        return all(visit(child, inner) for child in ast.iter_child_nodes(node))

    return visit(stmt, False)


def test_destructive_steps_are_marked() -> None:
    ids = {cls.meta.id for cls, _ in _destructive_steps()}
    must = {
        "upscale_images",
        "image_presets",
        "image_normalize",
        "compress_roms",
        "optimize_videos",
        "convert_webp",
        "organize_images",
    }
    assert must <= ids, f"Steps that delete/write without destructive=True: {must - ids}"


@pytest.mark.parametrize("cls_path", _destructive_steps(), ids=lambda x: x[0].meta.id)
def test_mode_guard_before_io(cls_path: tuple[type, Path]) -> None:
    cls, path = cls_path
    for node in ast.walk(_tree(path)):
        if not (isinstance(node, ast.FunctionDef) and node.name == "process_file"):
            continue
        guard = next(
            (i for i, st in enumerate(node.body) if isinstance(st, ast.If) and _mentions_mode(st)),
            None,
        )
        first_io = next(
            (
                i
                for i, st in enumerate(node.body)
                for n in ast.walk(st)
                if isinstance(n, ast.Call) and _call_name(n) in IO_CALLS
            ),
            None,
        )
        if first_io is None:
            continue
        if _io_guarded_inside(node.body[first_io]):
            continue
        assert guard is not None and guard < first_io, (
            f"{_rel(path)}:{node.body[first_io].lineno}: I/O before the `if self._mode …` in "
            f"{cls.__name__}.process_file"
        )


@pytest.mark.parametrize("cls_path", _destructive_steps(), ids=lambda x: x[0].meta.id)
def test_destructive_step_tested_in_three_modes(cls_path: tuple[type, Path]) -> None:
    cls, path = cls_path
    test_file = TESTS / "unit" / "test_steps" / path.name.replace("step_", "test_", 1)
    assert test_file.exists(), f"{_rel(test_file)} is missing for {cls.meta.id}"
    text = test_file.read_text(encoding="utf-8")
    for mode in ("ExecutionMode.DRY_RUN", "ExecutionMode.AUDIT"):
        assert mode in text, f"{_rel(test_file)} does not test {mode} ({cls.meta.id})"


# ---------------------------------------------------------------------------
# 7. Statistics only with update_stat()
# ---------------------------------------------------------------------------


def test_stats_only_through_update_stat() -> None:
    bad = []
    for path in _py(STEPS):
        for node in ast.walk(_tree(path)):
            targets: list[ast.AST] = []
            if isinstance(node, ast.Assign):
                targets = list(node.targets)
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
                targets = [node.target]
            for t in targets:
                base = t.value if isinstance(t, ast.Subscript) else t
                if isinstance(base, ast.Attribute) and base.attr == "_stats":
                    bad.append(f"{_rel(path)}:{node.lineno}")
    assert not bad, f"Use self.update_stat() (thread-safe): {bad}"


# ---------------------------------------------------------------------------
# 8. Suppressions with a reason
# ---------------------------------------------------------------------------

_SUPPRESSION = re.compile(r"#\s*(noqa\b|type:\s*ignore\b|pragma:\s*no mutate\b)")
_REASON = re.compile(r"(—| - )\s*\S")


def test_suppressions_have_a_reason() -> None:
    bad = []
    for path in _py(SRC) + _py(TESTS):
        text = path.read_text(encoding="utf-8")
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type != tokenize.COMMENT or not _SUPPRESSION.search(tok.string):
                continue
            tail = tok.string[_SUPPRESSION.search(tok.string).end() :]  # type: ignore[union-attr]  # — the search above is not None
            if not _REASON.search(tail):
                bad.append(f"{_rel(path)}:{tok.start[0]}: {tok.string.strip()}")
    assert not bad, "Each suppression needs a reason: `# noqa: X — reason`:\n" + "\n".join(bad)


# ---------------------------------------------------------------------------
# 9. No pickle (T10: a load of a pickle runs code)
# ---------------------------------------------------------------------------


def test_no_pickle_in_the_package() -> None:
    bad = []
    for path in _py(SRC):
        for node in ast.walk(_tree(path)):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            if any(n.split(".")[0] in ("pickle", "cPickle", "dill", "shelve") for n in names):
                bad.append(f"{_rel(path)}:{node.lineno}")
    assert not bad, f"pickle is not permitted (use JSON or SQLite): {bad}"


# ---------------------------------------------------------------------------
# --reverify: the text tells only what the code does
# ---------------------------------------------------------------------------

REVERIFY_STEPS = {"src/emupipeline/steps/step_compress.py": ("compress roms", "compress")}


def test_reverify_texts_name_only_the_steps_that_read_it() -> None:
    """The readers of `reverify_requested()` and the promise of the text must be the same set."""
    readers = {
        _rel(p)
        for p in _py(SRC)
        if p.name != "context.py" and "reverify_requested(" in p.read_text(encoding="utf-8")
    }
    assert readers == set(REVERIFY_STEPS), f"change REVERIFY_STEPS and the texts: {readers}"

    texts = {
        "cli.py (--help)": _text_after(SRC / "cli.py", '"--reverify"', 4),
        "index.html (panel)": _text_after(SRC / "web/ui/index.html", 'id="opt-reverify"', 0, -2),
        "guide (command line)": _text_after(ROOT / "docs/command-line.md", "| `--reverify`", 0),
        "guide (panel)": _text_after(ROOT / "docs/control-center.md", "--reverify", 0),
    }
    for where, text in texts.items():
        assert "WebP" not in text, f"{where}: WebP does not read --reverify"
        for names in REVERIFY_STEPS.values():
            assert any(n in text.lower() for n in names), (
                f"{where}: tell that it applies to {names}"
            )


def _text_after(path: Path, marker: str, lines: int, before: int = 0) -> str:
    rows = path.read_text(encoding="utf-8").splitlines()
    at = next(i for i, row in enumerate(rows) if marker in row)
    return "\n".join(rows[max(0, at + before) : at + lines + 1])


# ---------------------------------------------------------------------------
# One language: English (D41)
# ---------------------------------------------------------------------------

# Words that are frequent in Portuguese and are not English words. Names in snake_case (an old
# name in a migration) do not match: "_" is part of the word.
PORTUGUESE = re.compile(
    r"(?<![\w.@/-])("
    r"não|nao|para|com|uma|umas|das|pelo|pela|pelos|pelas|são|está|estão|já|só|também|até|"
    r"então|porque|quando|onde|qual|quais|cada|todo|toda|todos|todas|outro|outra|mesmo|mesma|"
    r"sem|sobre|entre|depois|antes|agora|ainda|nunca|sempre|aqui|isso|isto|esse|essa|este|esta|"
    r"ele|ela|eles|elas|seu|sua|seus|suas|foi|ser|tem|têm|deve|pode|fica|ficam|vai|vão|faz|"
    r"arquivo|arquivos|pasta|pastas|imagem|imagens|vídeo|vídeos|jogo|jogos|caminho|erro|erros|"
    r"aviso|motivo|nome|nomes|tamanho|teste|testes|configuração|execução|versão|saída|entrada|"
    r"antigo|antiga|novo|nova|velho|velha|vazio|vazia|igual|iguais|falta|faltam|linha|linhas|"
    r"comando|programa|painel|disco|conteúdo|lê|grava|roda|apaga|mostra|confere|devolve|"
    r"usuario|conteudo|escolha|registro|leitura|gravado|etapa|etapas|vale|saiu|sobra|metade|certo|"
    r"errado|nenhum|nenhuma|dentro|fora|lugar|segundo|primeiro|imita|ferramenta|ferramentas"
    r")(?![\w-])|[ãõ]",
    re.IGNORECASE,
)


# Data, not text: names that exist outside the project.
NOT_TEXT: dict[str, set[str] | None] = {
    "src/emupipeline/web/triage_view.py": {"arquivo", "motivo"},  # CSV columns before 5.2
    "tests/unit/test_web_triage_view.py": {"arquivo", "motivo"},  # the same columns
    "tests/conventions/test_rules.py": None,  # the list of words itself
}


def _project_texts() -> list[Path]:
    folders = ("docs", "src", "tests", "scripts", ".github")
    kinds = {".md", ".py", ".js", ".html", ".css", ".xml", ".yml", ".sh"}
    inside = [p for name in folders for p in (ROOT / name).rglob("*") if p.suffix in kinds]
    names = ("pyproject.toml", ".pre-commit-config.yaml", ".editorconfig", ".gitignore")
    return [*ROOT.glob("*.md"), *(ROOT / name for name in names), *sorted(inside)]


def test_the_project_is_in_english() -> None:
    """All the text of the project is in English, with no exception (D41)."""
    found = [
        f"{_rel(path)}:{number}: {match.group()}"
        for path in _project_texts()
        if (data := NOT_TEXT.get(_rel(path), set())) is not None
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        for match in PORTUGUESE.finditer(line)
        if match.group() not in data
    ]
    assert not found, "\n".join(found[:50])


# Records: they name what was valid at their time.
RECORDS = ("DECISIONS.md", "EVIDENCE.md")


def test_scripts_and_guides_name_steps_that_exist() -> None:
    """`--step NAME` in the scripts of the CI, README, and guides: a removed step breaks the binary
    test."""
    from emupipeline.core.registry import autodiscover, get_all_steps

    autodiscover()
    known = set(get_all_steps())
    files = [
        ROOT / "README.md",
        *(p for p in sorted((ROOT / "docs").glob("*.md")) if p.name not in RECORDS),
        *sorted((ROOT / ".github").rglob("*.*")),
    ]
    named = {
        (path.name, step)
        for path in files
        for step in re.findall(r"--step[ =]([a-z0-9_]+)", path.read_text(encoding="utf-8"))
    }
    assert named
    assert not {(name, step) for name, step in named if step not in known}


def test_no_step_is_called_by_a_number() -> None:
    """A step has a name (D39): the number did not tell the sequence, and its meaning changed."""
    files = [
        *_py(SRC),
        *(SRC / "web/ui").glob("*.js"),
        SRC / "web/ui/index.html",
        ROOT / "README.md",
        ROOT / "CLAUDE.md",
        *(p for p in (ROOT / "docs").glob("*.md") if p.name not in RECORDS),
    ]
    found = [
        f"{_rel(path)}: {match}"
        for path in files
        for match in re.findall(r"(?i)\bsteps? \d+", path.read_text(encoding="utf-8"))
    ]
    assert not found, found
