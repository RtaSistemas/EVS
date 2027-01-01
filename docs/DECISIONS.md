# Decisions

The design decisions that the code assumes. Each entry tells what was decided, why, when, and what
would cause a review of the decision. To change a decision, edit its entry (do not delete it) and
name the work order or the pull request.

Origin: work order [EVS-WO-001](work-orders/EVS-WO-001.md). "Owner" is the owner of the project.

---

## D1. A discarded file goes to the trash, on the same disk

> **The location is replaced by D21** (folder of kept files next to the file). The rest is valid.

- **Decision.** By default (`safety.delete_mode: trash`), each file that a step deletes or replaces
  goes to a trash, and you can restore it (`emupipeline trash restore`). The trash is **on the same
  disk** as the file: `base_dir/.emupipeline-trash`, then `XDG_DATA_HOME/emupipeline/trash`, then
  the root of the volume, and last the folder of the file. Nothing is copied to a different disk.
  `permanent` stays available.
- **Reason.** The destructive steps (Clean, Compress, Optimize, Organize with overwrite) deleted
  originals with no way back. A move on the same disk is immediate and needs no free space. A copy
  to a different disk is slow, and it fails on the small SSD of a Steam Deck.
- **Accepted cost.** Disk space becomes free only when the trash is emptied
  (`emupipeline trash purge --older-than <days>`). Each summary of a run tells this.
- **Date.** 2026-12.
- **Review if.** Users have a full disk although they get the message; or the system gets a standard
  trash (freedesktop) that operates on external disks without a copy.
- **Tests.** `tests/unit/test_trash.py`; `tests/conventions/test_rules.py::test_user_files_are_discarded_only_through_trash`.

## D2. The original is discarded only after a check that reads the contents of the output

- **Decision.** ImageMagick decodes each picture fully (any warning is a failure). `ffprobe` checks a
  video (video stream, and the same duration as the source, ±1 s). The `verify` command of its tool
  checks a CHD or an RVZ. For a CSO or ZSO, the header is checked (or the full decompression with
  `verify_level: full`). If the output is not correct, the original stays and the step counts an error.
- **Reason.** "The program stopped with code 0" and "the file has more than N bytes" approved empty
  or cut outputs, and the original was deleted.
- **Date.** 2026-12.
- **Review if.** A tool starts to write its output atomically and to check it.
- **Tests.** `tests/unit/test_verify.py`; `tests/integration/test_compress_real.py`.

## D3. For one destination, the best match wins

- **Decision.** Organize plans all the pictures, decides, and only then puts them in place. Each
  destination gets one candidate: an exact match wins over a close match. Between close matches, the
  highest score wins. If the scores are equal, the first source path in alphabetical order wins. A
  close match never replaces an exact match, or a file that EmuPipeline did not put there (record in
  `.emupipeline-placements.json`).
- **Reason.** With more than one thread, the result depended on which picture came first, and a close
  match could replace an exact match.
- **Date.** 2026-12.
- **Review if.** Organize accepts more than one picture for each game (example: cover and screen).
- **Tests.** `tests/unit/test_steps/test_organize.py::TestPlanDecidePlace`.

## D4. External tools: the version and the SHA-256 are fixed in the manifest

- **Decision.** `emupipeline tools install` installs the version that is fixed in `tools/manifest.py`
  and checks its SHA-256. The newest version needs `--latest`. Without a checksum, the installation
  is refused, unless you use `--allow-unverified` (terminal only; the panel never uses this option).
- **Reason.** "The newest" was different between two computers without a message, and it was not
  possible to check the downloaded file.
- **Current limit.** ffmpeg (BtbN publishes only continuous builds) and igir have no fixed version.
  ImageMagick has one (AppImage 7.1.2-35 from the GitHub releases). Its libwebp has the same code
  section as the Ubuntu package with the correction of CVE-2023-4863 (1.2.2-2ubuntu0.22.04.2),
  checked on 2026-12-04. For igir, use `npm` or `--allow-unverified`.
- **Date.** 2026-12.
- **Review if.** These sources publish fixed versions with a checksum.
- **Tests.** `tests/unit/test_tools/test_installer.py::TestPinnedVersions`.

## D5. The config stays in YAML — **replaced by D23**

- **Decision.** `config.yaml` does not go to SQLite. The file has a `schema_version`. Older versions
  are converted in memory only, and versions newer than the program are refused.
- **Reason.** The config is what the user decides: written by hand, with comments, different on each
  computer, and necessary before the location of a database is known. A database accepts no comments,
  and you cannot edit it in a text editor.
- **Date.** 2026-12.
- **Review if.** The panel becomes the only way to configure the program.
- **Tests.** `tests/unit/test_config.py::TestSchemaVersion`.

## D6. State made by the program: SQLite on this computer; JSON next to the files that travel

- **Decision.** What the program makes and is valid only on this computer goes to SQLite (`sqlite3`
  of the standard library): the DAT cache (`.cache/dat-cache.db`) and the index of the trash folders
  (`.emupipeline/state.db`). What must go with the files of the user stays next to them in JSON: the
  manifest of the trash (`manifest.jsonl`) and the record of the placed pictures
  (`.emupipeline-placements.json`). `catalog.db` keeps its function (an inventory that you can copy
  between computers). Nothing uses `pickle`.
- **Reason.** An external disk that goes to a different computer must have what is necessary to
  restore its files. Loose files of local state (pickle, gzip JSON) were slow to validate, and
  `pickle` runs code when it reads.
- **Date.** 2026-12.
- **Review if.** More than one computer must share the local state.
- **Tests.** `tests/conventions/test_rules.py::test_no_pickle_in_the_package`; `tests/unit/test_dat_manager.py`.

## D7. ImageMagick is the only image engine

- **Decision.** Each image operation (convert, decode to check, measure, filter, resize, crop) goes
  through `core/imaging.py`, which calls the fixed ImageMagick 7 (AppImage `7.1.2-35`, SHA-256 in the
  manifest). Pillow is not in the product and not in the tests. This replaces D7 of WO-002, which
  kept Pillow for the conversion.
