# WORK ORDER EVS-WO-002: Image post-processing with ImageMagick

| Field | Value |
|---|---|
| Repository | `rtasistemas/evs` (EmuPipeline) |
| Base | branch `claude/attachment-system-analysis-61kuma`, commit `e9c7bdc` (2026-12-04), after EVS-WO-001 |
| Audience | EVS developer, and a coding agent working under the developer |
| Language | Code, commits and this order in English. `CLAUDE.md`, `CHANGELOG.md`, `docs/DECISIONS.md` and the UI stay in Portuguese. |
| Execution order | Follow the table "Order and size" at the end. Do not start a row before the previous row is merged. |
| Version | v1 (2026-12-04) |
| **Status** | **Encerrada sem execução (2026-12-04).** Substituída pela [EVS-WO-003](EVS-WO-003.md): o dono definiu o princípio "uma ferramenta por função, sem fallback" (Pillow sai, ImageMagick fica; um upscaler só). As frentes de imagem desta ordem foram reescritas lá sobre esse princípio. |

## Resumo (pt-BR)

**Tema:** pós-processamento de imagens com ImageMagick.

**Status:** encerrada sem execução. Você definiu o princípio "uma ferramenta por função, sem fallback", e o trabalho foi reescrito na EVS-WO-003.

**Goal.** Today the project uses images for three things only: convert to WebP, check that the WebP decodes, and apply one fixed sharpen filter after the upscale. This order adds six capabilities, all built on ImageMagick:

1. **Triage**: measure each image (size, blank, blur, pixel art, duplicate) and decide what it needs.
2. **Presets**: named chains of post-processing operations, with a before/after preview in the panel.
3. **Normalize for the frontend**: same size and aspect per media type, transparent logos, variants per screen.
4. **Restore old images**: color, contrast, noise, skew, scanner borders.
5. **Composites** ("mix" images: box + screenshot + logo), if the frontend does not already make them.
6. **Newer formats** (AVIF, JPEG XL), if the frontend shows them.

The safety rules of EVS-WO-001 stay in force: no user file is replaced without a verified replacement, and every replaced file goes through `self.discard`.

---

## 0. Rules for whoever executes this order

1. Read `CLAUDE.md` and `docs/DECISIONS.md` first. All rules of EVS-WO-001 stay in force: `ExecutionMode` guards before any I/O, `Pipeline` is the only executor, external programs only through `tools.locate`, discards only through `self.discard`, verify before discard.
2. **Check the evidence first** (section 1). If a fact is false on your base, **stop and report it**.
3. **One task = one commit series with the task id in the message** (`feat(imaging): … (WO-002 T2)`). If the developer asks for PRs, one PR per task.
4. **Test first for every defect.** Write the failing test, see it fail, fix, see it pass.
5. All existing tests keep passing. Do not delete, skip or weaken a test.
6. **Never call real `magick`, `waifu2x` or `realesrgan` in a unit test.** Mock `subprocess`. Real tools only in `tests/integration/`, with the pinned version.
7. **Test images are synthetic.** Generate them in the test or commit small files made for the test (gradients, noise, checkerboards, drawn shapes, generated pixel art). **Never commit real box art, screenshots or logos**: they are copyrighted.
8. **Stop and ask the developer** before you:
   - change the output of an existing step for an existing `config.yaml`;
   - write over a user image by default (see D9);
   - delete or hide any image because of a triage result (see D11);
   - add a runtime dependency this order does not name;
   - pass a user string to `magick` as an argument (see D8).
9. Before each commit series, run `.github/scripts/coverage_gates.sh` after the test suite, plus ruff, ruff format and mypy.
10. Update `CLAUDE.md`, `README.md` (ASD-STE100 style), `CHANGELOG.md` and `config.yaml.example` in the same task when it changes a fact they state.

---

## 1. Evidence at `e9c7bdc` (verify before starting)

