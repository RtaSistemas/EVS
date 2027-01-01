# How to contribute to EmuPipeline

This guide tells how to develop the project. All the text of the project is in English, in the style
of ASD-STE100: the code, the comments, the tests, the screen, the documents, and the commits (D41).

## Contents

1. [Set up the environment](#1-set-up-the-environment)
2. [Structure of the project](#2-structure-of-the-project)
3. [Workflow](#3-workflow)
4. [Code rules](#4-code-rules)
5. [Write tests](#5-write-tests)
6. [Add a new step](#6-add-a-new-step)
7. [Add an external plugin](#7-add-an-external-plugin)
8. [Commit and pull request](#8-commit-and-pull-request)
9. [Versions](#9-versions)

---

## 1. Set up the environment

```bash
# Clone the repository
git clone https://github.com/rtasistemas/evs.git
cd evs

# Make a virtual environment (Python 3.11 or newer)
python3 -m venv .venv
source .venv/bin/activate

# Install the package in editable mode with all the development dependencies
pip install -e ".[dev]"

# Install the pre-commit hooks
pre-commit install
pre-commit install --hook-type commit-msg

# Make sure that all operates
pytest tests/unit/ -v
emupipeline --help
```

---

## 2. Structure of the project

The tree with a comment for each file is in [CLAUDE.md](CLAUDE.md#architecture). A summary with a
diagram is in [docs/developers.md](docs/developers.md#structure).

### Names

| Item | Rule | Example |
|---|---|---|
| File of a step | `step_{name}.py` | `step_convert.py` |
| Class of a step | PascalCase, and a word for its function | `WebPConverter` |
| ID in the register | snake_case | `"convert_webp"` |
| Unit test | `test_{module}.py` | `test_convert.py` |

---

## 3. Workflow

```
main (protected) ← pull request ← feature/my-step ← your computer
```

1. Make a branch from `main`:

```bash
git switch main && git pull
git switch -c feature/my-step
```

2. Write the test first. Run it and see it fail before you write the code (D15).

3. Make sure that the hooks and the tests pass before the commit:

```bash
pre-commit run --all-files
pytest tests/unit/ --cov=src/emupipeline
```

4. Open a pull request to `main`. Only the owner merges it (D26).

---

## 4. Code rules

### Type hints are mandatory

All the public and private methods have full type hints:

```python
# ✅ Correct
def process_file(self, file_path: Path) -> str:
    ...

# ❌ Incorrect
def process_file(self, file_path):
    ...
```

### Docstrings

Modules, public classes, and public methods have a docstring:

```python
def search(self, filename: str, fuzzy_threshold: float = 0.80) -> tuple[GameInfo | None, str | None]:
    """
    Search in 3 layers: exact_rom → exact_title → fuzzy.

    Args:
        filename: Name of the file (with or without its extension).
        fuzzy_threshold: Threshold of the similarity (0.0–1.0).

    Returns:
        Tuple (GameInfo, match_type), or (None, None) if nothing is found.
    """
```

### No direct print

In the steps and in the core, use `self.logger`, not `print()`:

```python
# ✅
self.logger.info(f"Work on {file_path.name}")

# ❌
print(f"Work on {file_path.name}")
```

Exception: `cli.py` can use `print()` for the output to the user.

### Destructive operations

Each method that deletes or replaces files must:

1. Use `atomic_write` or `StagingTransaction`
2. Check the output before it discards the original
3. Obey the `ExecutionMode`

```python
from emupipeline.core.transaction import atomic_write

def process_file(self, path: Path) -> str:
    if self._mode == ExecutionMode.DRY_RUN:
        self.logger.info(f"[DRY] Would convert: {path.name}")
        return "dry_run"

    dest = path.with_suffix(".webp")
    with atomic_write(dest) as tmp:
        # ... write to tmp ...
    return "converted"
```

---

## 5. Write tests

### Basic rules

- **One test file for each module**: `test_convert.py` → `step_convert.py`
- **One test class for each behavior**: `TestSmartSkip`, `TestAtomicWrite`, `TestDryRun`
- **Use the fixtures of `conftest.py`**: `tmp_project`, `sample_dat`, `config_factory`
- **Always simulate subprocess**: never call ffmpeg or igir in unit tests
- **Test the three modes** (NORMAL, DRY_RUN, AUDIT) of each destructive step

### Fixtures

```python
def test_example(tmp_project, sample_dat, config_factory):
    # tmp_project: Path with a minimum structure of folders in /tmp
    # sample_dat: Path of an XML DAT with 4 test games
    # config_factory(): saves a version in the settings database of the test

    config_factory()   # the defaults
    config_factory({"videos": {"crf": 23}})  # with different values
```

### Names of tests

```python
# Format: test_{what_it_does}_{condition}
def test_smart_skip_returns_skipped_when_codec_matches(): ...
def test_atomic_write_preserves_original_on_error(): ...
def test_audit_report_records_all_operations(): ...
```

### Minimum coverage

The minimum mean is 75% (`pyproject.toml`). The targets for each file are in
`.github/scripts/coverage_gates.sh`: the modules that protect the files of the user need 100%.

---

## 6. Add a new step

1. **Make the file** `src/emupipeline/steps/step_my_step.py`:

```python
from __future__ import annotations

from pathlib import Path

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta


@register
class MyStep(BaseProcessor):
    meta = StepMeta(
        id="my_step",             # the name in the terminal: --step my_step
        label="Text in the menu",
        group="Group in the menu",  # "ROMs & DATs" | "Pictures" | "Videos & Metadata" | "Extras"
        description="Long description",
        requires_dat=False,        # True if it needs DatMaster
        pipeline_order=999,        # 999 = not in the automatic pipeline
    )

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("MyStep", mode=mode, audit=audit)
        self._quality = self.config.get("webp", "quality", 85)  # config of this run

    def process_file(self, file_path: Path) -> str:
        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.info(f"[DRY] Would process: {file_path.name}")
            return "dry_run"

        if self._mode == ExecutionMode.AUDIT:
            self._audit.record(  # type: ignore[union-attr]
                step=self.name,
                action="my_action",
                source=str(file_path),
            )
            return "audit_recorded"

        # The real work is here
        return "processed"

    def run(self, **kwargs) -> None:
        files = self.scan(self._source_dir)
        self.run_parallel(files)
```

2. **Make the tests** `tests/unit/test_steps/test_my_step.py` (see section 5).

3. **Check the register**:

```bash
python -c "
from emupipeline.core.registry import autodiscover, get_all_steps
autodiscover()
print('my_step' in get_all_steps())  # must print True
"
```

4. The step shows **automatically** in the menu and in the panel, in the sequence of `position` (or `pipeline_order`).

---

## 7. Add an external plugin

An external plugin adds steps without a change in this repository.

1. Make a separate Python package (`pip install -e my-plugin`).

2. Declare the entry point in the `pyproject.toml` of the plugin:

```toml
[project.entry-points."emupipeline.steps"]
my_step = "my_package.my_step:MyStep"
```

3. `autodiscover()` loads the plugin automatically.

---

## 8. Commit and pull request

### Format of the commits (Conventional Commits)

```
<type>(<scope>): <short description>

[optional body: tells WHAT and WHY, not how]

Red: <test> — <failure before the change>

[optional footer: BREAKING CHANGE, closes #N]
```

| Type | Use |
|---|---|
| `feat` | New function |
| `fix` | Correction of a defect |
| `refactor` | Change of the code without a change of behavior |
| `test` | New or corrected tests |
| `docs` | Documents |
| `chore` | Maintenance (dependencies, CI, config) |
| `perf` | Better performance |

Examples:

```
feat(step_optimize): limit the workers to prevent CPU oversubscription

VideoOptimizer now uses threads // 2 as the limit of Python workers.
Thus it does not compete with the ffmpeg child processes.

fix(dat_manager): replace the MD5 of 64KB by a hybrid SHA-256

The MD5 of 64KB did not find changes in the middle or at the end of a large DAT.

Closes #42
```

### Checklist of the pull request

- [ ] Tests written, and they pass (`pytest tests/unit/`)
- [ ] The coverage did not decrease (`--cov-fail-under=75`)
- [ ] Mypy without errors (`mypy src/emupipeline/`)
- [ ] Ruff without errors (`ruff check src/ tests/`)
- [ ] CHANGELOG.md has the change
- [ ] New public methods have a docstring

---

## 9. Versions

The project uses [Semantic Versioning](https://semver.org/). The version is only in `pyproject.toml`
(and in `uv.lock`); the program reads it from there.

To prepare a release:

1. Change the version in `pyproject.toml` and run `uv lock`.
2. In `CHANGELOG.md`, give the version and the date to the block `[Unreleased]`.
3. Write `docs/releases/v<version>.md`: it is the text of the release page.
4. Open a pull request to `main` and wait for the CI.

After the merge, the tag (only by order of the owner):

```bash
git switch main && git pull
git tag -a v<version> -m "EmuPipeline <version>"
git push origin v<version>
```

The CI checks that the tag is the version of the package, makes the build, and makes the GitHub
Release with the binary.
