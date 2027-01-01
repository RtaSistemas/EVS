# CLAUDE.md — EmuPipeline v5

Quick guide for Claude Code sessions in this repository.

## Language: all in English, with no exception (D41)

The code, the comments, the docstrings, the tests, the screen, the terminal, the log, the documents,
and the commits are in English, in the style of ASD-STE100: short sentences (25 words at most), one
instruction in each sentence, no contractions, the same word for the same thing. A test refuses new
Portuguese (`tests/conventions/test_rules.py::test_the_project_is_in_english`). The conversation
with the owner is in Portuguese; it does not go into the repository.

## Essential commands

```bash
# Run all the tests (unit + integration + e2e)
pytest

# Only the unit tests (quick)
pytest tests/unit/ -v

# One file
pytest tests/unit/test_processor.py -v

# With the minimum coverage (75%; the build fails below it)
pytest --cov-fail-under=75

# Linter
ruff check src/ tests/

# Coverage targets for each module (after pytest with --cov)
.github/scripts/coverage_gates.sh

# Type checker (only src/, not tests/)
mypy src/emupipeline/

# Mutation test of the safety modules (~2 min; target: zero survivors)
.github/scripts/mutation_gate.sh
```

## Architecture

```
src/emupipeline/
├── core/           internal library: do not edit it without tests
│   ├── config.py           parse() validates; load_config() → immutable AppConfig (from the database)
│   ├── config_schema.py    pydantic schema: each field has a description (the screen comes from it)
│   ├── config_labels.py    readable name of each field (the screen shows it; add new fields here)
│   ├── settings.py         settings database with a history (~/.config/emupipeline, D23)
│   ├── dat_manager.py      DatMaster: exact/close search (search_scored) + identity
│   ├── titles.py           title of a cover × DAT: subtitle, other name, number (D36)
│   ├── needs.py            what is missing for a step to run (panel and --pipeline)
│   ├── dat_cache.py        DAT cache in SQLite (.cache/dat-cache.db)
│   ├── dat_parser.py       streaming reader of DATs (rom/disk with size/crc/sha1/md5)
│   ├── execution_mode.py   ExecutionMode enum + thread-safe AuditReport
│   ├── processor.py        BaseProcessor: new steps inherit from it
│   ├── pipeline.py         Pipeline: the ONLY executor of steps (CLI, menu, and web panel)
│   ├── favorites.py        favorites: steps, sequence, and options with a name (table in settings.db, D37)
│   ├── context.py          run_overrides(threads=…): values only for this run
│   ├── run_context.py      RunContext (run_id, config, trash) + activate()
│   ├── paths.py            path guard + walk_files (the only folder scanner)
│   ├── trash.py            folder of kept files next to the file + restore/purge (D21)
│   ├── state.py            local state in SQLite (.emupipeline/state.db)
│   ├── done.py             what each step already made (does not process two times, D22)
│   ├── runlock.py          lock of the library between processes (real run, restore, delete)
│   ├── space.py            no write without space: reserve of 1 GB (replace_in_place)
│   ├── archives.py         zips of ROMs: CRCs of the index and read of the contents, one time for each file
│   ├── verify.py           checks the output: reads the contents (picture, video, CHD…)
│   ├── media.py            tracks and duration of a video (ffprobe)
│   ├── imaging.py          ImageMagick: the only image engine (policy + limits)
│   ├── magick/policy.xml   policy of ImageMagick (permitted formats, no URL/script)
│   ├── presets.py          closed register of operations + presets of the program (D8, D20)
│   ├── triage.py           classes (small/blank/blurry/pixel_art) and duplicates (D10–D12)
│   ├── hashing.py          hash of a file (only here); remember() = one hash for each contents for each file of the batch
│   ├── exec.py             external program (only here): run, lines, spawn
│   ├── limits.py           time limits of the config in minutes (0 = no limit) and the message (D32)
│   ├── progress.py         ProgressTracker, readable names (stat_label), CSV for each file
│   ├── romcheck.py         folder of ROMs × DAT by the contents (validate_roms)
│   ├── romset.py           which games of the DAT go (BIOS, clones, nodump) + report of igir (D30)
│   ├── registry.py         @register + autodiscover() with entry points
│   ├── transaction.py      StagingTransaction + atomic_write(discard_existing=…)
│   └── env_checker.py      check of the external dependencies
├── tools/          external tools (emupipeline tools)
│   ├── manifest.py         ToolSpec of each tool: programs, version, source, packages
│   ├── locate.py           binary_path(): config → managed → /opt/<x> → PATH
│   ├── sources.py          newest version: GitHub releases, npm, HTML page (only HTTPS)
│   ├── installer.py        downloads, checks the checksum, extracts, changes `current`, makes links
│   ├── prefix.py           destination system (/opt) or user (~/.local); auto = user on SteamOS
│   └── cli.py              emupipeline tools …  (--json: one event in each line, used by the panel)
├── catalog/        catalog of ROMs between devices (emupipeline catalog)
│   ├── db.py               SQLite schema + connect() (PRAGMA user_version)
│   ├── dats.py             import_dat(): DAT → tables dat/dat_game/dat_rom
│   ├── identify.py         zip/7z/CHD/raw/cue → FileReport (only reads, never raises)
│   ├── scanner.py          incremental scan; writes only to catalog.db
│   ├── systems.py          name of a folder → system (PS1 → psx)
│   ├── status.py           queries for the summary
│   ├── diff.py             compare(): what is missing on each device (by the contents)
│   └── cli.py              subcommands (called by cli.main when argv[1] == "catalog")
├── dats/           DATs from the internet: manifest.py (sources), store.py (download, versions, lock), cli.py (emupipeline dats)
├── archive/        pack.py (pack with a manifest and SHA256SUMS), cli.py (emupipeline archive pack|verify); it only packs, it does not upload
├── config/cli.py   emupipeline config show|get|set|unset|history|restore|import|export
├── favorites/cli.py  emupipeline favorites list | save | delete
├── trash/cli.py    emupipeline trash list | restore | purge
├── steps/
│   ├── step_*.py           each step inherits from BaseProcessor + uses @register
│   ├── step_upscale.py     upscayl-bin (the only upscaler) + route from the triage (D18, D19)
│   ├── preset_step.py      common base of image_presets and image_normalize (applies a preset, in place)
│   ├── step_presets.py     applies a preset in paths.images, in place (D22)
│   ├── step_triage.py      triage: only a report (CSV + HTML, D11)
│   └── step_normalize.py   covers/logos/screens for a 1920x1080 screen (D16, D34)
├── upscale_bench.py  emupipeline upscale-bench: time and error of each model
└── web/            web panel (emupipeline --web), extra [web]
    ├── runner.py           JobManager: runs steps in a thread, publishes events (without FastAPI)
    ├── server.py           FastAPI: /api/* + SSE on /api/events + files of ui/
    ├── tools_jobs.py       runs `python -m emupipeline tools … --json` (with pkexec for /opt)
    ├── security.py         check of the Origin + CSP and headers in each response
    ├── preview.py          before/after preview of a preset (only folders of the config, limited cache)
    ├── settings_api.py     Settings screen: read, save (422/409), history, folder selector
    ├── originals_api.py    kept files: list, restore, delete (the same core.trash as the terminal)
    ├── command_jobs.py     upscale-bench, catalog scan/import-dat, dats fetch, archive pack as a subprocess (5 fixed commands)
    ├── idle.py             stops a command/installation without output for too long (IdleGuard)
    ├── triage_view.py      triage: newest CSV + thumbnails (ImageMagick) in a limited cache
    └── ui/                 index.html, app.js, theme.js, areas.js (areas and theme, D38), sequence.js,
                            settings.js, originals.js, commands.js, triage.js,
                            style.css (no framework, no build)
tests/
├── unit/           isolated, without real subprocess I/O
├── integration/    real steps together (DAT + pictures + file system)
├── e2e/            real file system, without external tools (ffmpeg/igir simulated)
├── conventions/    rules of this file checked with the AST (test_rules.py, test_single_source.py)
│                   and the guides (test_docs.py)
└── test_isolation_guard.py   the suite does not touch the real configuration (config.yaml and settings.db)
scripts/bench_fuzzy.py  benchmark difflib × rapidfuzz (D17)
```

