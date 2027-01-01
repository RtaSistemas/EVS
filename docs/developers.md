# Developers

[← All guides](../README.md#guides)

The project rules are in [CLAUDE.md](../CLAUDE.md), and the procedure for a contribution is in [CONTRIBUTING.md](../CONTRIBUTING.md). The reason for each design decision is in [DECISIONS.md](DECISIONS.md). These files are in Portuguese.

## Structure

```mermaid
flowchart TB
    subgraph UI["Interfaces"]
        CLI["cli.py"]
        WEB["web/<br/>Control Center"]
    end
    subgraph RUN["Execution"]
        PIPE["core/pipeline.py<br/>the only code that runs steps"]
        REG["core/registry.py<br/>finds the steps"]
    end
    STEPS["steps/<br/>one class for each step"]
    subgraph CORE["core/"]
        PROC["processor.py<br/>base class"]
        SAFE["trash.py, verify.py,<br/>transaction.py, runlock.py<br/>file safety"]
        CFG["config.py, settings.py<br/>settings"]
        IMG["imaging.py<br/>ImageMagick"]
        EXE["exec.py<br/>external programs"]
    end
    CLI --> PIPE
    WEB --> PIPE
    PIPE --> REG --> STEPS
    STEPS --> PROC --> SAFE
    STEPS --> IMG --> EXE
    PROC --> CFG
```

## Start

```bash
git clone https://github.com/rtasistemas/evs.git
cd evs
pip install -e ".[dev]"
pytest tests/unit/
```

## Checks

Run these commands before you push. GitHub Actions runs the same checks on Python 3.11 to 3.14.

```bash
pytest                            # all tests, with coverage
ruff check src/ tests/            # lint
ruff format --check src/ tests/   # format
mypy src/emupipeline/             # types
.github/scripts/coverage_gates.sh # coverage of each file
.github/scripts/mutation_gate.sh  # only if you changed a safety module
```

| Folder | Tests |
|---|---|
| `tests/unit/` | One module at a time. The external programs are simulated. |
| `tests/integration/` | Real files, real programs, and a real browser. A test does not run if its program is missing. |
| `tests/e2e/` | Full runs and the Control Center in a browser. |
| `tests/conventions/` | The project rules, also for these guides. |

## Add a step

1. Make `src/emupipeline/steps/step_<name>.py`.
2. Make a class with `@register` and a `StepMeta`. Use `BaseProcessor` for a step that works on each file. Use `WholeRunStep` for a step that works on a full folder.
3. Use a short `id`: it is the name in the terminal. Use `pipeline_order=999` for a manual step, and `position` for its place in the recommended order.
4. Check the mode before you write. In `DRY_RUN`, only log. In `AUDIT`, call `self._audit.record(...)`.
5. To replace a file of the user, use `self.replace_in_place(...)`. Never delete a file directly.
6. Write the tests first, in `tests/unit/test_steps/`. Add the step to `tests/integration/test_no_file_loss.py`.

```python
from typing import Any

from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta


@register
class HelloStep(WholeRunStep):
    """Example step."""

    meta = StepMeta(
        id="hello",
        label="Say hello",
        group="Extras",
        description="Example step.",
        pipeline_order=999,
    )

    def run(self, **kwargs: Any) -> None:
        """Write one line in the log."""
        self.logger.info("Hello")
        self.update_stat("processed")
```

Another package can add steps with the entry point group `emupipeline.steps`.

**What the base class gives you:**

| Method | Use |
|---|---|
| `scan()` | List the files. It skips hidden folders. |
| `run_parallel()` | Run `process_file()` for each file, with progress, summary, and report. |
| `update_stat()` | Count a result. It is thread-safe. |
| `note()` | Give the sizes and a detail of one file to the report. |
| `discard()` | Move a file of the user to the kept files. |
| `already_done()`, `mark_done()` | Do not do the same work two times. |
| `run_subprocess()` | Run an external program with a time limit. |

## Change the Control Center

The files are in `src/emupipeline/web/ui/`. There is no framework and no build: change a file and reload the page. The colors are variables at the top of `style.css`, for the two themes. The server refuses inline scripts and styles.

## Write a guide

The guides use the writing rules of ASD-STE100 Simplified Technical English. We do not check each word in the official dictionary.

- Write short sentences: a maximum of 20 words in an instruction, and 25 words in a description.
- Write one instruction in each sentence. Start with the verb.
- Use the active voice and the present tense. Do not use contractions.
- Use one word for one meaning. The words are in [Words](glossary.md).
- Write a warning before the instruction that it is about.
- For the text on the screen, use the Portuguese words in bold.

`tests/conventions/test_docs.py` checks the sentence length, the links, the pictures, the settings, and the table of steps.
