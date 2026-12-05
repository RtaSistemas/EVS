# WORK ORDER EVS-WO-001 (v2): Make destructive operations safe and the build reproducible

| Field | Value |
|---|---|
| Repository | `rtasistemas/evs` (EmuPipeline) |
| Base | branch `claude/attachment-system-analysis-61kuma`, commit `0de73c7` (2026-12-03) |
| Audience | EVS developer, and a coding agent working under the developer |
| Language | Code, commits and this order in English. `CLAUDE.md`, `CHANGELOG.md` and the UI stay in Portuguese. |
| Execution order | Follow the table "Order and size" at the end. Do not start a row before the previous row is merged. |
| Version | v2 (2026-12-04). Changes from v1 are listed in the last section. |
| **Status** | **Concluída (2026-12-04)**, commits `6d935f4`…`e9c7bdc`, CI verde. Desvios: um branch só (não há `main`; nenhum PR), Python mínimo 3.11, nota de migração do config em DEBUG. Pendências registradas: ffmpeg, ImageMagick e igir sem versão fixa (ImageMagick resolvido na EVS-WO-003); 41 achados de complexidade suprimidos com motivo; teste de navegador pulado no CI; RVZ não testado com o `dolphin-tool` real. |

## Resumo (pt-BR)

**Tema:** tornar seguras as operações que mexem nos seus arquivos e tornar a compilação reproduzível.

**O que ficou decidido e feito:** nada é apagado direto (vai para uma pasta de originais e dá para restaurar); a saída de um step é conferida lendo o conteúdo antes de descartar o original; caminhos perigosos (`/`, a home) são recusados; um lote em que tudo falha para sozinho (disjuntor); ferramentas externas têm versão e checksum fixados; o painel recusa pedidos de fora (Origin) e não usa nada inline (CSP); a suíte de testes nunca toca a sua configuração real. **Status:** concluída.

---

## 0. Rules for whoever executes this order

1. Read `CLAUDE.md` first. Its rules stay in force: `ExecutionMode` guards before any I/O, `Pipeline` is the only executor, external programs only through `tools.locate`, `update_stat()` for counters.
2. **Check the evidence first.** Section 1 lists every fact this order depends on. If one is false on your base, **stop and report it**. Do not work around it.
3. **One task = one branch = one pull request to `main`.** Branch name: `wo001/T<n>-<short-name>`. T0 must be merged first, so that CI runs on every PR.
4. **Test first for every defect.** Write the failing test, run it, see it fail, fix, see it pass.
5. **All existing tests keep passing** (766 `def test_` functions, 804 collected, at `0de73c7`). Do not delete, skip or weaken a test. If a test asserts wrong behavior, change it in the same commit and explain why in the PR body.
6. **Never call a real external tool in a unit test** (ffmpeg, chdman, dolphin-tool, maxcso, igir, waifu2x). Mock `subprocess`. Real tools only in `tests/integration/`.
7. **Stop and ask the developer** before you:
   - change what a step does by default for an existing `config.yaml` (except where a task says so);
   - reject a `config.yaml` that loads today (except the unsafe values that T1 names);
   - delete, move or rewrite a user file in a way the code cannot undo;
   - add a runtime dependency this order does not name;
   - touch a file outside the task scope.
8. Before each PR, run and paste the summary into the PR body:
   ```bash
   uv sync --frozen --extra dev
   ruff check src/ tests/ && ruff format --check src/ tests/
   mypy src/emupipeline/
   pytest tests/unit/ -q
   pytest tests/integration tests/e2e -q        # where the tools exist
   ```
9. Update `CLAUDE.md` in the same PR when a task changes a fact it states.
10. Run the test suite on Python 3.10 **and** 3.14 before a PR that touches `core/` or `steps/`. A defect in `step_optimize` was hidden on 3.10–3.13 and only showed on 3.14 (see commit `6632f35`).

---

## 1. Evidence at `0de73c7` (verify before starting)

All facts below were checked on `0de73c7` on 2026-12-04.