Guides for the user: `README.md` (short) and `docs/*.md`. If you change a step, an option, or a
screen, change the guide (`tests/conventions/test_docs.py` checks sentences, links, pictures, keys,
and the table of steps).

Design decisions (trash, verification, fixed versions, configuration in the database…): `docs/DECISIONS.md`.

## Principles (EVS-WO-003)

| Principle | Test |
|---|---|
| **One tool for each function, no fallback (D13).** Each function has a specialist (picture: ImageMagick; upscale: upscayl-bin; video: ffmpeg; CHD: chdman…). If the specialist is missing, the step stops with the installation instruction. It never does a worse version of the work. | `tests/conventions/test_single_source.py::test_no_optional_fallbacks`, `::test_open_folder_uses_only_xdg_open` |
| **One implementation for each function (D14).** Hash of a file only in `core/hashing.py`; external program only with `core/exec.py`; readable size only in `core/progress.human_size`; `which` only in `tools/locate.py`; walk a folder of the user only with `core.paths.walk_files` (it skips hidden folders, such as the one of kept files). | `test_single_source.py::test_file_hashes_only_in_core_hashing`, `::test_external_programs_only_through_core_exec`, `::test_human_size_only_in_core_progress`, `::test_which_only_in_tools_locate`, `::test_recursive_walk_only_in_core_paths` |
| **Each test starts red (D15).** Run the new test before the change and see it fail for the reason that it describes. Only then write the code. In the commit, record `Red: <test> — <failure>`. When you write a test again, put the defect in the code and make sure that the test finds it. Equivalent mutant: `# pragma: no mutate — reason`. | `.github/scripts/mutation_gate.sh` (zero survivors in trash, paths, archives, presets, verify, imaging, hashing, exec, run_context, done, settings, space, runlock, the web modules originals_api, command_jobs, triage_view, settings_api, and dats/store, archive/pack); `test_rules.py::test_suppressions_have_a_reason` |