| ID | Fact | Where |
|---|---|---|
| E1 | ImageMagick is declared as a tool used by `upscale_images`, but no code calls `magick`. Commit `8c02e68` (2026-06-18) replaced it with Pillow for the sharpen filter. The panel and `tools check` still offer to install it. | `tools/manifest.py:289-310`, `steps/step_upscale.py:125-127` |
| E2 | The sharpen filter converts the ImageMagick spec (`0x1.0+1.0+0.02`) to Pillow values by approximation (`radius = sigma × 2`). The two results were never compared. | `steps/step_upscale.py:127-160` |
| E3 | `upscale.noise` and `upscale.recursive` exist in the schema and in the example config, but the step never reads them. The waifu2x noise level (`-n`) is never passed. | `core/config_schema.py:110-118`, `steps/step_upscale.py` |
| E4 | The upscale counts images with `rglob` (all subfolders) but gives the **folder** to the upscaler (`-i <dir>`). **Unverified:** whether the ncnn tools recurse. If they do not, the step counts subfolder images as processed without processing them. | `steps/step_upscale.py:71-76,103-118` |
| E5 | The upscale has no "already done" check. Each run processes every image again. | `steps/step_upscale.py:71-118` |
| E6 | The upscale `rglob` does not skip dot folders. `BaseProcessor.scan` does (`processor.py:251`). A trash folder inside `upscale_input` (fallback location of D1) would be upscaled. | `steps/step_upscale.py:71-76` |
| E7 | Pillow is an optional extra (`[images]`), but the WebP conversion and the verification before the Clean step need it. Without Pillow the Clean step discards nothing (safe, but silent for the user). | `pyproject.toml:38`, `core/verify.py:83` |
| E8 | ImageMagick has no pinned version. The source (`imagemagick.org/download/linux/`) lists only the current AppImage. **Unverified:** whether the GitHub releases of `ImageMagick/ImageMagick` publish a versioned AppImage (GitHub was not reachable from the environment that wrote this order). | `tools/manifest.py:296-302` |
| E9 | No code measures an image: no resolution check, no blank detection, no blur detection, no duplicate detection. | — |
| E10 | The panel has no image endpoint. The CSP already allows `img-src 'self' data:`, so previews served by the panel itself need no CSP change. | `web/server.py`, `web/security.py:32-36` |
| E11 | **Unverified:** whether the frontend in use (ES-DE) (a) shows AVIF and JPEG XL, (b) already has an offline "miximage" generator, (c) skips hidden folders when it scans `roms/` and `downloaded_media/`. T8 answers these before T9 and T10 start. | — |

---

## 2. Decisions in this order

Add each to `docs/DECISIONS.md` in the task that implements it.

| ID | Decision |
|---|---|
| D7 | **ImageMagick is the engine for image post-processing** (triage, presets, normalize, restore, composite). Pillow stays for the WebP conversion and for the decode check before a discard. Pillow becomes a normal dependency (not an extra). |
| D8 | **Presets are a list of named, whitelisted operations with validated parameters.** The code builds the `magick` argument list. No user string is ever passed to `magick` (no raw `-fx`, `@file`, `msl:`, `url:`, `-script`). Every `magick` call runs with a restrictive `policy.xml` (only the image formats we use; no URL, MSL, MVG, PS, PDF, TXT coders) and resource limits (memory, disk, time, width, height). |
| D9 | **Default output is a new file in a separate folder; the source image is not changed.** Replacing the source is opt-in per preset (`replace_source: true`), and then goes through verify + `self.discard` (D1, D2). |
| D10 | **Image measurements are cached in SQLite** (`state.db`, new table), keyed by the SHA-256 of the content (D6). A changed file is measured again; a moved file is not. |
| D11 | **Triage only reports and routes. It never deletes, moves or hides an image.** Blank images and duplicates appear in a report; the user decides. |
| D12 | **Every triage threshold is a config value**, with a default chosen from a labelled synthetic calibration set in `tests/fixtures/images/calibration/`. The test that checks the defaults names the expected class of each calibration image. |

---

## P0: Foundation

### T0. ImageMagick as a managed, safe tool; Pillow as a normal dependency

**Do.**
1. Move `Pillow` from the `[images]` extra to `dependencies`. Keep the `[images]` extra as an empty alias for one version, so `pip install emupipeline[images]` still works.
2. Check E8. If the GitHub releases publish a versioned AppImage, add a `Pin` for ImageMagick in `PINS_X64` (version + SHA-256 computed from the downloaded file). If not, keep it unpinned and write the reason in `docs/DECISIONS.md` under D4.
3. New module `core/imaging.py`:
   - `run_magick(args: list[str], *, timeout: float) -> CompletedProcess` — the only way to call `magick`. It resolves the binary with `tools.locate`, sets `MAGICK_CONFIGURE_PATH` to a folder with the project `policy.xml` (shipped in the package), and sets resource limits by environment (`MAGICK_MEMORY_LIMIT`, `MAGICK_DISK_LIMIT`, `MAGICK_TIME_LIMIT`, `MAGICK_WIDTH_LIMIT`, `MAGICK_HEIGHT_LIMIT`). Limits come from a new config section `imaging.limits`.
   - `available() -> bool` and a clear error that names `emupipeline tools install imagemagick`.