| ID | Fact | Where |
|---|---|---|
| E1 | `shutil.rmtree(out_dir)` on `base_dir / compare.output_dir`, with no limit. Runs only when `compare.copy_common: true` (manual step). | `steps/step_compare.py:66-72` |
| E2 | "Valid WebP" means "size ≥ `MIN_WEBP_BYTES`" (50). The image is never decoded. Originals are deleted on that test. | `core/utils.py:21-23`, `steps/step_clean.py:101,117,126,139` |
| E3 | `OriginalCleaner.process_file` deletes without checking `self._confirmed`. Only `run()` checks it. `run()` does not call `process_file` today, so the risk is any other caller. | `steps/step_clean.py:86` vs `:121-139` |
| E4 | Compress writes straight to `dest`. Exit code 0 is the only success test. **If the tool exits 0 and `dest` does not exist, the ROM is counted `compressed` and `_delete_originals` still runs.** | `steps/step_compress.py:177-201`, `:298`, `core/processor.py` `run_subprocess` |
| E5 | Any existing `dest` is skipped as done (`skipped_exists`), including one left half-written by a killed process. | `steps/step_compress.py:151-152` |
| E6 | Optimize rejects only a **0-byte** output (`6632f35`). A truncated or corrupt video is accepted. For a `.mp4` source the output has the same name, so `atomic_write` replaces the original in place. | `steps/step_optimize.py:126-145` |
| E7 | Organize: the existence check is at line 109, but line 128 deletes `dest` without checking `images.overwrite`. With parallel workers (`run_parallel`), two sources that map to the same `dest` race: the later one replaces the earlier one, in random order. A fuzzy match can replace an exact match **in one run, with the default config**. Also: with `overwrite: false` (default), a fuzzy match placed in an earlier run blocks a later exact match forever. | `steps/step_organize.py:96,109,127-132` |
| E8 | DAT cache is `pickle`, stored next to the DAT (`<dat>.pickle`). Cache key = SHA-256 of the first 512 KB + last 64 KB for DATs > 10 MB. | `core/dat_manager.py:16,116,136-160` |
| E9 | Version in 3 places: `pyproject.toml:10`, `__init__.py:5`, `cli.py:251` (literal string). | — |
| E10 | CI ignores `uv.lock`: `pip install` with open ranges (`ci.yml:32,65,111,136,174`); `npm install -g igir` without version (`:108`). `uv lock --check` passes today. | `.github/workflows/ci.yml` |
| E11 | **Proven:** the release binary has no steps. Built with the exact CI command: `--list-steps` prints an empty table, `--step 10 --dry-run` prints "Step '10' não encontrado", `/api/steps` returns `"steps": []`. Adding `--collect-submodules emupipeline` gives 13 steps and a working dry run. | `ci.yml:177-192`, `core/registry.py:56-72` |
| E12 | The tool installer installs the **newest** release. If the source publishes no checksum, it installs with a warning ("conferido só pelo HTTPS"). | `tools/installer.py:326-341`, `tools/manifest.py:44-49` |
| E13 | Tests are not isolated from the real machine. Without `EMUPIPELINE_CONFIG`, the loader reads `cwd/config.yaml`, **then `<repository root>/config.yaml`** (where the developer keeps the real one). Proven: with a `config.yaml` at the repository root pointing to a sentinel folder, the full suite passes and writes `output/logs/pipeline.log` into the sentinel. The leak comes from the logger's file handler, which stays attached between tests. | `core/config.py:42-56`, `tests/conftest.py:176-191`, `core/logger.py` |
| E14 | Coverage gate 75 % overall; `omit` excludes `*/cli.py` (3 modules) and `*/__init__.py`. Branch coverage is already on. Measured today: overall 95 % with the 3 `cli.py` included (`cli.py` 57 %, `catalog/cli.py` 97 %, `tools/cli.py` 92 %); `core/` 98 %; destructive steps 96 %. | `pyproject.toml:111,124-125` |
| E15 | Web panel: `TrustedHostMiddleware` (good). No `Origin` check; no CSP or other security headers. `POST /api/cancel` and `/api/config/reload` take no body, so any web page can call them. | `web/server.py:168-171,224,383` |
| E16 | Replacing a user file in place is a delete that no `unlink` search finds: `atomic_write` ends with `tmp.replace(dest)`. Optimize uses it with `dest` = the source file when the source is `.mp4`. (Organize deletes and then copies: see E7.) | `core/transaction.py:116`, `steps/step_optimize.py:103,129` |
| E17 | The panel loads fonts from Google (`fonts.googleapis.com`, `fonts.gstatic.com`) and uses `style="…"` attributes. A strict CSP blocks both. The fonts also fail offline (Steam Deck in game mode without network). | `web/ui/index.html:7-9,107`, `web/ui/app.js:437,849` |
| E18 | Input paths outside `base_dir` are legitimate and documented: `config.yaml.example:58-59` puts `videos_dir` outside `base_dir`, and the developer's real config does too. ROMs often live on external disks. | `config.yaml.example:58-59` |
| E19 | Ruff with the T11 rules (limits in T11) reports 87 findings today: `BLE001` 15, `S101` 13, `C901` 11, `S314` 9, `PLR0912` 6, `PLR0911` 6, `PLR0915` 5, `PLR0913` 4, other `S` rules 18. 24 of 44 `# noqa` / `# type: ignore` comments have no reason. | — |
| E20 | CI runs only on push to `main`/`develop` and on PRs to `main`. The base branch was never merged to `main`, so CI has never run on it. | `ci.yml:1-8` |

**Already good — keep as is:** safe archive extraction in `tools/installer.py:519-552`; `catalog/db.py` refuses a newer schema; no `innerHTML` in `web/ui/app.js`; `confirmed=` injected instead of `input()` for the panel; `atomic_write` and `StagingTransaction` exist; SSE resume across server restarts (`800e18a`).

## 2. Decisions in this order