In the tests, external programs are simulated in one place only: the fixture `programs`
(`tests/conftest.py::FakePrograms`) replaces `core.exec.subprocess.run`.

## Platform: PC only (D27)

The program and the panel run on a PC (desktop Linux). Do not test, optimize, or write code for a
Steam Deck or a phone. Layout checks: PC window sizes.

## Efficiency: work with memory, without waste (rule of the owner)

Inefficiency is not acceptable. Parallel work does not save time: the tokens end and the work stops.
An agent without memory reads the project again from zero and repeats what is already known.

- Do the work in the session, with what is already in the context. Do not give subagents what you
  can do directly (correction, test, review of a file).
- Use a subagent only when it is indispensable, with a narrow scope and a known target. Never use
  more than one in parallel "to cover all", and do not repeat wide audits.
- Before large work, estimate the cost and tell the owner, who decides.
- Look at the risk: loss of a file of the user and security come first. Stop when the return
  decreases (only moderate/small findings) and deliver.
- Read only the necessary part (`grep`, `offset`/`limit`), not full files without a reason.

## Architecture rules (phase A)

- **External programs:** never `shutil.which("x")` or a fixed `"ffmpeg"` in a step.
  Use `from emupipeline.tools.locate import binary_path, binary_or_name`.
  New tool: declare it in `tools/manifest.py` (programs, version, source, packages).
- **Run steps:** always with `core.pipeline.Pipeline`. Do not write a different loop. A step ends
  with an error if it raises an exception, counts `error` in the stats, or writes an ERROR line to
  the log.
- **Threads:** read `self.threads` (it obeys `--threads` with `core.context`). Never change `cfg`
  during a run.