4. Fix `tools/manifest.py`: `used_by` lists the steps that really call `magick` (none until T2; update it in each task). Description in Portuguese, true to what the tool does.
5. Convention test: no module except `core/imaging.py` calls `magick` (AST, like `test_external_programs_only_through_locate`).

**Acceptance.**
- `pip install emupipeline` (no extra) can convert to WebP.
- `tests/unit/test_imaging.py`: the policy file is passed; limits are passed; a missing binary gives the install hint; `subprocess` is mocked.
- Integration test (real `magick`): the policy refuses `msl:`, `url:` and a PostScript input; a 50 000 × 50 000 image is refused by the width limit.
- `core/imaging.py` at 100 % in `coverage_gates.sh`.

### T1. Fix the existing upscale defects

**Do.** Test first for each.
1. E4: check whether `waifu2x-ncnn-vulkan` and `realesrgan-ncnn-vulkan` recurse into subfolders (integration test with the real tool, or the tool's source code). Then make the count and the processed set identical: either call the tool per folder, or count only what the tool processes. `upscale.recursive` decides which (E3).
2. E3: pass `upscale.noise` to waifu2x as `-n` (valid values: -1, 0, 1, 2, 3; validate in the schema). Real-ESRGAN has no noise flag: log once that the value is ignored for that engine.
3. E5: skip an image whose output exists and passes `verify.image`. `--reverify` checks existing outputs again (same as EVS-WO-001 T3).
4. E6: build the image list with `BaseProcessor.scan` (skips dot folders), not `rglob`.
5. Per-file progress and CSV (`begin_files` / `record_file` / `end_files`), like the other steps.

**Acceptance.** Tests in `tests/unit/test_steps/test_upscale.py`: subfolder image counted only when processed; `-n` in the command for waifu2x; a second run skips done images; a broken output is redone with `--reverify`; a `.emupipeline-trash` folder inside the input is not processed.

---

## P1: Triage

### T2. Read-only triage step

**Do.**
1. New step `image_triage` (manual, `destructive=False`, group "Imagens"). It only reads images and writes a report and the cache (D10, D11).
2. Measurements per image, with one `magick` call per image where possible (`identify -format` with `%w %h %k %[fx:mean] %[fx:standard_deviation]`, plus a Laplacian variance for blur, plus the perceptual hash):

   | Measure | Class | Config key (default from D12) |
   |---|---|---|
   | width, height | `small` if the longer side is under the minimum | `imaging.triage.min_long_side` |
   | standard deviation of luminance | `blank` if under the limit | `imaging.triage.blank_stddev` |
   | Laplacian variance | `blurry` if under the limit | `imaging.triage.blur_variance` |
   | unique colors (`%k`) and hard edges | `pixel_art` if few colors | `imaging.triage.pixel_art_max_colors` |
   | perceptual hash | `duplicate` group if the distance is under the limit | `imaging.triage.phash_distance` |

3. Cache table in `state.db` (bump its schema version with a migration): `sha256`, `width`, `height`, measures, `phash`, `measured_with` (ImageMagick version). A row measured with another ImageMagick version is measured again.
4. Report: CSV in `paths.output_reports` (one row per image: path, classes, measures) and an HTML page with thumbnails of the duplicate groups and blank images (HTML escaped, as in the audit report).
5. Calibration set (D12): synthetic images in `tests/fixtures/images/calibration/` with a `labels.json` (expected classes). Choose the defaults so the set is classified correctly; the test asserts it.

**Acceptance.**
- `tests/unit/test_steps/test_triage.py`: every class from mocked `magick` output; cache hit avoids a second call; a changed file is measured again; DRY_RUN and AUDIT write nothing (not even the cache).
- Integration: the calibration set is classified as `labels.json` says, with the pinned ImageMagick.
- No file in the input folder changes (checksum of the whole folder before and after).

### T3. Route the upscale by triage

**Do.**
1. `upscale.only_if_smaller_than` (default from the calibration: e.g. 640 px long side): images at or above it are not upscaled (counted `skipped_large_enough`).
2. Images classified `pixel_art` are scaled by nearest neighbour (`-filter point -scale <N*100>%`) through `core/imaging.py`, not by the neural upscaler. Configurable: `upscale.pixel_art: nearest | neural | skip`.
3. `blank` images are not upscaled (`skipped_blank`).
4. The triage runs inside the upscale (from the cache) if the user did not run it first.

**Acceptance.** Unit tests for each route; integration test: a generated 32 × 32 sprite scaled ×4 keeps exactly its colors (no new colors appear).

---

## P2: Presets and preview

### T4. Preset engine

**Do.**
1. `core/presets.py`: a registry of operations. Each operation has a name, typed parameters with ranges, and a function that returns `magick` arguments. First set:

   | Operation | Parameters | `magick` |
   |---|---|---|
   | `unsharp` | radius, sigma, amount, threshold | `-unsharp RxS+A+T` |
   | `adaptive_sharpen` | radius, sigma | `-adaptive-sharpen` |
   | `auto_level` | — | `-auto-level` |
   | `auto_gamma` | — | `-auto-gamma` |
   | `contrast_stretch` | black %, white % | `-contrast-stretch` |
   | `modulate` | brightness, saturation, hue | `-modulate` |
   | `white_balance` | — | `-white-balance` (needs ImageMagick ≥ 7.1; check in T0) |
   | `denoise` | strength | `-wavelet-denoise` |
   | `despeckle` | — | `-despeckle` |
   | `deskew` | threshold % | `-deskew` |
   | `trim` | fuzz % | `-fuzz F% -trim +repage` |
   | `resize` | width, height, fit (`inside`, `cover`) | `-resize` with `>` / `^` |
   | `extent` | width, height, gravity, background | `-gravity -background -extent` |
   | `transparent` | color, fuzz % | `-fuzz -transparent` |
   | `nearest_scale` | factor | `-filter point -scale` |
   | `srgb` | — | convert to sRGB with the embedded profile |
   | `strip` | — | `-strip` |

2. Config: `image_presets: {name: [operation, …]}`. Each item is `name` or `{name: {param: value}}`. Validation in the schema: unknown operation or parameter out of range is refused at load, with the field name.
3. Built-in presets (overridable): `nitidez_suave`, `nitidez_forte`, `pixel_art`, `capa_restaurada`, `logo_transparente`.
4. Compatibility: `upscale.unsharp` maps to a one-step preset (`unsharp` with the same values) and `upscale.post_process: true` uses it. The Pillow sharpen path is removed (E2). `upscale.post_preset` selects another preset.
5. New step `image_presets` (manual): applies a preset to a folder. Output to `paths.output_imgs_processed/<preset>/…` (D9). With `replace_source: true`: write to a temporary file, verify (`verify.image` + same aspect unless the preset resizes), then `atomic_write(..., discard_existing=…)`.

**Acceptance.**
- `tests/unit/test_presets.py`: each operation builds the expected arguments; a parameter out of range is refused at config load; no operation can produce an argument that starts with `@`, contains `:` before a path (coder prefix), or is `-fx`/`-script` (property test over all operations and parameter ranges).
- Integration: each built-in preset on a synthetic image gives an output within an RMSE tolerance of a golden file made with the pinned version.
- Three-mode tests for the new step (it is destructive when `replace_source: true`).

### T5. Before/after preview in the panel

**Do.**
1. `POST /api/imaging/preview` with `{preset, image}`: `image` is a path **relative to a configured image folder** (checked with `core.paths.ensure_within`; anything else → 400). The server writes the result into a cache folder under `base_dir/.cache/previews/` (bounded size, oldest deleted first) and returns two URLs.
2. `GET /api/imaging/preview/{id}`: serves only files from that cache folder, by id (no path in the URL).
3. Panel: in the step options of `image_presets` and `upscale_images`, a "Ver prévia" button: pick an image (list from the configured folders), see before and after side by side, with a slider.
4. The preview never writes outside the cache folder. Origin check and CSP from EVS-WO-001 T15 apply (no CSP change: E10).

**Acceptance.** `tests/unit/test_web_server.py`: a path outside the image folders → 400; `..` → 400; a preview id that does not exist → 404; the cache folder never grows over its limit. Browser test (`tests/e2e/test_panel_browser.py`): the preview opens and shows two images.

---

## P3: Frontend output and restoration

### T6. Normalize images for the frontend

**Do.**
1. Config `imaging.profiles`: one profile per media type, for example:
   ```yaml
   imaging:
     profiles:
       covers:      {box: [600, 800], fit: inside, background: none}
       screenshots: {box: [1280, 960], fit: inside}
       marquees:    {trim_fuzz: 5, transparent: auto, box: [800, 300], fit: inside}
     variants:
       deck: 1280x800
       tv:   3840x2160
   ```
2. New step `image_normalize` (manual): applies a profile per folder (mapping folder → profile in config), writes to `paths.output_imgs_normalized/<variant>/…` (D9). `transparent: auto` makes the background transparent only when the four corners have the same color within the fuzz.
3. `srgb` and `strip` always run.

**Acceptance.** Unit tests for the argument lists per profile; integration: a synthetic logo on a white background with a white margin comes out trimmed and with an alpha channel; an image never gets larger than its source unless the profile says `allow_upscale: true`.

### T7. Restoration presets

**Do.**
1. Built-in presets for old images, made from T4 operations: `scan_antigo` (deskew, trim, auto-level, white balance, light denoise), `capa_desbotada` (auto-gamma, contrast stretch, modulate saturation), `jpeg_ruim` (denoise, then light unsharp).
2. For heavy JPEG artifacts, the preset can call the upscaler at ×1 or ×2 with a noise level (waifu2x `-n 2/3`) before the ImageMagick operations. This needs the neural step as an operation type `neural_denoise`, run through the same tool location rules as the upscale.
3. Document in the README which preset to use for which problem, with an example image pair (synthetic) per preset.

**Acceptance.** Integration: on a synthetic image with added noise and a color cast, `scan_antigo` lowers the error against the clean original (RMSE before > RMSE after). The original is unchanged (D9).

---

## P4: Depends on the frontend

### T8. Spike: what the frontend already does (answers E11)

**Do.** Check against the current ES-DE documentation and source, and record the answers in `docs/DECISIONS.md`:
1. Does ES-DE show AVIF? JPEG XL? Which version added it?
2. Does ES-DE have an offline miximage generator? What can it not do that a composite step could?
3. Does ES-DE skip hidden folders and files in `roms/` and `downloaded_media/`? Is there a file that makes it skip a folder?

**Acceptance.** An entry per question with the source (link to the doc or source line). Decide, with the developer, whether T9 and T10 run.

### T9. Composites (only if T8 shows a real gap)

**Do.** New step `image_composite` (manual). Template in config: canvas size, layers (`cover`, `screenshot`, `marquee`, `logo`), each with position, size box, rotation, shadow and rounded corners. Inputs found by game name in the organized image folders. Output to `paths.output_imgs_composite/` (D9). Missing layer: the composite is made without it, or skipped, by config.

**Acceptance.** Integration: a template with three synthetic layers gives an output within RMSE tolerance of a golden file; a game with a missing layer follows the config.

### T10. AVIF / JPEG XL output (only if T8 shows support)

**Do.** `webp`-like option for the normalize and preset outputs: `format: webp | avif | jxl`, with quality. Verification decodes the new format (ImageMagick `identify`, since Pillow may not read JXL).

**Acceptance.** Integration: output decodes; size is smaller than the WebP of the same image at a quality with similar error.

---

## P5: Close the order

### T11. Documentation

**Do.**
- `docs/DECISIONS.md`: D7–D12 and the triage thresholds with the calibration reason.
- `CLAUDE.md`: new rules with their tests (magick only through `core/imaging.py`; presets only from the registry; preview paths only inside configured folders), architecture tree.
- `README.md` (ASD-STE100): triage report and how to read it; presets and how to make one; preview in the panel; normalize profiles; restoration presets and when to use each.
- `config.yaml.example`: all new keys with comments in Portuguese.
- `CHANGELOG.md`: one line per task.

**Acceptance.** A new user can make and preview a preset using only the README.

---

## Out of scope

- Changing the trash location or format (EVS-WO-001 D1). A proposal to keep originals in a folder next to the file is open with the developer and is not part of this order.
- Video post-processing.
- Deleting, moving or hiding images because of triage (D11).
- Scraping or downloading images.
- AI models other than the waifu2x and Real-ESRGAN binaries already managed (no Python ML dependencies).
- Windows or macOS support.

## Definition of Done

- [ ] T0–T8 done in order; T9 and T10 done or closed with the T8 reason; CI green.
- [ ] `magick` is called only from `core/imaging.py`, always with the project policy and limits.
- [ ] No preset, profile or template can make `magick` read a URL, a script or a file outside the input.
- [ ] No user image is changed by default; every replacement is verified and restorable.
- [ ] Triage thresholds come from config, with defaults proven on the calibration set.
- [ ] Every new rule in `CLAUDE.md` names the test that enforces it.

## Order and size

| Order | Task | Size |
|---|---|---|
| 0 | T0 (ImageMagick managed and safe; Pillow normal dependency) | M |
| 1 | T1 (existing upscale defects) | S–M |
| 2 | T2 (triage) | M |
| 3 | T3 (route the upscale) | S–M |
| 4 | T4 (preset engine) | M |
| 5 | T5 (panel preview) | M |
| 6 | T6, T7 (normalize, restoration) | M each |
| 7 | T8 (frontend spike) | S |
| 8 | T9, T10 (if T8 allows) | L, S |
| 9 | T11 (documentation) | S |