| ID | Decision |
|---|---|
| D1 | Deleted user files go to a trash folder by default (`safety.delete_mode: trash`). Permanent delete stays available by config. **The trash is per volume** (see T2), so a discard never copies data to another disk. Space is freed only when the trash is purged; every summary says so. |
| D2 | An original is discarded only after its replacement passes a format check that **reads the content** (decode or tool `verify`). |
| D3 | For one destination, the best match wins: exact beats fuzzy, a higher fuzzy score beats a lower one. A fuzzy match never replaces an exact match or an untracked file. |
| D4 | Default tool install uses the **version and SHA-256 pinned in the manifest**. "Newest" needs an explicit flag. No checksum → refuse unless the user passes an explicit override (terminal only). |
| D5 | Configuration stays in YAML (`config.yaml`). It is what the user decides: hand-edited, commented, different on each machine, needed before any database path is known. It is not moved to SQLite. |
| D6 | State that the program produces and that stays on this machine goes to SQLite (stdlib `sqlite3`), not to new loose files: the DAT cache (T10). State that must travel with the user's files stays next to them as JSON: the trash manifest (T2) and the image placement record (T4). `catalog.db` keeps its role (inventory, copied between machines). |

---

## T0: Run CI before anything else

**Problem.** E20. No PR in this order can show green CI today.