## Safety rules for the files of the user (EVS-WO-001)

Each rule has the test that enforces it. If the test breaks, the rule is broken.

| Rule | Test |
|---|---|
| Discard a file of the user only with `self.discard(path, reason=...)` (it goes to `.emupipeline-original/` in the folder of the file, with `noload.txt`); never a direct `unlink`/`os.remove`/`rmtree` in a step | `tests/conventions/test_rules.py::test_user_files_are_discarded_only_through_trash`, `tests/unit/test_trash.py` |
| `atomic_write` over a file of the user gives `discard_existing=` (the old one goes to the kept files) | `test_rules.py::test_atomic_write_over_user_files_passes_discard_existing` |
| Check the output **with a read of its contents** (`core.verify`) before you discard the original; never only "code 0" or the size | `tests/unit/test_verify.py`, `tests/unit/test_steps/test_convert.py::TestInPlace` |
| A path from the config goes through `core.paths` (`resolve_user_path`, `ensure_within`); a folder that a step deletes is in the `base_dir`; `/` and the home folder are refused | `tests/unit/test_paths.py` |
| Organize: plan → decide → place; exact wins over close; a close match never replaces a file that we did not place | `tests/unit/test_steps/test_organize.py::TestPlanDecidePlace` |
| One run that changes files at a time, between processes (`core.runlock`); a write in place checks the space first (`core.space`, reserve of 1 GB) | `tests/unit/test_runlock.py`, `tests/unit/test_pipeline.py::TestRunLock`, `tests/unit/test_space.py`, `tests/unit/test_steps/test_convert.py::TestNoSpace` |
| Nothing is lost, in any step and at any moment (D33): a new step, or a step that changes files, goes into the simulation with a file of the user in each folder that it touches | `tests/integration/test_no_file_loss.py` |
| Image step: an animation is left out, the rotation is applied, the color profile stays; the upscale checks that it is the same picture | `tests/integration/test_image_safety_real.py`, `tests/unit/test_imaging.py::TestSamePicture` |
| A batch in which all the files fail stops automatically (breaker, `safety.breaker`); the message starts with `aborted_by_breaker:` | `tests/unit/test_processor.py::TestBreaker`, `tests/unit/test_steps/test_compress.py::TestBreaker` |
| External tool: version and SHA-256 fixed in `tools/manifest.py`; without a checksum it is refused (unless `--allow-unverified` in the terminal) | `tests/unit/test_tools/test_installer.py::TestPinnedVersions` |
| External program only with `tools.locate` | `test_rules.py::test_external_programs_only_through_locate` |
| Panel: a request that changes something with an `Origin` from outside → 403; CSP without inline code | `tests/unit/test_web_server.py::TestOriginAndHeaders` |
| A step reads the config of its run (`self.config` / `self.context`); a new load in the middle does not change the run | `tests/unit/test_pipeline.py::TestRunContext`, `::TestStepConfigComesFromRun` |
| No `pickle` (cache and state in SQLite; see D6) | `test_rules.py::test_no_pickle_in_the_package` |
| The suite never reads the real configuration (`config.yaml` or `settings.db`) and never uses the network | `tests/test_isolation_guard.py` |
| Configuration only with `core.settings` (panel and `emupipeline config`): nothing incorrect is saved, refusal field by field | `tests/unit/test_settings.py`, `tests/unit/test_web_server.py::TestSettings` |

## Code rules

- **Type hints are mandatory** in all the public and private methods
- **Docstrings** in modules, public classes, and public methods
- **No `print()`** in steps/core: use `self.logger`; exception: `cli.py`
  (`test_rules.py::test_no_print_outside_cli`)
- **Suppression with a reason**: `# noqa: X — reason`, `# type: ignore[x]  # — reason`
  (`test_rules.py::test_suppressions_have_a_reason`)
- **Destructive operations** (delete, overwrite) use `atomic_write` or `StagingTransaction`, and
  obey the `ExecutionMode` before any I/O
