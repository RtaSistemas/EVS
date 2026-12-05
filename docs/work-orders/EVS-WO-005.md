# WORK ORDER EVS-WO-005: One folder per media type

| Field | Value |
|---|---|
| Repository | `rtasistemas/evs` (EmuPipeline) |
| Base | branch `claude/attachment-system-analysis-61kuma`, commit `ea88ee3` (2026-12-04) |
| Audience | EVS developer, and a coding agent working under the developer |
| Language | This order in English. Commits, `CLAUDE.md`, `CHANGELOG.md`, `docs/DECISIONS.md` and the UI in Portuguese. |
| Rules | D13, D14, D15 (every test is born red; mutation gate stays at zero). |
| Version | v1 (2026-12-04) |
| **Status** | **Done (2026-12-04)**, commits `53b0d95`…(this T5 commit). Found on the way: identical image bytes count as the same file (by design: the key is the content); e2e configs without `schema_version` still load through the migration. |

## Resumo (pt-BR)

**Tema:** uma pasta por tipo de mídia.

**O que ficou decidido e feito:** uma pasta de imagens (`paths.images`, a `downloaded_media` do ES-DE) e uma de vídeos (`paths.videos`); converter, ampliar, preset, normalizar e otimizar vídeo gravam no lugar; um step não processa duas vezes o mesmo arquivo com as mesmas opções; ler subpastas e até que profundidade virou opção (`scan.recursive`, `scan.max_depth`); o step 14 (limpar originais) saiu. **Status:** concluída.

## Owner decisions (2026-12-04)

Consequence of D21 (originals kept next to the file): a separate output folder adds no safety, only duplicates and configuration errors.

1. **One folder for pictures** (`paths.images`, the ES-DE `downloaded_media`). Convert, upscale, presets and normalize work **in place**; the previous file goes to `.emupipeline-original/`.
2. **One folder for videos** (`paths.videos`). The original is always kept; `videos.delete_original` is removed.
3. **Recursive reading is a setting**: `scan.recursive` (default `true`) and `scan.max_depth` (default none; `0` = only the folder, `1` = direct subfolders…).
4. **a.** Organize pictures (step 5) is the exception: it reads an inbox (`paths.images_inbox`) and places into `paths.images`. **b.** Normalize works in place. **c.** Step 14 (clean originals) is removed: convert keeps the PNG by itself. **d.** ROM folders do not change.

## Tasks

### T0. `scan.recursive` and `scan.max_depth`

`core.paths.walk_files(root, recursive, max_depth)`; every scan of a step reads the setting through `BaseProcessor.walk()`/`scan()`. Depth counts folders below the folder the step reads. Exception: the KPI report measures whole folders.

### T1. Schema 5

`paths.images`, `paths.images_inbox` (optional), `paths.videos` (optional). Migration 4 → 5: `output_imgs` → `images`; `input_imgs` → `images_inbox` (dropped when equal to `images`); `videos_dir` → `videos`; `upscale_input`/`upscale_output`, `imaging.apply.{folder,output_dir,replace_source}`, `imaging.normalize.{folder,output_dir}`, `imaging.triage.folder`, `webp.delete_original`, `videos.delete_original` are removed, each with a note. A schema-5 config that still has an old key is refused with the name of the new key.

### T2. Never process the same file twice

In place, the next run finds the result and would process it again (2× → 4× → 8×). `state.db` (schema 3) records, per step, the SHA-256 of each file it produced and the fingerprint of the settings used. A file whose content and settings match is skipped (`already_done`). A changed file or changed settings run again.

### T3. Steps in place

Convert (the PNG goes to originals after the WebP decodes), upscale, presets, normalize, optimize videos; triage, metadata, KPI, preview and the upscale benchmark read `paths.images`/`paths.videos`; organize pictures reads `paths.images_inbox`. Code that only existed for a separate output (`output_problem`, output-folder filters) is removed.

### T4. Remove step 14

`step_clean.py`, its tests, the `DELETAR` confirmation in the panel and the menu entry. Freeing space is `emupipeline trash purge`.

### T5. Documentation

D22 (replaces D9), README, `CLAUDE.md`, `config.yaml.example` (schema 5), `CHANGELOG.md`.

## Definition of Done

- [x] One picture folder and one video folder; no step writes a picture or a video to another folder (except organize: inbox → library).
- [x] A second run changes nothing (`already_done`), proven by test for upscale, presets and normalize.
- [x] `scan.recursive`/`scan.max_depth` honoured by every step scan.
- [x] Old configs migrate with notes; mutation gate at zero; CI green.