**Do.**
- Open one PR from the base branch to `main`. Fix whatever CI reports (CI has never run on this code: lint, mypy on 3.10, tests on 3.10–3.12). Keep fixes minimal and in separate commits.
- Add Python 3.14 to the test matrix (the developer's machine runs 3.14).
- Merge. From now on every `wo001/*` branch starts from `main` and targets `main`.

**Acceptance.** The PR to `main` shows all CI jobs green, including 3.14.

---

## P0: User data safety

### T1. Guard every directory that a step deletes or recreates

**Problem.** E1. With `compare.output_dir: "."`, `".."`, an absolute path or a symlink, `rmtree` removes `base_dir`, its parent, or any folder.

**Do.**
- New `core/paths.py`:
  - `resolve_user_path(base: Path, raw: str) -> Path`: `expanduser()`, then relative to `base`, then `resolve()` (follows symlinks). One function used by every path read from config.
  - `ensure_within(base: Path, target: Path) -> Path`: raise `UnsafePathError` if the resolved `target` is outside `base` or equals `base`.
  - `ensure_not_root(target: Path) -> Path`: raise if `target` is `/`, `Path.home()`, or the mount point of a volume (`os.path.ismount`).
- **Output directories that a step deletes, empties or recreates** (today: `compare.output_dir`; after T2: the trash) go through `ensure_within(base_dir, …)`.
- **Input directories and other `paths.*`** go through `ensure_not_root` only. They may be outside `base_dir` (E18). Do not reject a config that is valid today, except values that resolve to `/`, the home folder or a volume root.
- `core/config_schema.py`: run these checks at load time. The error message names the key and the bad value.
- `step_compare`: replace `rmtree` + `mkdir` + copy with `StagingTransaction(out_dir)` (whole-directory replace), as `CLAUDE.md` already requires.

**Acceptance.**
- `compare.output_dir` = `"."`, `".."`, `"/"`, `"~"`, `"/tmp/x"` (absolute, outside), and a symlink to outside: config load fails, nothing is touched. A valid subfolder runs.
- `paths.videos_dir` outside `base_dir` (as in `config.yaml.example`) still loads. `paths.videos_dir: "~"` and `"/"` fail.
- A sentinel file next to `base_dir` survives every rejected case.
- `config.yaml.example` loads without error (test).

### T5. Confirmation inside `OriginalCleaner.process_file`

**Problem.** E3.

**Do.** `process_file` in NORMAL mode returns `"not_confirmed"` and touches nothing when `self._confirmed` is false. Add the label to `STAT_LABELS` (`core/progress.py`).

**Acceptance.** `OriginalCleaner(mode=NORMAL, confirmed=False).process_file(x)` leaves `x`. Same through `run_parallel`.

---

## P1: Test isolation and run context

### T6. Isolate the whole test session from the real machine

**Problem.** E13.

**Do.** In `tests/conftest.py`, one `autouse` fixture applied to every test:
- `EMUPIPELINE_CONFIG` → a minimal config inside `tmp_path`;
- `HOME` and `XDG_*` → temp dirs;
- `chdir` to a temp dir;
- `ConfigLoader._instance = None` before and after the test (until T13b removes it);
- remove every handler that `core/logger.py` attached to a file, before and after the test.

Also remove the `<repository root>/config.yaml` fallback from `core/config.py` (it only makes sense for a source checkout, and it is the path the leak used). `cwd/config.yaml` and `EMUPIPELINE_CONFIG` stay. Update `README.md` ("How the program finds `config.yaml`").

**Acceptance.** `tests/test_isolation_guard.py`: before the session, write a `config.yaml` into the working directory **and** into the repository root (restore any existing file at the end), both pointing to a sentinel folder. After the full suite, the sentinel is still empty (check in a session finalizer).

### T13a. Run context: one config snapshot and one `run_id` per execution

**Problem.** T2 needs a `run_id`; T2, T3 and T8 add config keys. If they read the singleton, T13b must rewrite them later.

**Do.**
- New `core/run_context.py`: frozen dataclass `RunContext(run_id: str, config: ConfigSchema, base_dir: Path)`.
- `Pipeline` creates one `RunContext` per `run()` and passes it to each step (`make_step` passes `context=` when the constructor accepts it). `BaseProcessor` exposes `self.context`; when a step is built without one (old tests), it builds one from the current config.
- New code in T2, T3, T8 reads settings from `self.context.config`, never from `cfg`.

**Acceptance.** Test: two `Pipeline` runs get different `run_id`s; all steps of one run see the same `run_id` and the same config object, even if `/api/config/reload` happens during the run.

---

## P2: Discard and verify

### T2. Trash instead of delete

**Problem.** Clean, Compress, Optimize, Convert and Organize call `unlink()` or replace user files in place (E16). `ExecutionMode` protects planning; the real run cannot be undone.

**Do.**
- New `core/trash.py`, the only module that discards user files:
  - `discard(path, *, step, reason, run_id) -> Path`.
  - **Trash location (D1, per volume):** `<volume root of path>/.emupipeline-trash/<run_id>/<path relative to that volume root>`. The volume root is the mount point that holds `path` (walk up with `os.path.ismount`). If that folder is not writable, fall back to `<directory of path>/.emupipeline-trash/<run_id>/<file name>`. Never copy a discarded file to another filesystem.
  - Move with `os.replace` (same filesystem by construction). If it raises `OSError(EXDEV)` anyway (bind mounts, overlay), stop the step with an error. Do not fall back to copy.
  - Append one JSON line to `<that trash>/<run_id>/manifest.jsonl`: `source`, `trash_path`, `step`, `reason`, `sha256`, `size`, `time`.
  - Also record the trash folder in the machine-local index `<base_dir>/.emupipeline/trash-index.jsonl` (`run_id`, trash folder, time), so `trash list` finds trashes on every volume.
  - If `safety.delete_mode: permanent`, delete, and still write both lines.
- **In-place replacement is a discard (E16).** Add `atomic_write(dest, *, discard_existing: Callable | None)`. When `dest` exists and the caller passes `discard_existing`, the old file goes through `discard` just before the final `replace`. Every step that may write over an existing user file passes it (Optimize, Organize copy mode).
- Replace every user-file `unlink`/`rmtree`/`os.remove` in `steps/` with `discard`. Temporary files the step created itself keep using `atomic_write`/`StagingTransaction` cleanup.
- CLI: `emupipeline trash list`, `emupipeline trash restore <run_id> [--dry-run]`, `emupipeline trash purge --older-than <days>`. Restore refuses to overwrite an existing file and reports it. `list` shows size per run and per volume.
- Config: `safety.delete_mode: trash | permanent` (default `trash`).
- Panel and terminal summary: "N arquivos na lixeira (X MB). O espaço só é liberado ao esvaziar a lixeira: `emupipeline trash purge`." The space-saved line of Optimize/Compress shows both numbers: saved after purge, and saved now.

**Acceptance.**
- For each destructive step: NORMAL run → files in trash + manifest → `trash restore` → byte-identical originals back (compare SHA-256).
- Optimize with a `.mp4` source: the original is in the trash, not overwritten.
- A file on a second mounted volume (use a `tmpfs` or loop mount in an integration test, or mock `os.path.ismount` in a unit test) goes to that volume's trash.
- Mocked `os.replace` raising `OSError(EXDEV)` → step error, source untouched.
- `trash purge` removes only runs older than the limit, on every volume in the index.

### T3. Verify the replacement before discarding the original

Split in three PRs: T3a, T3b, T3c.

**Problem.** E2, E4, E5, E6. Success is judged by file size or exit code.

**T3a: verify module + Clean.**
- New `core/verify.py`, one function per format, each returns `Verified` or `Failed(reason)`:
  - WebP/PNG/JPEG: `Image.open(p).verify()`, then reopen and `load()`. If Pillow is missing, Clean refuses to run (error), it does not fall back to the size test.
  - Video: `ffprobe -v error -show_entries format=duration` succeeds, and duration differs from the source by ≤ 1 s. If the source has no duration, require only that `ffprobe` succeeds and finds one video stream.
  - CHD: `chdman verify -i <file>`.
  - RVZ: `dolphin-tool verify -i <file>`. **First confirm this subcommand exists in the version the manifest installs.** If not, stop and ask.
  - CSO/ZSO: only with `compress.verify_level: full`: decompress to a temp file and compare SHA-256 with the source. Default `basic` = header check + size > 0.
- Clean: replace `is_valid_webp` (size test) with `verify.image()`. Keep `MIN_WEBP_BYTES` only as a fast pre-filter.
- Fixtures in `tests/fixtures/`: valid PNG, valid WebP, WebP truncated at 60 bytes. Clean keeps the PNG whose WebP is truncated.

**T3b: two-phase write in Compress and Optimize.**
- Write to a partial file **that keeps the final extension**: `<stem>.partial<suffix>` (e.g. `game.partial.chd`). Some tools choose the format from the extension; `game.chd.partial` is not allowed.
- Verify, then `os.replace(partial, dest)`. On failure, delete the partial file and keep the original.
- Compress: success = exit 0 **and** the partial file exists **and** `Verified`. Fix E4: no output file → `error`, originals kept.
- The original goes to `discard` (T2) only after `Verified`.
- At the start of each step, delete stale `*.partial.*` files and stale `.tmp_*` files left by `atomic_write` in the step's output folders (both are created only by this program).

**T3c: `--reverify`.**
- `skipped_exists` ignores partial files. New flag `--reverify`: run `verify` on existing destinations and redo the failed ones.

**Acceptance.**
- Unit tests (mocked tools): exit 0 + `verify` fails → original intact, partial gone, stat `error`.
- Exit 0 + no output file (E4) → `error`, originals kept.
- Simulated crash: a leftover partial file → next run redoes the file.
- Integration (CI job with the tools): one small CHD round trip with `chdman verify`.

### T4. Organize: plan first, then place

**Problem.** E7.

**Do.**
- Split `organize_images` in two phases inside `run()`:
  1. **Plan:** match every source image (in parallel is fine). Collect candidates per destination: `(dest, source, match_type, score)`.
  2. **Decide (D3):** per destination keep one candidate: exact beats fuzzy; between fuzzy, the higher score wins; ties go to the source path in sort order (deterministic).
  3. **Place:** one writer per destination. Create the link/copy as a temporary sibling, then `os.replace`. In copy mode an existing file goes through `discard` (T2).
- Record how each destination was placed in one sidecar per output folder: `<output folder>/.emupipeline-placements.json` (`file name` → `match_type`, `score`, `source`, `run_id`). Write it with `atomic_write`.
- Rule against earlier runs (using the sidecar):
  - an exact match replaces a destination placed by a fuzzy match (fixes the "blocked forever" case);
  - a fuzzy match replaces only a fuzzy placement with a lower score;
  - never replace an exact placement or a file the sidecar does not know (untracked). Count `skipped_better_match` / `skipped_untracked`.
- `AuditEntry` and the per-file report get structured fields `match_type` and `score`. The audit HTML lists exact and fuzzy separately, with score.
- Config `organize.fuzzy_action: place | report_only` (default `place`).

**Acceptance.** Tests:
- same run, exact and fuzzy for the same destination (run with 8 threads, repeat 20 times) → exact always wins;
- earlier exact, later fuzzy → exact kept;
- earlier fuzzy 0.85, later fuzzy 0.92 → replaced; earlier 0.92, later 0.85 → kept;
- earlier fuzzy, later exact → replaced;
- untracked file → kept;
- `report_only` → nothing written, audit lists the matches.

### T8. Circuit breaker for batches

**Problem.** A batch continues to the end when every file fails (missing codec, wrong binary).

**Do.**
- Put the breaker in `core/progress.ProgressTracker`, which both paths use (`run_parallel` and `begin_files/record_file/end_files`).
- Count only **attempted** files: results that are not skips (`is_skip()`), not `dry_run`, not `audit_recorded`. Skips must not dilute the error ratio.
- Rule: stop after `max_consecutive_errors` (default 10) consecutive attempted errors, **or** when errors ≥ `max_error_ratio` (default 0.20) of attempted files with at least `min_errors` (default 3) errors.
- Report the triggering file to the progress/panel **before** the breaker check.
- On trip: cancel pending futures (in a custom loop: stop the loop), log one ERROR line that names the rule and the counts, set the step state to `error` with `error = "aborted_by_breaker: …"`, add `aborted_by_breaker: true` to the step metrics. The Pipeline then follows `stop_on_error` as for any error.
- Config per step under `safety.breaker` (defaults above), read from `self.context.config` (T13a).

**Acceptance.** Tests: 10 consecutive errors stop; 2 errors in 5 attempted files do not; 3 errors in 10 attempted files stop (30 %); 3 errors among 100 skipped + 20 attempted files do not (15 %); the triggering file appears in the progress events; the step state is `error`.

### T7. Convention tests for the rules in `CLAUDE.md`

**Problem.** The rules in `CLAUDE.md` have no test. A rule without a test drifts.

**Do.** `tests/conventions/test_rules.py`, using `ast`, not regex. One test per rule:

| Rule | Check |
|---|---|
| No `print` | No `print(` call in `core/`, `steps/`, `catalog/`, `tools/` except `*/cli.py`. |
| Discard only through trash | `unlink`, `rmtree`, `os.remove`, `os.rmdir`, `Path.replace`/`os.replace` appear in `steps/` only on paths the step created itself, listed in an explicit allow-list with a reason per entry. Outside `steps/`: only `core/trash.py`, `core/transaction.py`, `tools/installer.py` (its own staging) and the allow-list. A call to `atomic_write` on a destination that may exist must pass `discard_existing` (T2). |
| External programs through `tools.locate` | No `shutil.which(` and no string literal equal to a manifest binary name used as `cmd[0]` in `steps/`. |
| No `cfg` at module level | No top-level `from emupipeline.core.config import cfg` outside `cli.py`. |
| Mode guard before I/O | In each `process_file` of a step with `meta.destructive=True`, the first `mkdir`/`write_*`/`open(..., "w")`/`discard` call comes after an `if` that reads `self._mode`. |
| Destructive steps tested in 3 modes | New field `StepMeta.destructive: bool`. For each step with `True`, its test file contains `ExecutionMode.DRY_RUN` and `ExecutionMode.AUDIT`. |
| Stats only through `update_stat` | No assignment to `self._stats` in `steps/` (today `step_compare.py:63` does it: fix it). |
| Suppressions have a reason | Every `# noqa` and `# type: ignore` has a reason on the same line, after `—` or ` - ` (the project already uses `—`). Fix the 24 that have none (E19). |

Set `destructive=True` on clean, compress, optimize, convert, organize, compare, and any other step that writes, moves or deletes user files.

**Acceptance.** For each rule, the PR body shows one temporary violation making its test fail (log), then the clean run.

---

## P3: Supply chain and release

### T11. Reproducible CI and a release binary that is really tested

**Problem.** E10, E11.

**Do.** Each item is its own commit.
1. All jobs install with `uv sync --frozen` and the right extras. No `pip install` with open ranges. PyInstaller added to the `dev` extra with an exact version (so it is in `uv.lock`).
2. Pin igir: `npm install -g igir@<exact version>`; print `ffmpeg -version` and the `chdman` version in the job log.
3. Ruff: add `S`, `BLE`, `C90`, `PLR0911`, `PLR0912`, `PLR0913`, `PLR0915` to `select`; `max-complexity = 10`; `max-branches = 12`, `max-statements = 50`, `max-args = 6`, `max-returns = 6`. `per-file-ignores`: `"tests/**" = ["S101", "S105", "S106", "S603", "PLR2004"]`. Every other ignore is per line with a reason (T7). Fix the 87 findings (E19) in separate commits per rule family. For `S314` (`xml.etree` on DAT files): do **not** add `defusedxml` (new runtime dependency); add `# noqa: S314 — expat does not resolve external entities (Python ≥ 3.7.1); DATs are local files`.
4. PyInstaller: add `--collect-submodules emupipeline` (fixes E11) and `--copy-metadata emupipeline` (needed by T12).
5. Binary smoke test, all must pass:
   - `./emupipeline --version` equals the package version;
   - `./emupipeline --list-steps` lists **every** step that `--list-steps` lists in the dev install (compare the two lists in the job; an empty list fails);
   - `./emupipeline --step <n> --dry-run` on a small fixture folder exits 0;
   - `./emupipeline tools doctor` exits 0;
   - start `--web --no-browser --port <p>` in the background; `curl /api/info` returns 200 and `curl /api/steps` returns a non-empty `steps` list; then stop it.
6. New weekly workflow `audit.yml`: `uv export --frozen | pip-audit -r /dev/stdin`.

**Acceptance.** All jobs green. `CHANGELOG.md` records E11 as a fixed defect ("o binário de release não tinha nenhum step").

### T12. One source for the version

**Problem.** E9.

**Do.** Keep the version only in `pyproject.toml`. `__init__.py`: `__version__ = importlib.metadata.version("emupipeline")`, with a fallback to `"0+unknown"` when the metadata is missing. The binary has the metadata through `--copy-metadata` (T11.4). `cli.py:251`: `version=f"%(prog)s {__version__}"`.

**Acceptance.** Test: `__version__` equals the `pyproject.toml` value. On a tag build, the tag equals `v` + `__version__`. The binary smoke test (T11.5) checks the same value.

### T9. Pinned, verified tool installs

**Problem.** E12.

**Do.**
- `tools/manifest.py`: each `ToolSpec` gets `pinned_version` and `pinned_sha256` per platform asset. Record in a comment how you got each hash (release page, checksum file, npm `integrity`, or computed from the downloaded file).
- **Sources that cannot be pinned as they are today** — check first, and stop and ask if confirmed:
  - ffmpeg: BtbN publishes rolling `latest`/`autobuild-*` releases. Check whether old autobuild releases are removed. If they are, a pinned hash breaks when the build is removed: propose another versioned source (for example a static build with fixed version URLs) before you change the manifest.
  - ImageMagick: the HTML index lists only the current version. Use the versioned archive URL if one exists; otherwise propose an alternative.
  - npm packages (chdman, maxcso, dolphin-tool), igir, 7-Zip, waifu2x, Real-ESRGAN: fixed versions exist; pin them.
- `install` and `update` default to the pinned version. New flag `--latest` (CLI) and a checkbox in the panel ("Versão mais nova, não testada").
- With `--latest`: use the published checksum when it exists. If none exists, **refuse** unless `--allow-unverified` is also given. Record the SHA-256 of what was installed in `<tools root>/tools.lock.json`.
- `tools doctor` shows, per tool: pinned version, installed version, and "não testada" when they differ.
- Panel: `--allow-unverified` is not offered in the panel. Terminal only.

**Acceptance.**
- Tests (mocked network): default install fetches the pinned asset; hash mismatch → install refused and staging removed; `--latest` without published checksum → refused; with `--allow-unverified` → installed and lock written.
- `tools doctor` output test for "pinned = installed" and "differs".

### T10. Replace the `pickle` cache with SQLite

**Problem.** E8. Anyone who can write next to the DAT runs code when the cache loads. The partial-content key can miss a change in the middle of a large DAT.

**Do. (D6)**
- Cache in SQLite (stdlib `sqlite3`) at `<base_dir>/.cache/dat-cache.db`, one row set per DAT, keyed by the SHA-256 of the **full** DAT content. `PRAGMA user_version` for the cache schema; a newer cache schema is ignored (rebuild), never an error.
- `DatMaster` receives the cache location from `RunContext` (T13a), not from the DAT path.
- Old `.pickle` files are never opened. If one exists next to the DAT, log one INFO line suggesting its removal.
- `metrics.json` and the audit report record the DAT identity used: file name, header version, SHA-256.
- Optional, only if it is simple: reuse the table layout of `catalog/dats.py`. Do not make the steps depend on `catalog.db`.

**Acceptance.** `grep -rn "pickle" src/emupipeline/core` returns nothing. Test: a planted `.pickle` next to the DAT is not opened (mock `open` and assert). Test: changed DAT content (in the middle of a > 10 MB file) → cache miss; same content, new mtime → cache hit. Test: the load time of a cached 40 000-game DAT is not worse than today's pickle by more than 2× (record both in the PR).

### T15. Web panel hardening

**Problem.** E15, E17.

**Do.**
- Middleware: for any non-`GET`/`HEAD` request, if an `Origin` header is present and is not `http://127.0.0.1:<port>`, `http://localhost:<port>` or `http://[::1]:<port>`, return 403. Requests without `Origin` (CLI, curl) stay allowed.
- **Before the CSP (E17):**
  - Ship the two fonts (Exo 2, Share Tech Mono, both SIL OFL) as `woff2` files in `web/ui/fonts/` with their license files, and load them with `@font-face`. Remove the Google links. The panel then works offline.
  - Replace every `style="…"` attribute and every `setAttribute("style", …)` with classes or CSSOM (`el.style.width = …`), which CSP allows.
- Response headers on every response (including errors): `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`. No `'unsafe-inline'`.
- Keep `TrustedHostMiddleware`.

**Acceptance.** Tests: `POST /api/cancel` with `Origin: https://evil.example` → 403; with loopback origin → 200; without origin → 200. Headers present on 200, 404 and 500. A Playwright test opens the panel, starts a dry run, and fails on any console error or CSP violation. `grep -rn "googleapis\|gstatic" src/emupipeline/web` returns nothing.

---

## P4: Maintainability

### T13b. Inject configuration; remove the singleton

**Problem.** Three traps in `CLAUDE.md` exist only because `ConfigLoader` is a process-wide singleton (import-time failure, `Lock` not picklable for `ExecutorType.PROCESS`, tests must reset `_instance`).

**Do.**
1. `load_config(path) -> ConfigSchema`, a pure function. `ConfigSchema` becomes frozen (pydantic `frozen=True`).
2. Steps read configuration only from `self.context.config` (T13a). `BaseProcessor` no longer imports `cfg`.
3. Only `cli.py`, `web/server.py`, `catalog/cli.py` and `tools/cli.py` load the config. `/api/config/reload` builds a new `ConfigSchema` for the next run; a running job keeps its own.
4. Keep `cfg` as a deprecated shim for one release (emits `DeprecationWarning`), then remove it.
5. Add `schema_version` to `config.yaml` (D5: the file stays YAML). The loader migrates older files in memory and logs what changed; a newer `schema_version` is refused (same policy as `catalog/db.py`).
6. Remove the three singleton traps from `CLAUDE.md`; add a test that runs one step with `ExecutorType.PROCESS`.

**Acceptance.** No `ConfigLoader._instance` in code or tests (except the shim). The `PROCESS` test passes. T7's "no module-level `cfg`" test still passes.

### T14. Coverage that means something

**Problem.** E14. The gates proposed in v1 already pass today.

**Do.**
- Remove `*/cli.py` from `omit`. Keep `--cov-fail-under=75` overall (passes today at 95 %).
- Add CI gates on the new safety modules: `coverage report --include='src/emupipeline/core/{paths,trash,verify,run_context}.py' --fail-under=100` (branch coverage is already on).
- Raise `src/emupipeline/cli.py` from 57 % to ≥ 80 % with argument-parsing tests.

**Acceptance.** All gates green in CI.

### T16. Close the order: documentation

**Do.**
- `CLAUDE.md`: remove the singleton and `pickle` traps; add the new rules (trash, verify before discard, path guard, plan-then-place for images, breaker, pinned tools, Origin check, run context), each with the name of the test that enforces it. Do not write test counts or coverage numbers in `CLAUDE.md`.
- New `docs/DECISIONS.md`: one entry per decision D1–D6 plus fuzzy threshold 0.80, `MIN_WEBP_BYTES`, `verify_level` default, breaker limits. Format: decision, reason, date, what would reopen it.
- `README.md` (ASD-STE100 style, as today): trash per volume, restore and purge, "space is freed only after purge", `--reverify`, `--latest`/`--allow-unverified`, new `safety.*` keys, config lookup order (T6).
- `CHANGELOG.md`: one entry per task.
- `config.yaml.example`: new keys with comments.

**Acceptance.** A new user can recover a deleted file using only the README.

---

## Out of scope

- New steps, new formats, new panel screens beyond the trash summary line.
- A restore button in the panel.
- Authentication for the web panel (it binds to loopback).
- Changes to catalog identification logic.
- Moving `config.yaml` to SQLite (D5).
- Windows or macOS support.

## Definition of Done

- [x] T0–T16 done in order, CI green. *Deviation: one branch, one commit series per task (no `main`, no PRs).*
- [x] No user file is deleted or overwritten without a verified replacement, and every discard is restorable (default config), without copying data to another disk.
- [x] No `rmtree` outside a validated path. No `pickle`.
- [x] CI installs only from `uv.lock`; the release binary passes the full smoke test (with all steps). *Partial: ffmpeg, ImageMagick and igir not pinned.*
- [x] The test suite cannot read or write the developer's real `config.yaml` paths.
- [x] Every safety rule in `CLAUDE.md` names the test that enforces it.

## Order and size

| Order | Task | Size |
|---|---|---|
| 0 | T0 (CI on `main`) | S–M |
| 1 | T1, T5 | S each |
| 2 | T6 | S |
| 3 | T13a (run context) | S–M |
| 4 | T2 | L |
| 5 | T3a, T3b, T3c | M each |
| 6 | T4, T8 | M each |
| 7 | T7 | M |
| 8 | T11, T12 | M, S |
| 9 | T9, T10 | M each |
| 10 | T15 | M |
| 11 | T13b | L |
| 12 | T14, T16 | S, S |

---

## Changes from v1

| Area | v1 | v2 | Why |
|---|---|---|---|
| E4 | exit 0 is the only test | adds: no output file still counts as success and deletes originals | found during validation |
| E6 | truncated video replaces original | precise: in-place only for `.mp4` sources | checked code |
| E7 | fuzzy can replace exact via overwrite | real cause: thread race at line 128, plus the "blocked forever" case | `overwrite` is `false` by default |
| E11 | "likely" | proven, and the fix proven | built the binary |
| E13 | cwd fallback | also the repository-root fallback; leak proven through the logger | sentinel test |
| E14 | gates to reach | gates already pass; measured numbers | measured |
| E16–E20 | — | new: in-place replace, fonts/inline styles, paths outside `base_dir`, ruff count, CI triggers | found during validation |
| D1 | trash under `base_dir` | trash per volume; space freed only after purge | external disks, small SSD on the Deck |
| D5, D6 | — | YAML for config; SQLite for machine-local state; JSON next to user files | owner question "why YAML if we have SQLite" |
| T0 | — | new: merge base to `main` so CI runs | E20 |
| T1 | validate all `paths.*` with `ensure_within` | `ensure_within` only for dirs a step deletes; `ensure_not_root` for inputs; `expanduser` defined | v1 rejected `config.yaml.example` |
| T2 | `unlink` only; cross-fs copy | in-place replace is a discard; never copy across disks | E16, D1 |
| T3 | `<dest>.partial` | `<stem>.partial<suffix>`; E4 fix; `.tmp_*` cleanup | tools read the extension |
| T4 | tmp + replace, sidecar rule | plan → decide → place; exact replaces earlier fuzzy | race in E7 |
| T6 | env, HOME, cwd, singleton | also logger file handlers; remove repo-root fallback | E13 |
| T8 | ratio of processed files | ratio of attempted files; step state defined | skips diluted errors |
| T9 | pin everything | check ffmpeg and ImageMagick sources first | rolling builds |
| T10 | gzip JSON | SQLite, full-content hash | D6 |
| T11 | — | `--copy-metadata`; S314 handled without new dependency; smoke test uses `--list-steps` and `/api/steps` | T12 needs metadata; rule 7 |
| T13 | one task at the end | split: T13a run context early, T13b singleton removal late | avoid rework in T2/T3/T8 |
| T14 | gates 90 % | gates already pass; 100 % on new safety modules; `cli.py` ≥ 80 % | E14 |
| T15 | CSP with optional `unsafe-inline` | self-hosted fonts, no inline styles, Playwright CSP check | E17 |