- **Maximum line**: 100 characters (ruff)
- **Quotation marks**: double (ruff format)

## Test rules

- One test file for each module: `step_convert.py` → `test_convert.py`
- Classes by behavior: `TestSmartSkip`, `TestDryRun`, `TestAuditMode`
- Use the fixtures of `conftest.py`: `tmp_project`, `sample_dat`, `config_factory`
- **Always simulate subprocess**: never call ffmpeg/igir/upscayl/magick in unit tests
  (fixtures `programs` and `fake_magick`; the real ones are in `tests/integration/`)
- Each destructive step (`StepMeta(destructive=True)`) has tests for the 3 modes:
  NORMAL, DRY_RUN, AUDIT (`test_rules.py::test_destructive_step_tested_in_three_modes`)
- Coverage: general target in `pyproject.toml`; targets for each file in
  `.github/scripts/coverage_gates.sh` (trash, verification, and paths: each branch)

### Available fixtures (`conftest.py`)

```python
def test_example(config_factory, tmp_project, sample_dat):
    cfg = config_factory()                        # default config
    cfg = config_factory({"videos": {"crf": 23}}) # with different values for a section

    # tmp_project: Path with the structure source/roms, output/images, and so on
    # sample_dat:  XML DAT with 4 games: sf2 (parent), sf2ce (clone),
    #              kof97, mahjong_game (in the blacklist)
```

## Mandatory patterns for a step

### Inherit from BaseProcessor: all the steps follow this pattern

```python
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.registry import register
from emupipeline.core.step_interface import After, StepMeta

@register
class MyStep(BaseProcessor):
    meta = StepMeta(
        id="my_step",
        label="My step",
        group="Group",
        pipeline_order=120,
        position=65,  # place in the recommended sequence (without it: pipeline_order)
        after=(After("organize_images", "why the sequence is important"),),  # only a warning (D37)
        needs=("paths.images",),  # inputs: without them the panel shows "missing: …" (D35)
    )

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: Optional[AuditReport] = None,
    ) -> None:
        super().__init__("MyStep", mode=mode, audit=audit)
        # self.config, self.logger, self._mode, self._audit, self.name are available

    def process_file(self, file_path: Path) -> str:
        # Mandatory stub when the step does not use scan()+run_parallel()
        return "not_applicable"
```

### ExecutionMode: check it BEFORE any I/O

```python
def process_file(self, file_path: Path) -> str:
    if self._mode == ExecutionMode.AUDIT:
        if self._audit is None:
            self.logger.error("The AUDIT mode needs an AuditReport in the constructor.")
            return "error"
        self._audit.record(step=self.name, action="my_action", source=str(file_path))
        return "audit_recorded"
    if self._mode == ExecutionMode.DRY_RUN:
        self.logger.info(f"[DRY] Would process: {file_path.name}")
        return "dry_run"
    # NORMAL: the I/O is here
    dest_dir.mkdir(parents=True, exist_ok=True)  # mkdir AFTER the guards of the mode
    ...
```

### Count of the statistics: use update_stat(), not _stats directly

```python
# ✅ Correct: thread-safe with update_stat()
self.update_stat("processed")        # adds 1
self.update_stat("processed", 10)    # adds 10
stats = self.get_stats()             # gives a copy of the dict

# ❌ Never: direct access is not thread-safe in run_parallel()
self._stats["processed"] = 1        # can cause a race condition
```

### Metrics and reports: the Pipeline makes them

Do not record metrics in cli.py or in the panel. `core.pipeline.Pipeline` collects
`step.last_metrics`, writes `metrics.json` (and the audit report), and puts the CSVs in
`PipelineResult.reports`. The step only uses `run_parallel()` or
`begin_files()/record_file()/end_files()`.

### Progress, sizes, and the report for each file

`run_parallel()` already publishes the progress (panel + a log line at each 10%), adds the sizes, and
writes `<step_id>-<date>.csv` in `paths.output_reports` (only in the NORMAL mode).