- **Reason.** It is the most complete set: color management (lcms), 16-bit HDRI processing,
  perceptual comparison, deskew, trim with a tolerance, noise reduction, AVIF. Pillow has only a part
  of it. One tool for each function (D13).
- **Evidence.** The AppImage operates without FUSE when it is extracted. Its `libwebp` shows `1.2.2`,
  but the `.text` section is the same as in Ubuntu `1.2.2-2ubuntu0.22.04.2`, which has the correction
  of CVE-2023-4863 (checked in T4). Found in T4: a cut JPEG gives only a **warning** and code 0, also
  with `-regard-warnings`. Thus `decode_check` refuses any text on stderr.
- **Date.** 2026-12.
- **Review if.** JPEG XL becomes necessary (the AppImage does not have it).
- **Tests.** `tests/conventions/test_single_source.py::test_no_pillow_anywhere`, `::test_magick_only_in_core_imaging`; `tests/integration/test_imaging_real.py`.

## D8. A preset is a closed list of validated operations

- **Decision.** A preset (from the program or from the config) is a list of operations of a closed
  register (`core/presets.py`). Each operation has typed parameters with a range. The code makes the
  arguments of `magick`; no text of the user gets to it. Each `magick` runs with
  `core/magick/policy.xml` (only PNG, JPEG, GIF, BMP, WebP, HEIC/AVIF; no URL, MSL, MVG, PS, PDF,
  SVG, TXT; `@file` is refused) and with the limits of `imaging.limits`.
- **Reason.** ImageMagick reads scripts and URLs. A free argument from the config would permit them.
- **Date.** 2026-12.
- **Tests.** `tests/unit/test_presets.py::TestNoUserStringReachesMagick` (all the operations at all the limits); `tests/integration/test_imaging_real.py` (the policy refuses MSL/URL).

## D9. The output picture goes to a different folder; the original does not change

> **Replaced by D22** (one folder for each type of media, work in place).

- **Decision.** `image_presets` and `image_normalize` write to a separate folder, with the same tree.
  You can select to replace the original (`imaging.apply.replace_source: true`). Then the new version
  is decoded fully first, and the old one goes to the trash (D1, D2).
- **Date.** 2026-12.
- **Tests.** `tests/unit/test_steps/test_presets.py`, `tests/unit/test_steps/test_normalize.py`.

## D10. The image measures stay in a cache in `state.db`

- **Decision.** The triage keeps the measures (`image_measures`) with the SHA-256 of the contents
  **and** the version of ImageMagick as the key. A changed file is measured again. A moved file is
  not. A new ImageMagick measures all the files again.
- **Date.** 2026-12.
- **Tests.** `tests/unit/test_triage.py::TestStep::test_second_run_uses_the_cache`, `::test_changed_file_is_measured_again`.

## D11. The triage only makes a report

- **Decision.** `image_triage` never deletes, moves, or hides a picture. It makes
  `triage-<date>.csv` and `.html`, and the user decides. The only automatic action that uses the
  triage is the route of the upscale (`upscale.route`, on by default since EVS-WO-004): it skips
  large pictures, and enlarges pixel art with the nearest neighbor.
- **Date.** 2026-12.
- **Tests.** `tests/unit/test_triage.py::TestStep::test_images_are_never_changed`.

## D12. Limits of the triage: values of the config, measured

- **Decision.** Each limit is a key of `imaging.triage`. Defaults:

  | Key | Default | Class |
  |---|---|---|
  | `min_long_side` | 640 | `small` below it (report only; the upscale uses `upscale.max_long_side`, D29) |
  | `blank_stddev` | 0.02 | `blank` below it (deviation of the brightness) |
  | `blur_detail` | 0.45 | `blurry` below it (fine detail ÷ medium detail) |
  | `pixel_art_max_colors` | 256 | `pixel_art`: few colors **and** edges without intermediate tones |
  | `dhash_distance` | 6 | candidates for a duplicate; a comparison of the pixels (16x16) decides |

- **How it was measured.** The test makes a synthetic set (no game art in the repository), and each
  picture has its expected class. Sharpness = RMSE between the picture (gray, up to 512 px) and the
  same picture with a `0x2` blur. The first method (variance of the Laplacian in the HDRI build) gave
  values without a meaning, and it was discarded.
- **Date.** 2026-12.
- **Done again on 2027-01-01** with the art of box3d. The old sharpness (an absolute value) did not
  find blurred covers; a gray photo and a PNG with 256 colors were pixel art; 64 transparent frames
  were one group of duplicates. Sharpness is now the RMSE of the `0x1` blur ÷ the RMSE of the `0x2`
  blur, which does not depend on the contrast. Values in `docs/EVIDENCE.md`, step 15.
- **Review if.** Real pictures get the incorrect class: add the case to the set and adjust.
- **Tests.** `tests/integration/test_triage_real.py::test_calibration_set`.

## D13. One tool for each function, no fallback

- **Decision.** Each function of the project has one specialist. There is no second tool for the same
  function, and no alternative path when the specialist is missing: the step stops and tells how to
  install it. "Two formats, two specialists" (chdman for CHD, maxcso for CSO) is not a duplicate.
- **Reason.** Rule of the owner (EVS-WO-003): the best tool for each task. A fallback does worse work
  without a clear message, and it doubles what must be tested.
- **Date.** 2026-12.
- **Review if.** One function needs two tools for different inputs that no single tool can read (then
  these are two functions).
- **Tests.** `tests/conventions/test_single_source.py`.

## D14. One implementation for each function

- **Decision.** The hash of a file (`core/hashing.py`), the execution of a program (`core/exec.py`),
  the readable size (`core/progress.human_size`), and the search for a program (`tools/locate.py`)
  are in one place only.
- **Reason.** There were 5 copies of the SHA-256, 3 of the size format, and 9 direct calls of
  `subprocess`, each with its own time limit and error handling.
- **Date.** 2026-12.
- **Tests.** `tests/conventions/test_single_source.py`.

## D15. Each test starts red

- **Decision.** A new or changed test runs before the change, and it must fail for the reason that it
  describes. The commit records the failure. When an existing test is written again, a defect is put
  in the code to prove that the test finds it.
