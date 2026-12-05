# WORK ORDER EVS-WO-007: Everything from the panel

| Field | Value |
|---|---|
| Repository | `rtasistemas/evs` (EmuPipeline) |
| Base | branch `claude/attachment-system-analysis-61kuma`, commit `0b21967` (2026-12-05) |
| Audience | EVS developer, and a coding agent working under the developer |
| Language | This order in English. Commits, `CLAUDE.md`, `CHANGELOG.md`, `docs/DECISIONS.md` and the UI in Portuguese. |
| Rules | D13, D14, D15 (every test is born red). |
| Version | v1 (2026-12-05) |
| **Status** | **Done (2026-12-05).** Found on the way: a run that was restored stayed in the originals list with 0 files (now hidden); the triage HTML report used `file://`, which the panel CSP blocks (thumbnails now come from the server). |

## Resumo (pt-BR)

**Tema:** tudo que o terminal faz, também pelo painel.

**O que ficou decidido e feito:** cartão de originais (listar, restaurar, apagar por idade); opção de reverificar; benchmark do upscale; triagem com miniaturas; catálogo (varrer pasta, importar DAT, resumo). O painel não tem lógica própria: chama o mesmo código ou roda o mesmo comando do terminal. **Status:** concluída.

## Owner decision (2026-12-05)

"Is everything we built reachable from the UX?" It was not. The panel must show what the terminal does, with no logic of its own (D24).

## Tasks

- **T0. Originals.** `GET /api/originals`, `POST /api/originals/restore`, `POST /api/originals/purge` over `core.trash`. A run with nothing left is not listed. Restore and purge refuse (409) while a run is active. Purge of `0` days needs `everything: true`.
- **T1. Reverify.** `reverify` in the run request; it reaches the steps through `Pipeline(reverify=…)`. Off at each start, not saved.
- **T2. Upscale benchmark.** `POST /api/bench` runs `emupipeline upscale-bench` as a subprocess (`web/command_jobs.py`); output as events `cmd` and `cmdjob`. Parameters are validated: model names, tiles (0 or ≥ 32), images 1–50, scale 2–4.
- **T3. Triage with thumbnails.** `GET /api/triage` reads the newest `triagem-*.csv`; `GET /api/triage/thumb` serves a thumbnail made by ImageMagick, only for files inside `paths.images`, in a cache of at most 800 files.
- **T4. Catalog.** `GET /api/catalog` (DATs, volumes, identification by system); `POST /api/catalog/scan` and `/api/catalog/import-dat` through the same command runner. `catalog.db.configured_db_path` is the one place that says where the catalog is.
- **T5. Documentation.** D24, README, `CLAUDE.md`, `CHANGELOG.md`.

## Definition of Done

- [x] Every command that the terminal has is reachable in the panel (steps, `--reverify`, `trash`, `catalog`, `upscale-bench`, `tools`, `config`).
- [x] The panel runs no work of its own: it calls `core.trash` or the same command in a subprocess.
- [x] Browser tests: originals restore, catalog scan, thumbnails load (real ImageMagick).
- [x] CI green.