```python
def process_file(self, file_path: Path) -> str:
    ...
    self.note(before=before, after=after, detail="h264 → H.265")  # sizes in bytes
    return "optimized"

# Step with its own loop (example: step_compress): the same result
tracker = self.begin_files(len(work))
for item in work:
    tracker.start(str(item))                        # optional: "now: …" in the panel
    self.record_file(item, "compressed", seconds=s, before=a, after=d)
self.end_files()                                    # summary + metrics + CSV
```

- Readable names: general keys in `core/progress.STAT_LABELS`; keys of the step in
  `default_stat_labels` (class) or `self.stat_labels.update(...)` in `__init__`.
- Real action = one INFO line for each file; skipped files get no line (they are in the summary).
- `bytes_before`/`bytes_after` in the stats are bytes, not a count.

### Atomic write

```python
from emupipeline.core.transaction import atomic_write, StagingTransaction

# One file (if dest_path exists and is of the user, the old one goes to the kept files):
with atomic_write(dest_path, discard_existing=lambda old: self.discard(old, reason="…")) as tmp:
    tmp.write_bytes(data)

# More than one file (or a full folder):
with StagingTransaction(dest_dir) as txn:
    txn.stage_path("output.dat").write_text(content)
    txn.commit()
```

## Known traps

### Config: `get_config()` at the entry points, `self.config` in the steps

```python
# ❌ NEVER at the top of a module (it would read the settings database at the import)
from emupipeline.core.config import cfg          # old name: DeprecationWarning

# ✅ Step: the Pipeline activates the RunContext; self.config is the config of THIS run
class MyStep(BaseProcessor):
    def __init__(self, ...):
        super().__init__("MyStep")
        self._quality = self.config.get("webp", "quality", 85)

# ✅ Entry point (cli, panel, catalog): in the function
from emupipeline.core.config import get_config, reload_config
```

The configuration is in `settings.db` (`core/settings.py`, D23): each save is a version.
`parse(raw, origin)` is the only validation (migrates `schema_version`, resolves, validates, path
guard). It refuses with `ConfigError` (one `FieldError` for each field). `load_config()` reads the
current version; `load_config(path)` reads a file (import, tests). `reload_config()` is only for the
next runs.

New field in the schema: write its description below it (docstring of the attribute). The Settings
screen shows it (`test_config.py::TestDescriptions`).

Tests: use the fixture `config_factory` (it saves a version in the database of the test;
`EMUPIPELINE_SETTINGS` points to one database for each test, with a minimum config). The conftest
calls `reset_config()` between tests. (`test_rules.py::test_no_module_level_cfg_import`)

### A saved name is a contract

The name of a preset, a step, or a stat is in the settings, the favorites, the record of finished
files, and the CSV reports of the user. To change one, write a migration, and make sure that no file
is processed again (`presets.done_name`, D41).

### Picture: only with `core/imaging.py` (ImageMagick)

```python
from emupipeline.core import imaging

imaging.to_webp(src.absolute(), tmp.absolute(), quality=85, parallel=True)
checked = imaging.decode_check(path)        # Verified/Failed; a warning is also a failure
info = imaging.identify(path)               # ImageInfo(format, width, height)
```

- `run_magick` applies `core/magick/policy.xml` (only PNG/JPEG/GIF/BMP/WebP/AVIF; no URL, MSL, PS,
  PDF, SVG) and the limits of `imaging.limits`.
- The path of a file is always absolute (`file_arg`); the output has an explicit format
  (`webp:/path`). No text of the user becomes an argument without a validation.
- Unit tests: fixture `fake_magick` (conftest). Real: `tests/integration/test_imaging_real.py` (the
  CI installs the fixed version).
- Never `import PIL` (`test_single_source.py::test_no_pillow_anywhere`); `magick` only with
  `core.imaging` (`::test_magick_only_in_core_imaging`).

### ExecutorType.PROCESS: the step goes between processes with pickle

