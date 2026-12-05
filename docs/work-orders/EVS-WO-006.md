# WORK ORDER EVS-WO-006: Configuration in a database, edited in the panel

| Field | Value |
|---|---|
| Repository | `rtasistemas/evs` (EmuPipeline) |
| Base | branch `claude/attachment-system-analysis-61kuma`, commit `d64031c` (2026-12-04) |
| Audience | EVS developer, and a coding agent working under the developer |
| Language | This order in English. Commits, `CLAUDE.md`, `CHANGELOG.md`, `docs/DECISIONS.md` and the UI in Portuguese. |
| Rules | D13, D14, D15 (every test is born red; mutation gate stays at zero). |
| Version | v1 (2026-12-05) |
| **Status** | **Done (2026-12-05)**, commits `3efdc8c` (T0–T5) and the T6 commit. Found on the way: a stale `EMUPIPELINE_CONFIG` to a missing file blocked a configured database (fixed); pydantic messages were in English (now Portuguese); with nothing configured, the panel asked for tools and preview and logged 400/500 (now it waits). |

## Resumo (pt-BR)

**Tema:** a configuração sai do `config.yaml` e vai para um banco com histórico, editada no painel.

**O que ficou decidido e feito:** a configuração mora em `~/.config/emupipeline/settings.db`; cada gravação é uma versão e dá para voltar a uma antiga; nada inválido é gravado (o erro aparece campo a campo, em português); tela Configurações no painel, gerada do schema, com seletor de pasta e histórico; `emupipeline config` no terminal; um `config.yaml` antigo é importado uma vez e depois ignorado. **Status:** concluída.

## Owner decision (2026-12-05)

"Remove the YAML configuration and make it dynamic from the screen. It can be a screen dedicated to configuration, and a database."

This reverses D5 (the configuration is a YAML file the user writes). It comes before "everything from the panel" (now WO-007), because every later screen reads and writes the configuration.

1. **One SQLite database in a fixed place:** `$XDG_CONFIG_HOME/emupipeline/settings.db` (`~/.config/...`). `EMUPIPELINE_SETTINGS` points elsewhere (tests, several setups).
2. **The validation stays the single pydantic schema.** Nothing invalid is saved (empty path, `/` or the home, unknown preset…); the refusal names each field.
3. **History:** each save is a version, with the time and who saved it (panel, terminal, import). Restoring writes the old values as a new version.
4. **A save during a run changes only the next runs** (already true through `RunContext`).
5. **Terminal:** `emupipeline config show|get|set|unset|history|restore|import|export`. JSON export and import for backup and for another machine.
6. **Migration:** with an empty database, an old `config.yaml` (`EMUPIPELINE_CONFIG` or `./config.yaml`) is imported once; the file is not changed. After that the database wins and the file is ignored with a warning in the log. `--config` is removed.
7. **No configuration at all:** the panel opens on the Configurações screen with the defaults, instead of an error.

## Tasks

### T0. `core/settings.py`

Table `revision(id, saved_at, source, data, notes)`, `PRAGMA user_version` (a newer database is refused). `current`, `get`, `history`, `save(data, source, expected)`, `restore`, `import_file`, `export_json`. Reading never creates the database. `expected` is the version the caller read: another save in between is a `Conflict`.

### T1. Loading from the database

`core.config.parse(raw, origin)`: migrate, resolve and validate, without touching `raw`; refusals are a `ConfigError` (still a `SystemExit` for the terminal) with one `FieldError` per field. `load_config()` reads the current version; `load_config(path)` still reads a file (import, tests). `AppConfig.origin` and `AppConfig.revision` replace `AppConfig.path`. `NotConfigured` when there is nothing.

### T2. Terminal

`emupipeline config …` (above). `set` takes `key=value` pairs; the value is JSON when it parses, text otherwise. `export` does not overwrite a file. `--config` leaves `emupipeline` and `emupipeline trash`.

### T3. Panel API

`GET/POST /api/settings` (values, effective values with defaults, JSON schema; save with `expected`: 422 with the fields, 409 on conflict), `GET /api/settings/history`, `GET /api/settings/revision/{id}`, `POST /api/settings/restore`, `GET /api/fs/dirs` (folder picker: absolute path, visible subfolders only). `/api/info` says `configured` and `config_origin`.

### T4. Configurações screen

Generated from the JSON schema: one group per section; number fields with the schema range, choices for closed values, switches for booleans, a folder picker for paths, JSON for maps. Each field shows its description, its default, and its error next to it. History with what changed and a restore button. Opens by itself when nothing is configured.

### T5. Tests and isolation

`config_factory` saves a version in a per-test database; the fake machine of every test has its own database with a minimal configuration; the isolation guard also checks that a "real" `settings.db` is untouched.

### T6. Documentation

D23 (replaces D5), README, `CLAUDE.md`, `CHANGELOG.md`; `config.yaml.example` and the binary smoke test.

## Definition of Done

- [x] No command reads a YAML file as its configuration (only `config import` and the one-time import).
- [x] Every setting can be changed in the panel, with the same refusals as the terminal.
- [x] History and restore work in the panel and in the terminal.
- [x] Mutation gate at zero (with `core/settings.py`); CI green.