- **Reason.** A test that never failed proves nothing. Real example: when `core.exec` replaced the
  `Popen` of ffmpeg, the test "an exit code other than zero is an error" continued to pass, but for a
  different reason (the empty output), not the exit code.
- **Date.** 2026-12.
- **Tests.** Mutation test (`mutmut`) on the safety modules, with a target of zero survivors: `.github/scripts/mutation_gate.sh`, job `.github/workflows/mutation.yml`. In the first round (T15), 370 of 1,231 mutants survived, in modules with 100% line coverage. Three of them were real defects (see the CHANGELOG).

## D16. ES-DE: what it does and what it accepts (study T12/T13)

- **Facts (with their source).**
  - Accepted pictures: only `.jpg`, `.png`, and `.webp` (WebP since 3.4.0, 2025-11). AVIF and JPEG XL are not in the documentation. Extension in lowercase. ([USERGUIDE, "Manually copying game media files"](https://gitlab.com/es-de/emulationstation-de/-/blob/master/USERGUIDE.md), [CHANGELOG 3.4.0](https://gitlab.com/es-de/emulationstation-de/-/blob/master/CHANGELOG.md))
  - Miximage: ES-DE has its own **offline** generator ("Offline generator"). It combines screenshot, marquee, cover, and physical media in 640x480, 1280x960 (recommended), or 1920x1440, as PNG or WebP, for the full collection, without a scraper. It needs one screenshot for each game. ([USERGUIDE, "Miximage settings"](https://gitlab.com/es-de/emulationstation-de/-/blob/master/USERGUIDE.md), [FAQ](https://gitlab.com/es-de/emulationstation-de/-/blob/master/FAQ.md))
  - Hidden folders: `ShowHiddenFiles` is **on** by default (`mBoolMap["ShowHiddenFiles"] = {true, true};` in [`es-core/src/Settings.cpp`](https://gitlab.com/es-de/emulationstation-de/-/blob/master/es-core/src/Settings.cpp)). Only when it is off, `populateFolder()` skips names that start with a period ([`es-app/src/SystemData.cpp`](https://gitlab.com/es-de/emulationstation-de/-/blob/master/es-app/src/SystemData.cpp)).
  - Media folders of a system: 3dboxes, backcovers, covers, custom, fanart, manuals, marquees, miximages, physicalmedia, screenshots, titlescreens, videos. The documentation has no limit of resolution.
- **Decision.**
  - **No AVIF output**: ES-DE does not read it. Output pictures: WebP (conversion), and PNG for a logo that comes from JPEG, BMP, or GIF. A WebP logo stays WebP, which also keeps transparency. A picture that has the correct size is not written again (step 16, 2027-01-01).
  - **No composition step (miximage)**: the specialist exists, and it is ES-DE (D13). EmuPipeline supplies clean parts (`image_normalize`) and ES-DE combines them.
  - **A hidden folder hides nothing in a default ES-DE.** A folder `.emupipeline-*` in the folder of ROMs shows in ES-DE if it has files with the extension of a game. Thus the trash must not be in the tree of ROMs when there is an alternative. The owner decides about the last location of the trash (the folder of the file) and about `.emupipeline-original` next to the ROMs (open from WO-002; see D21).
- **Date.** 2026-12.
- **Review if.** ES-DE starts to read AVIF/JPEG XL, or changes the default of `ShowHiddenFiles`.
- **Tests.** `tests/unit/test_steps/test_normalize.py` (logo as PNG); `tests/integration/test_presets_real.py::test_normalize_logo_comes_out_trimmed_with_alpha`.

## D17. Close title: `difflib` stays (measured, T14)

- **Measurement.** `scripts/bench_fuzzy.py` on the `-listxml` of MAME 0.283 (23,347 titles). The calibration has 1,822 names with intentional errors (typing error, "II"→"2", no subtitle, no "the", one more word), made from the DAT with a fixed seed. The label is the original title. Threshold 0.80.

  | Evaluator | Correct | No answer | Median for each search |
  |---|---|---|---|
  | `difflib` (current: bigram pre-filter + `SequenceMatcher`) | 1586 (87.0%) | 183 | 24.4 ms |
  | `rapidfuzz.fuzz.ratio` in the same pre-filter | 1587 (87.1%) | 182 | 23.5 ms |
  | `rapidfuzz.process.extractOne` without the pre-filter | 1626 (89.2%) | 134 | 2.2 ms |

- **Decision.** `difflib` stays; `rapidfuzz` is not added.
  - Only the score replaced: the classification is the same (1 different case in 1,822), but the time is almost the same, because the Python pre-filter uses most of it. A new compiled dependency for approximately 4% is not worth its cost.
  - `extractOne`: 11 times faster and +2.2 points of correct answers, but it **does not classify the same**. It gets 49 more cases and loses 9 that `difflib` had. Almost all of the 9 are related machines with a similar number (`dendy classic ii` → `dendy classic 1`, `atari 800xl rev` → `atari 800xe`, `hidden catch iii` → `hidden catch 2`). In Organize, this gives a file the name of a different game. The rule of WO-003 T14 permitted a change only without a loss.
- **Date.** 2026-12.
- **Review if.** The time of Organize becomes a problem (24 ms for each file without an exact match), or a score that reads numbers as tokens corrects the 9 losses. Run the script again and compare.
- **Tests.** `tests/unit/test_dat_manager.py` (close search).

## D18. One upscaler: `upscayl-bin` with fixed models

- **Decision.** The neural upscale uses only `upscayl-bin` `20240601-103425` (the maintained fork of `realesrgan-ncnn-vulkan`), with its SHA-256 in the manifest. The folder `models/` of Real-ESRGAN `20220424` (also fixed) is installed with it. `upscale.model` selects the model; `upscale.models_dir` accepts NCNN models of the user. waifu2x and the original Real-ESRGAN binary were removed. Real-CUGAN is not added (a second runtime for the same function).
- **Reason.** One binary runs any NCNN model of the ESRGAN family. NCNN uses Vulkan, which operates on AMD with Mesa RADV (BC-250, Steam Deck). PyTorch models (DAT, HAT, SwinIR) need ROCm, which does not support these chips.
- **Evidence (T6).** The exit code of the binary is not reliable: an unknown model gives code 0, "success", and a bad output; a bad input gives code 0 and no file. Thus the step checks the model (NCNN magic line `7767517`) before, and decodes the output after. Without a GPU: code 255. It operates on lavapipe (Vulkan on the CPU), which the CI uses.
- **Benchmark (CI computer).** `realesrgan-x4plus`: 4.66 s, RMSE 0.0487; `realesr-animevideov3-x2`: 0.94 s, RMSE 0.0580. On the computer of the owner: `emupipeline upscale-bench`.
- **Date.** 2026-12.
- **Tests.** `tests/unit/test_steps/test_upscale.py`; `tests/integration/test_upscale_real.py`.

## D19. Pixel art is enlarged with the nearest neighbor, not with a neural network

- **Decision.** With `upscale.route: true`, a picture of the class `pixel_art` is enlarged by ImageMagick (`-filter point -scale`), never by the model.
- **Reason.** To enlarge pixel art is to resize by an integer. A neural model blurs the sprite and adds colors.
- **Date.** 2026-12.
- **Tests.** `tests/integration/test_upscale_real.py` (sprite 32 px → 128 px with exactly the same 3 colors).

## D20. Restoration: presets selected by the measured error (T12)

- **Decision.** The presets `old_scan`, `faded_cover`, and `bad_jpeg` use contrast **for each channel** (`contrast_stretch` with `per_channel`) and `despeckle`. Until 2027-01-01 it was a 3x3 median: on real art it removed detail and made a usual JPEG worse (values in `docs/EVIDENCE.md`, step 13). White balance, joint auto-level, wavelet, and deskew were removed from them.
- **Evidence.** RMSE against the clean picture, on pictures with intentional damage:

  | Preset | Damage | Nothing | Old preset | New preset |
  |---|---|---|---|---|
  | `faded_cover` | yellow, no contrast | 0.088 | 0.117 | 0.003 |
  | `bad_jpeg` | Gaussian noise | 0.044 | 0.047 | 0.020 |
  | `bad_jpeg` | JPEG quality 8 | 0.040 | 0.045 | 0.036 |
  | `old_scan` | faded + noise | 0.110 | 0.124 | 0.059 |

  The old presets made all of them **worse**. Deskew turns a straight picture by approximately 0.2° and makes the canvas larger. For a scan that is not straight, add `deskew` to your own preset.
- **Date.** 2026-12.
- **Tests.** `tests/integration/test_presets_real.py::test_restoration_gets_closer_to_the_clean_image`.

## D21. The originals stay next to the file, in `.emupipeline-original/`

- **Decision (owner, EVS-WO-004).** Each discarded or replaced file goes to `<folder of the file>/.emupipeline-original/<run_id>/files/<name>`. The folder gets an empty `noload.txt`. This replaces the list of locations of D1 (base_dir, XDG, root of the volume). You can still list, restore, and delete the older runs.
- **Reason.** It is easier to understand and to find: the original is next to the file. The same folder is the same disk, with no special case for an external disk or an SD card.
- **Conditions.**
  - ES-DE shows a hidden folder by default (D16). `noload.txt` tells ES-DE (3.1.0 or newer) not to load the folder.
  - No scan can go into the folder: all the scans use `core.paths.walk_files`, which skips hidden names below the root. Before, 11 loose scans went in, and Compress would compress the kept original again.
- **Accepted cost.** One `.emupipeline-original` folder in each folder with a discarded file. The disk space becomes free only with `emupipeline trash purge`, which also removes the empty folder.
- **Date.** 2026-12.
- **Tests.** `tests/unit/test_trash.py::TestOriginalsFolder`; `tests/conventions/test_single_source.py::test_recursive_walk_only_in_core_paths`; the tests `test_kept_original*` of each step.

## D22. One folder for each type of media; pictures and videos change in place

- **Decision (owner, EVS-WO-005).** `paths.images` (the `downloaded_media` of ES-DE) and `paths.videos` are the only folders of pictures and of videos. Convert, enlarge, presets, normalize, and optimize videos write **in place**; the previous file goes to `.emupipeline-original/` (D21). Exception: Organize pictures reads `paths.images_inbox` and puts the pictures in `paths.images`. Step 14 (clean the originals) was removed: the conversion keeps the PNG. ROMs do not change.
- **Reason.** When the original is kept next to the file (D21), a separate output folder protects nothing more. It only makes copies of files, hides the result from ES-DE, and permits a bad configuration. The owner had one: the output of the upscale contained the input, and all the files were ignored.
- **Conditions.**
  - Do not process two times: `core/done.py` records, for each step, the SHA-256 of the output and the key of the settings. The same contents with the same settings are skipped. Without this, each run would enlarge again: 2× → 4× → 8×.
  - One implementation to write in place: `BaseProcessor.replace_in_place` (write, check, keep the previous file).
  - Configurable reading: `scan.recursive` and `scan.max_depth`.
- **Accepted cost.** Normalize gives the library the size of one device. To change the device, restore first. The space of the kept files becomes free only with `emupipeline trash purge`.
- **Date.** 2026-12.
- **Tests.** `tests/unit/test_done.py`; `tests/unit/test_processor.py::TestInPlace`; `TestNotTwice` in `test_upscale.py`, `test_presets.py`, `test_normalize.py`; `tests/unit/test_steps/test_convert.py::TestInPlace`; `tests/unit/test_config.py::TestOneFolderPerMedia`.

## D23. The configuration is in a database with a history, and you edit it in the panel (replaces D5)

- **Decision (owner, EVS-WO-006).** The configuration moves from `config.yaml` to `~/.config/emupipeline/settings.db` (`EMUPIPELINE_SETTINGS` selects a different one). The panel has a Settings screen made from the schema. The terminal has `emupipeline config show|get|set|unset|history|restore|import|export`. Each save is a version; a restore saves the old version as a new one. `--config` was removed.
- **Reason.** D5 told to review it "if the panel becomes the way to configure". The owner asked for exactly this: configure on the screen, without a file. What D5 protected stays: the explanation of each field is now in the schema (the screen shows it), and the history replaces a commented line.
- **Conditions.**
  - One validation only: the panel, the terminal, and the load use `core.config.parse` (schema + path guards). Nothing incorrect is saved, and the refusal names each field.
  - A save during a run changes only the next runs (`RunContext`).
  - Two tabs: a save tells which version it read. If a different save came first, it is refused (409).
  - Migration: with an empty database, an old `config.yaml` (`EMUPIPELINE_CONFIG` or `./config.yaml`) is imported one time and is not changed. After that it is ignored, with a warning in the log.
  - Other computer or backup: `config export` / `config import` (JSON).
- **Accepted cost.** You cannot comment a line in the file now. The history has who saved each value, and when. `config.yaml.example` was removed.
- **Date.** 2026-12.
- **Tests.** `tests/unit/test_settings.py`; `tests/unit/test_config.py::TestLegacyFile`, `::TestDescriptions`, `::TestRefusalInPlainWords`; `tests/unit/test_config_cli.py`; `tests/unit/test_web_server.py::TestSettings`; `tests/e2e/test_panel_browser.py::test_settings_screen_refuses_saves_and_shows_history`.

## D24. The panel shows what the terminal does, without logic of its own

- **Decision (owner, EVS-WO-007).** All that the terminal does can be done in the panel: kept files (list, restore, delete), `--reverify`, upscale benchmark, triage with thumbnails, and catalog. The panel has no logic of its own: it calls the same code (`core.trash`) or runs the same command as a subprocess (`web/command_jobs.py`).
- **Reason.** One implementation for each function (D14): what the panel shows is what the terminal would do. The subprocess keeps the server light and the output live. The tools used this method already.
- **Conditions.** A parameter of the browser becomes an argument only after its validation (model, tile, absolute path that exists, device). One command or run at a time. The actions that change files (restore, delete) simulate first and ask for a confirmation. Pictures go through the server (the CSP refuses `file://`), only from `paths.images`, with thumbnails in a limited cache.
- **Accepted cost.** In the panel, the deletion of kept files is near. Thus it shows the space, asks for a confirmation, and "delete all" (0 days) needs its own field in the API.
- **Date.** 2026-12.
- **Tests.** `tests/unit/test_web_server.py::TestOriginals`; `tests/unit/test_web_commands.py`; `tests/e2e/test_panel_browser.py`; `tests/integration/test_triage_browser.py`.

## D25. DATs are downloaded and packed on this computer; an upload needs an order of the owner

- **Decision (owner, EVS-WO-008).** EmuPipeline downloads DATs (FBNeo, libretro, MAME) as it downloads tools, and makes a backup pack of them. The upload to the Internet Archive is not in this delivery.
- **Reason.** DATs change and go away. Each version with its source and its checksum permits you to make an old catalog again. The pack is a usual folder with `MANIFEST.json` and `SHA256SUMS`: `sha256sum -c` can check it.
- **Conditions.** Only GitHub with HTTPS. A file becomes a DAT only after it is read as a DAT. The old version is never deleted. The pack gives no license (each file keeps the license of its authors), and its README tells this. The owner decides to publish, with their account, after a check of the licenses.
- **Accepted cost.** The URLs and the file pattern of MAME were not visible where this was written: `emupipeline dats check` checks them.
- **Date.** 2026-12.
- **Tests.** `tests/unit/test_dats.py`, `test_dats_cli.py`, `test_dats_details.py`, `test_archive.py`, `test_archive_cli.py`.

## D26. `main` is the stable point; each change goes in with a pull request

- **Decision (owner, 2026-12-10).** The branch `main` is the version that operates. The work is on a work branch and goes into `main` with a pull request. Only the owner merges. Nobody pushes directly to `main`.
- **Reason.** Before, there was one branch, and each commit went directly to what the owner uses: no point to go back to, no review, and no comparison between versions. With `main`, "the version of yesterday" exists, and the CI of the pull request is green before the merge.
- **Conditions.** The owner sets the protection of `main` on GitHub (Settings → Branches: require a pull request and the CI checks). The work session has no access to that screen. A `v*` tag publishes a GitHub Release: only by order of the owner.
- **Accepted cost.** One more step (open the pull request and merge) for each delivery.
- **Date.** 2026-12.
- **Tests.** The CI checks of the pull request (`ci.yml`, `mutation.yml`).

## D27. PC only: the program and the panel are not for a Steam Deck or a phone

- **Decision (owner, 2026-12-10).** EmuPipeline runs on a PC (desktop Linux), and the panel runs in a browser on the PC. A Steam Deck and a phone are not targets: no tests, no optimization, and no code for them.
- **Reason.** This is where the owner uses the program. Work on 390 px screens or on the game mode of the Deck has no use.
- **In practice.** Layout checks in the browser use PC window sizes (example: 1920×1080 and a narrow PC window). What exists for other devices (the destination `user` on SteamOS) stays as it is until the owner decides.
- **Date.** 2026-12.

## D28. The binary contains Python 3.13

- **Decision (owner, 2026-12-18: select the most stable Python version).** The release binary (PyInstaller) and the future AppImage use Python 3.13. The package continues to accept 3.11–3.14, and the CI tests the four versions.
- **Reason.** Version 3.13 has more than two years of corrections and no pending change of behavior. Version 3.14 still changes things that the program uses (example: the default filter of `tarfile.extractall`, which broke a test). A user of the binary does not select the Python version: it must be the most predictable one.
- **Review if.** Version 3.14 has the same time of corrections (end of 2027), or a dependency stops its support of 3.13.
- **Test.** `tests/conventions/test_ci.py::test_the_binary_is_built_with_the_stable_python`.

## D29. Nothing is skipped without a message; large for the upscale is more than 4K

- **Decision (owner, 2026-12-30: a large picture is larger than 4K).** The upscale refuses a picture for its size only if its long side is more than 3840 px (`upscale.max_long_side`; 0 = no limit). A picture with almost one color is also enlarged (owner, 2026-12-31). Before, it used the limit of the triage (640 px), which skipped almost all the covers. And each step tells in its summary how many files it skipped, why, and which option changes this. If it skipped all of them, it is a warning. The formats and the folders that were not read are also in the summary.
- **The simulation is the same as the run.** Simulate and audit measure the pictures (read only, without a write to the cache) and count what the real run would do.
- **Cost.** The measure was slow on a large picture (count the colors of 12 MP: 32 s). The size comes from the header and the colors from a sample. The full picture is counted only if the sample has 4096 colors or less.
- **Date.** 2026-12.
- **Tests.** `test_upscale.py::TestRoute`, `::TestSimulationMatchesTheRealRun`; `test_processor.py::TestSkipsAreExplained`; `test_imaging.py::TestColorsOfALargePicture`.

## D30. ROMs: the BIOS always goes, a clone stays when its parent is missing, and the log names what does not go

- **Decision (owner, 2026-12-31).** The BIOS is never filtered. One game for each family, from what the user has: the parent; without it, the best clone (official before hack and bootleg, then the region). Each file that does not go is in the log and in the report, with the reason.
- **Why not the `--single` of igir.** It selects the parent before it reads the folder: a user who had only the clone got none of the two. The step runs `igir report` (read only), selects in `core.romset`, and gives igir a DAT with the selected games.
- **What is removed from the DAT before igir.** ROMs of the BIOS that are again in the games, and the `nodump` ROMs (nobody has them). Without them, igir refused complete zips (6% in a sample of 2,004 games of FBNeo). `--allow-excess-sets`: one more file in the zip does not refuse it. Hidden folders (kept files) are not read.
- **`roms.organize_subfolders`** did nothing. It operates now, off by default (EmuDeck needs the zips in the folder of the system). Schema 6 sets it to off for a user who had it on.
- **Date.** 2026-12.
- **Tests.** `test_igir_real.py` (real igir), `test_rom_manager.py`, `test_romset.py`.

## D31. Catalog and panel: nothing goes away, or is called different, without a message

- **Decision (owner, 2026-12-31).** Correct the 11 silent locks that were found in the catalog and in the panel.
- **Compare.** "Different version" only when the two files were read and have one reading in common. If not, "it was not possible to compare". The full hash of a large file also keeps its quick fingerprint, which is what the other device can have.
- **The `Emulation` folder of EmuDeck.** `bios` does not prove that the folder is the one of ROMs. The old scan of the folder above it goes out of the catalog (only rows of the database).
- **Links.** They are followed, but not if they go to what the scan reads already. A link without its target (SD card removed) prevents the removal, as an unreadable folder does.
- **Default lists.** They stay (media, saves), but the scan tells what it skipped, and `!name` reads a name of the list.
- **Date.** 2026-12.
- **Tests.** `test_scanner.py` (`TestLinks`, `TestWhatIsSkippedIsTold`, `TestErrorsAreRetried`, `TestEmulationFolder`), `test_diff.py`, `test_panel_browser.py::test_catalog_scan_from_the_panel`.

## D32. Steps and commands: the text of the user wins, and each limit is told and configurable

- **Decision (owner, 2026-12-31).** Correct the 14 silent locks that were found in the rest of the system.
- **gamelist.xml.** What is in the file wins over the DAT. The step cannot know who wrote the text (user, scraper, or the step). Thus it replaces only an empty text, the description `Driver: …`, and a picture that does not exist now. Cost: a new genre of catver.ini does not replace the old one; delete the field.
- **Compare.** Equal is the same name and the same contents. Only the files of equal size are read; large folders take more time.
- **Time limits.** They are the same (60 min for each video and each game, 30 for each picture in the upscale, 120 for igir). But now they are fields of the config, in minutes, with 0 = no limit, and the message names the limit. ImageMagick uses `imaging.limits.time` (in seconds). There, no limit is `0`: with `unlimited` it stops immediately.
- **`tools.<id>.path`** is for the main program. A name that does not exist is an error (D13).
- **A folder that does not open** goes through the `on_skip` of `walk_files`, and the step names it.
- **Date.** 2026-12.
- **Tests.** `test_metadata.py::TestTheUserTextWins`, `test_ports.py::TestEditedLaunchers`, `test_compare.py::TestContent`, `test_compress.py::TestWhatIsNotCompressedIsTold`, `::TestTwoDiscsOneName`, `test_optimize.py::TestWhatTheMp4CannotHold`, `::TestTimeLimit`, `test_locate.py::TestConfiguredName`, `test_imaging.py::TestTimeLimit`.

## D33. No file is lost: proved by simulation, and the picture stays the same picture

- **Decision (owner, 2026-12-31).** Simulate all the flows, make sure that nothing is lost, and have no silent lock.
- **The proof.** A collection with files of the user in each folder that a step touches. The program runs as in the terminal, with the real tools. After each step, the SHA-256 of each file must be somewhere on the disk. At the end, a restore brings all of it back. The same with the process stopped before its Nth file operation (audit hook of Python). A review of the code had not found the two losses (steps 1 and 4).
- **Folder made again (step 4).** The mark lists what the program wrote, with size and date. All other files are of the user: refused. Old mark, without the list: only the names that will be written again pass.
- **Animation.** All the image steps leave it out: they write one picture only.
- **Metadata.** `strip` removes all but the color profile. The rotation is applied first. The arguments of the preset did not change, thus nothing is done again.
- **Upscale.** The output must have the exact size and look like the original: a difference of up to 60% of the variation of the original (a picture of one color has an error of 100% or more), with a minimum of 0.05.
- **Video.** The step makes files smaller. A file that does not become smaller stays, and the attempt is recorded.
- **RVZ.** `dolphin-tool verify` gives 0 for a damaged file. The SHA-1 of the disc (`-a sha1`) must be the same as the one of the source. Fixed version: 0.2512.1 (0.2603.4 to 0.2606.2 stop with SIGSEGV in a conversion). The CI runs the real `dolphin-tool` and `maxcso`: with a simulated program, nobody saw that the compression to RVZ did not operate.
- **Date.** 2026-12.
- **Tests.** `test_no_file_loss.py`, `test_image_safety_real.py`, `test_transaction.py::TestReplaceDirectoryKeepsTheUsersFiles`, `test_compress.py::TestSheetWithMissingTracks`, `test_space.py::TestDiskFull`, `test_imaging.py::TestSamePicture`.

## D34. Removed: what deletes permanently, and what is not a function of the program

- **Decision (owner, 2026-12-31).** Of seven proposals, five were removed. Step 3 (validate the romset) and step 11 (Ports) stay.
- **`safety.delete_mode: permanent`.** It was the only option that deleted a file of the user with no way back (changes D1). The space becomes free only with `emupipeline trash purge`. Old runs with permanently deleted files still show in `trash list`.
- **Copy of step 4.** It deleted a folder and made it again: one of the losses of D33. The step only reads. `replace_directory` and the mark `.emupipeline-folder` were removed with it.
- **Step 10 (KPI).** Each step shows its savings already. The number 10 is not used again.
- **Size `deck` of step 16.** PC only (D27). The presets lost their suffix (`normalizar_capa_tv` → `normalizar_capa`; since D41 `normalize_cover`).
- **PyPI.** The owner prefers the binary. The tag makes only the GitHub Release.
- **Config.** Schema 7 removes the fields from a config that had them (the note is in the debug log). Your own preset `<name>_tv` stays in use.
- **Date.** 2026-12.
- **Tests.** `test_config.py::TestRemovedInSchema7`, `test_compare.py::TestOnlyReads`.

## D35. A person fills in only what they use

- **Decision.** No path is mandatory: `paths.*` has a default in `global.base_dir`. Each step declares the inputs that it needs (`StepMeta.needs`). The panel shows what is missing and does not select the step.
- **Reason.** To convert covers, 8 fields on two tabs were mandatory, and 7 steps were selected although they could not run.
- **No silent lock.** A step that is left out tells why. You can still select it (it stops with its own error).
- **Short queue.** `run_parallel` keeps up to 4 files for each worker in the queue. When all of them were sent, the loop read the full list again for each file.
- **Files at the same time.** One for each core, up to 8: each ImageMagick can use 1 GB.
- **Date.** 2026-12.
- **Tests.** `test_config.py::TestDescriptions`, `::TestRefusalInPlainWords`, `test_processor.py::TestLargeBatch`, `test_web_server.py::TestInfo`, `test_panel_browser.py::test_first_run_from_settings_to_undo`.

## D36. The result must show in ES-DE, on the correct game

- **Decision.** The default follows what ES-DE reads, checked in its code: picture in `<media>/<system>/<type>/<name of the ROM>`, and `<path>` relative to the folder of ROMs of the system. A configuration older than schema 8 stays in `subfolders`.
- **Reason.** The steps ended green, and ES-DE showed no games and no covers.
- **Title (`core/titles.py`).** A cover on the incorrect game is worse than no cover. In a close match, a typing error passes; a different number or word does not. The title is also valid without its subtitle, if only one game has it, and with its other name (after ` / `).
- **An unreadable `gamelist.xml` is not changed.** It can have favorites and play counts that exist nowhere else.
- **Pipeline in the terminal.** Input never configured: the step is left out, with a warning. Configured and missing: an error (`core/needs.py`, the same rule as the tag in the panel).
- **Accessibility is a test.** `tests/e2e/browser/keyboard_check.js` goes through the panel with the keyboard only, and with a zoom.
- **The location of the ROM decides.** If the ROM is in the library, the cover follows its subfolder and its file name, not `roms.organize_subfolders`.
- **Checked on ES-DE 3.5.0** (compiled from the official code, virtual screen, 2026-12-31): games, names, covers, clone, ROM in a subfolder, Ports with one item only, folders of kept files not visible. A favorite set in ES-DE stays after step 9. The ROMs and the covers were for the test, and no game was started.
- **Not checked.** A real screen reader.
- **Date.** 2026-12.
- **Tests.** `test_titles.py`, `test_organize.py::TestEsDeLayout`, `test_metadata.py`, `test_config.py::TestSchema8`, `test_cli.py::TestModesAndOptions`, `test_panel_browser.py::test_everything_works_from_the_keyboard_and_zoomed`.

## D37. The person selects the sequence; the program gives a warning

- **Decision (owner, 2027-01-01).** Configurable steps and sequence, with favorites.
- **Sequence.** Each step declares its recommended position (`StepMeta.place`) and the steps that it depends on (`StepMeta.after`, with the reason). An opposite sequence gives a warning, on the screen and in the log; it is never refused. The automatic pipeline stays the same.
- **Favorites.** A table of their own in `settings.db`: a saved favorite does not make a version of the configuration, and a return to an old version does not delete favorites. `config export` does not include them. The options of each step (quality, sizes) stay in the configuration, for all.
- **Saved mode.** A favorite in Run mode still asks for the confirmation of the panel. In the terminal, `--dry-run` and `--audit` win over the saved mode.
- **Tests.** `test_favorites.py`, `test_pipeline.py::TestSequence`, `test_web_server.py::TestFavorites`, `test_panel_browser.py::test_sequence_and_favorites`.

## D38. The panel shows one area at a time

- **Decision (owner, 2027-01-01).** Review the look and the ease of use with international standards, and keep the dark look with cyan and magenta.
- **Reference.** WCAG 2.2 AA (contrast, focus, keyboard, target size, 400% zoom) and ISO 9241-110 (one task on each screen, clear names, status always visible). It is a target tested by a program, not a certification.
- **Areas.** Each area has its own address (`#pictures`), thus "back" and the bookmarks of the browser operate. Settings is still a window, which opens from each area.
- **Colors.** Only with variables in `:root`; the light theme changes the variables. A fixed color in a rule breaks one of the themes.
- **Tests.** `test_panel_browser.py::test_areas_theme_and_readable_text`, `::test_every_screen_meets_wcag_22_aa` (the two themes), `::test_everything_works_from_the_keyboard_and_zoomed`.

## D39. A step has a name, not a number

- **Decision (owner, 2027-01-01).** The number of the step is removed from the screen, the terminal, the messages, and the guides.
- **Reason.** The number did not tell the sequence (12 ran before 5) and had gaps (10 and 14). With the configurable sequence, the screen showed two different numbers for the same step.
- **Why there are no new numbers.** An old command would run a different step without a message. With a name, `--step 7` is refused, and the message tells `upscale_images` (`core/registry._OLD_NUMBERS`).
- **Old records.** This file, `EVIDENCE.md`, the CHANGELOG, and the work orders keep the numbers of their time. The list is at the top of `EVIDENCE.md`.
- **Tests.** `test_cli.py::TestArgumentValidation::test_an_old_number_is_refused_with_the_name`, `test_registry.py::TestFindStep`, `test_rules.py::test_no_step_is_called_by_a_number`.

## D40. One identity for box3d, ESTh, and EmuPipeline

- **Decision (owner, 2027-01-01).** The three projects use the same colors, fonts, and form of brand (EVS-WO-009). The color table is the one that this panel had.
- **Function of the colors.** Cyan: action, selection, focus, link, and progress. Red: changes or deletes files, error. Yellow: something is missing. Green: a good end. Magenta: the brand only.
- **Icons.** Lines in `ui/icons/*.svg`, in the color of the text. No emoji, which change from one system to another. Each status has an icon and a text, never only a color.
- **Fonts.** Barlow Condensed in the brand, Inter in the interface, Share Tech Mono in paths, values, and the log. The program serves them, with the OFL license next to them.
- **Tests.** `test_web_server.py::test_brand_color_only_in_the_brand_and_accent_not_in_titles`, `::test_every_font_of_the_style_is_in_the_package_with_its_license`, `::test_the_icon_is_in_the_tab_and_in_the_header`, `::test_icons_are_drawn_not_emoji`, `test_panel_browser.py::test_panel_opens_on_settings_when_nothing_is_configured`.

## D41. The full project is in English, in the style of ASD-STE100

- **Decision (owner, 2027-01-01: all in English, with no exception).** The screen, the terminal, the log, the reports, the documents, the comments, the tests, and the commits are in English. The style is ASD-STE100, to approximately 80%: short sentences, one meaning for each word, no contractions. The official dictionary is not checked for each word.
- **Names that are saved.** The presets and the columns of the CSV reports have English names. Schema 10 converts the configuration. A preset of the user with an old name stays.
- **No second run.** The record of the files that are done uses the old name of the preset in its key (`presets.done_name`). Without this, the presets would process all the pictures again, with a loss of quality.
- **Old reports.** The triage window reads the old file name and the old columns.
- **What stays in Portuguese.** Only data that must match an older version (the old names above), and names with accents in the tests of file names. The history of git is not changed.
- **Work orders.** They have no summary in Portuguese now. The owner gets the summary in the conversation.
- **Tests.** `test_rules.py::test_the_project_is_in_english`, `test_config.py::TestEnglishPresetNamesInSchema10`, `test_steps/test_presets.py::TestNotTwice::test_a_picture_done_with_the_old_name_is_not_done_again`, `test_web_triage_view.py::TestReportsBeforeVersion52`.

## Other selected specialists (EVS-WO-003, section 2)

| Function | Specialist | Removed | Test |
|---|---|---|---|
| Validate the config | pydantic (mandatory dependency) | basic fallback validation | `test_single_source.py::test_no_optional_fallbacks` |
| Open a folder | `xdg-open` | `open` | `test_single_source.py::test_open_folder_uses_only_xdg_open` |
| Run an external program | `core/exec.py` | 7 loose calls | `test_single_source.py::test_external_programs_only_through_core_exec` |
| Hash of a file | `core/hashing.py` | 5 copies | `::test_file_hashes_only_in_core_hashing` |
| Readable size | `core/progress.human_size` | 2 copies | `::test_human_size_only_in_core_progress` |
| Path of a program in the config | `tools.<id>.path` (schema 2) | 5 separate keys | `tests/unit/test_config.py` (migration) |
| Index of a ZIP | `zipfile` (stdlib, in the process) | — | faster than one 7-Zip for each file |
| Index of a 7z | 7-Zip (`7zz`) | — | specialist of the format |
| Extract a download in the installer | `zipfile`/`tarfile` | — | the installer cannot depend on what it installs |
| Close title | `difflib` | — | D17 |
| Walk a folder of the user | `core.paths.walk_files` | 11 loose `rglob` | `test_single_source.py::test_recursive_walk_only_in_core_paths` |

---

## Fixed values

| Value | Where | Reason | Review if |
|---|---|---|---|
| `images.fuzzy_threshold: 0.80` | config, `step_organize` | Below it, incorrect matches increase quickly in arcade DATs (short and similar names). Above it, variations of punctuation and region are lost. | A test set with labels shows a better value. |
| ~~`MIN_WEBP_BYTES = 50`~~ (removed in WO-005) | ~~`core/utils.py`~~ | Only a quick filter against an empty file. The real check is the decoding (D2). | Never alone: the size proves nothing about the contents. |
| `compress.verify_level: basic` | config, `step_compress` | `chdman verify` reads all of it already; the RVZ is compared with the source (D33). For CSO/ZSO, `full` decompresses the full game (slow, needs space). | `maxcso` gets its own `verify`. |
| `compress.dvd_codec: zstd` | config, `step_compress` | Measured on 532 MB: 40 s against 150 s to compress, 2.5 s against 10.9 s to extract on one core, 281 MB against 276 MB. EmuDeck uses it; PCSX2 2.0 and PPSSPP 1.17 have zstd. A CD keeps the default of `chdman`. | An emulator in use cannot read zstd: `chdman`. |
| Breaker: 10 errors in sequence, or 20% of the attempts with 3 errors or more | `safety.breaker`, `core/progress.BreakerLimits` | A missing codec or an incorrect binary makes each file fail. An early stop prevents hours of equal errors. Skipped files do not count. Adjust it for one step in `safety.breaker.steps`. | A correct step has a high error rate by its nature. |