`BaseProcessor.__getstate__` leaves out locks, tracker, context, and audit; `AppConfig` can be
serialized. PROCESS is used only in the NORMAL mode. A new attribute that cannot be serialized (lock,
connection, open file) goes into `_NOT_PICKLED`.
(`tests/unit/test_steps/test_convert.py::TestProcessExecutor`)

### One folder for each type of media: write in place (D22)

Pictures (`paths.images`) and videos (`paths.videos`) change in place. Never write to an output
folder, and never delete the previous file directly:

```python
key = done.settings_key({"model": m, "scale": s})       # what changes the result
if self.already_done(file_path, key):                    # does not process two times
    return "already_done"
self.replace_in_place(file_path, dest, write, reason="…")  # writes, keeps the previous file
self.mark_done(dest, key)
```

In the tests, equal contents count as the same file (the key is the SHA-256): give different bytes
to each picture (`PNG + b"name"`). `paths.images` in `config_factory` is
`tmp_project/output/images`; the inbox of the step organize_images is `source/images`.

### Web panel: long commands run as a subprocess

The panel does not do the work of `upscale-bench` or `catalog scan` in its own process:
`web/command_jobs.py` runs the same command as the terminal and gives its output. A new command in
the panel = one `kind` with its parameters validated in `build_command` (nothing from the browser
becomes an argument without a rule). Picture on the screen: never `file://` (the CSP blocks it);
serve it from the server, from `paths.images` (`triage_view.thumbnail`).

### Web panel: a step cannot use input()

The panel runs the steps in a thread, without a terminal. No step asks for a confirmation: what a
step replaces stays in `.emupipeline-original/` (you can restore it). The loggers use
`propagate=False`; to get the log, use `add_global_handler()` of `core/logger.py`.

### Catalog: it never writes to the files of the user

`emupipeline catalog` only reads ROMs and only writes to `catalog.db`. It does not use
`ExecutionMode`; `scan --dry-run` only counts files (it does not read contents or open the
database). Change of the schema: increase `SCHEMA_VERSION` in `catalog/db.py` and write the
migration. A database newer than the code is refused.

### mkdir comes AFTER the guards of ExecutionMode

If `mkdir` is called before the block `if AUDIT / DRY_RUN`, it makes empty folders on the disk also
in the modes that must not write. This breaks the contract of the AUDIT mode.

## Work orders (`docs/work-orders/`)

A work order is in English. The owner gets its summary in the conversation, in Portuguese, and
approves it there.

## Add a new step

1. Make `src/emupipeline/steps/step_my_step.py`, which inherits from `BaseProcessor`, with `@register`
2. Declare `meta = StepMeta(id=..., pipeline_order=...)` in the class
3. Write `process_file(path) -> str` with the guards of ExecutionMode
4. Write `run(**kwargs)`, which calls `self.scan()` + `self.run_parallel()`
5. Make `tests/unit/test_steps/test_my_step.py` with classes by behavior
6. Check the register: `python -c "from emupipeline.core.registry import autodiscover, get_all_steps; autodiscover(); print(get_all_steps())"`

## Commits (Conventional Commits)

```
feat(step_optimize): limit the workers to prevent CPU oversubscription
fix(dat_manager): leave out the BIOS of driver DATs when generate_bios_file=false
test(step_organize): cover the AUDIT mode in _match_and_place
refactor(processor): remove the import of cfg at module level
```

Accepted types: `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `perf`

## Flow: branch → pull request → `main` (D26)

- `main` is the stable point. Never push directly to it. Work on the work branch and open a pull
  request to `main`. The owner merges.
- A `v*` tag makes a public GitHub Release: only by order of the owner.

## Checklist before a push

- [ ] `pytest tests/unit/` — zero failures
- [ ] `pytest --cov-fail-under=75` — coverage ≥ 75%
- [ ] `.github/scripts/coverage_gates.sh` — targets for each file
- [ ] `ruff check src/ tests/` — no errors
- [ ] `mypy src/emupipeline/` — no type errors
- [ ] You changed a safety module? `.github/scripts/mutation_gate.sh` — zero survivors
