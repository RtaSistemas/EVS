# WORK ORDER EVS-WO-004: Originals next to the file, one folder walker, upscale routing on

| Field | Value |
|---|---|
| Repository | `rtasistemas/evs` (EmuPipeline) |
| Base | branch `claude/attachment-system-analysis-61kuma`, commit `12c22fa` (2026-12-04) |
| Audience | EVS developer, and a coding agent working under the developer |
| Language | This order in English. Commits, `CLAUDE.md`, `CHANGELOG.md`, `docs/DECISIONS.md` and the UI in Portuguese (as `CLAUDE.md` shows). |
| Rules | D13 (one tool per function), D14 (one implementation per function), D15 (every test is born red; mutation gate stays at zero). |
| Version | v1 (2026-12-04) |
| **Status** | **Done (2026-12-04)**, commits `6ae9b6a`…(this T3/T4 commit). Every DoD item is met. Found on the way: `scan()` gave zero files under a hidden parent (Flatpak paths). |

## Resumo (pt-BR)

**Tema:** originais ao lado do arquivo, um só percorredor de pastas, rota do upscale ligada.

**O que ficou decidido e feito:** o arquivo que um step substitui vai para `.emupipeline-original/` na própria pasta (com `noload.txt`, que o ES-DE 3.1 ou mais novo ignora); não existe mais lixeira separada; todas as leituras de pasta passam por `walk_files`; a "rota" do upscale (pula imagem vazia ou já grande, amplia pixel art por vizinho mais próximo) passa a vir ligada. **Status:** concluída.

## Owner decisions (2026-12-04)

1. Discarded and replaced files go to an **originals folder next to the file**, for every discard (not only originals). This replaces the trash location rule of D1.
2. The folder is **hidden**: `.emupipeline-original/`.
3. `upscale.route` is **on** by default.

## Facts

| ID | Fact |
|---|---|
| F1 | ES-DE shows hidden folders by default (`ShowHiddenFiles = true`, D16). |
| F2 | ES-DE ≥ 3.1.0 skips a subdirectory of a system folder that holds an empty `noload.txt` ("Skip loading of individual subdirectories", USERGUIDE; CHANGELOG 3.1.0). With "Only show games from gamelist.xml files" on, the check is bypassed, but then only gamelist entries are shown. |
| F3 | `BaseProcessor.scan()` skips hidden folders, but it tests the **absolute** path: a root inside a hidden folder (`~/.var/app/…`, Flatpak) gives zero files. |
| F4 | Eleven recursive walks do not use `scan()` (`rglob`/`os.walk` in compress, metadata, validate, kpi, compare, clean, preview, upscale bench…). Most do not skip hidden folders. With originals inside the scanned folders, compress would compress the kept originals again, and the gamelist and the ROM validation would count them. |

## Tasks

### T0. One folder walker (D14)

`core/paths.walk_files(root, *, recursive=True)`: files under `root`, sorted, no symlinked folders, skipping every name that starts with `.` **below** `root` (never the parts of `root` itself). `BaseProcessor.scan()` and every recursive walk over user folders use it. Convention test: no `rglob`/`os.walk` over user folders outside `core/paths.py` (the installer, the staging transaction and the catalog scanner, which has its own pruning and skips hidden folders, are listed with a reason). Red tests: a root inside a hidden folder is scanned; each step ignores files inside `.emupipeline-original/`.

### T1. Originals folder next to the file

A discarded file goes to `<folder of the file>/.emupipeline-original/<run_id>/files/<name>`, with the manifest in `<run_id>/manifest.jsonl`. The first discard in a folder creates `.emupipeline-original/noload.txt` (empty). Same folder means same disk: the move is a rename, never a copy. The volume, `base_dir` and XDG candidates are removed. `list`, `restore` and `purge` work as before and still read runs stored in the old `.emupipeline-trash/` and XDG `trash/` folders. `purge` removes `noload.txt` and the folder when the last run in it is gone.

### T2. Words the user reads

Messages, step descriptions, CLI help and the panel say "pasta de originais" (`.emupipeline-original`). The command stays `emupipeline trash …` (no rename; the README says so).

### T3. `upscale.route` on by default

Schema default `true`. A config that writes `route: false` keeps it off.

### T4. Documentation

`docs/DECISIONS.md` (D21 replaces the location part of D1), README (8.1 and the steps that discard), `CLAUDE.md`, `config.yaml.example`, `CHANGELOG.md`.

## Out of scope

- Renaming the `emupipeline trash` command.
- Moving files already in an old trash folder.

## Definition of Done

- [x] No recursive walk over user folders outside `core/paths.walk_files`; the convention test proves it.
- [x] Every discard lands next to its file, with `noload.txt`; old trash folders still list, restore and purge.
- [x] `upscale.route` defaults to `true`.
- [x] Mutation gate at zero; CI green.
