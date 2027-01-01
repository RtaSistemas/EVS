# Settings

[← All guides](../README.md#guides)

Change the settings in the Control Center: **Configurações**. Each field shows its meaning, its range, and its default. This page has the most important settings.

## Change a setting in the terminal

| Command | Meaning |
|---|---|
| `emupipeline config show` | Show the settings (`--json` for JSON). |
| `emupipeline config get videos.crf` | Show one value. |
| `emupipeline config set videos.crf=23 scan.max_depth=2` | Save one or more values. |
| `emupipeline config unset videos.crf` | Use the default again. |
| `emupipeline config history` | Show the versions. |
| `emupipeline config restore 3` | Put back version 3. |
| `emupipeline config export backup.json` | Write the settings to a file. |
| `emupipeline config import backup.json` | Read the settings from a file. An old `config.yaml` also works. |

`set` reads the value as JSON (`23`, `true`, `null`, `[".png"]`). Other text stays text.

## How the settings are kept

```mermaid
flowchart TD
    A["Start"] --> B{"Is there a version<br/>in settings.db?"}
    B -- Yes --> L["Use the newest version"]
    B -- No --> C{"Is there an old<br/>config.yaml?"}
    C -- Yes --> I["Import it one time"] --> L
    C -- No --> N["Open the first screen<br/>of the settings"]
```

- The settings are in `~/.config/emupipeline/settings.db`.
- Each save makes a new version. You can put back an old version.
- EmuPipeline never saves a wrong value. It shows the field and the reason.
- A change during a run is for the next run.

| Environment variable | Meaning |
|---|---|
| `EMUPIPELINE_SETTINGS` | Another path for the settings database |
| `EMUPIPELINE_CONFIG` | An old `config.yaml` to import one time |

## General

| Setting | Default | Meaning |
|---|---|---|
| `global.base_dir` | `~/emupipeline` | The base folder. Relative paths start here. |
| `global.threads` | one for each CPU core, maximum 8 | Files at the same time |
| `global.logging_level` | `INFO` | `DEBUG`, `INFO`, `WARNING`, or `ERROR` |
| `global.structured_logging` | `false` | Write the log file as JSON. |

## Folders

See also [Prepare your folders](folders.md).

| Setting | Default | Meaning |
|---|---|---|
| `paths.dat_file` | `dats/arcade.dat` | The DAT file |
| `paths.input_roms` | `roms` | Your ROMs |
| `paths.output_roms` | `output/roms` | Where to put the organized ROMs |
| `paths.images` | `media` | Your pictures. They change in place. |
| `paths.images_inbox` | not set | Loose pictures to organize |
| `paths.videos` | not set | Your videos. They change in place. |
| `paths.output_xml` | `output/gamelist.xml` | The game list |
| `paths.dats_dir` | `dats` | Where to save the DATs that you download |
| `paths.catalog_db` | `output/catalog.db` | The catalog |

## ROMs

| Setting | Default | Meaning |
|---|---|---|
| `roms.exclude_clones` | `true` | Copy one version of each game. |
| `roms.filter_regions` | `WORLD,USA` | Which version to prefer if you do not have the parent |
| `roms.blacklist` | empty | Remove the games with these words in the title. |
| `roms.organize_subfolders` | `false` | One subfolder for each driver |
| `roms.merge_mode` | `nonmerged` | [How to keep the clones](steps-roms.md#organize-roms) |
| `roms.threads_io` | `4` | Threads of igir. Use 2 to 4 for an HDD, and 8 for an SSD. |

## Pictures and videos

The settings are with each step: [pictures](steps-images.md) and [videos](steps-media.md#optimize-videos).

## Compress ROMs

| Setting | Default | Meaning |
|---|---|---|
| `compress.delete_original` | `false` | Remove the source disc after a good result. It goes to the [kept files](recover-files.md). |
| `compress.output_dir` | empty | Where to write. Empty: the same folder. |
| `compress.psp_format` | `cso` | `cso`, `zso`, or `chd` |
| `compress.dvd_codec` | `zstd` | `zstd` is fast. `chdman` is slower and about 2% smaller. |
| `compress.rvz_compression` | `zstd` | `zstd`, `bzip2`, `lzma`, `lzma2`, or `none` |
| `compress.rvz_level` | `5` | From 1 to 9 |
| `compress.verify_level` | `basic` | `full` also compares each CSO or ZSO with its source. It is slow. With `delete_original`, the check is always full. |

## Stop on many errors

| Setting | Default | Meaning |
|---|---|---|
| `safety.breaker.enabled` | `true` | `false`: never stop a step because of errors. |
| `safety.breaker.max_consecutive_errors` | `10` | Stop after this number of errors in sequence. |
| `safety.breaker.max_error_ratio` | `0.20` | Stop when this part of the files fails. |
| `safety.breaker.min_errors` | `3` | The ratio counts only after this number of errors. |
| `safety.breaker.steps` | empty | Other limits for one step. Example: `{optimize_videos: {max_consecutive_errors: 5}}`. |

## Catalog

| Setting | Default | Meaning |
|---|---|---|
| `catalog.full_hash_max_mb` | `1024` | A larger file gets only a quick fingerprint. `0`: full hash for all files. |
| `catalog.system_aliases` | empty | Your folder names. Example: `{"Jogos PS1": "psx"}`. |
| `catalog.ignore_dirs` | empty | More folders to skip. `*` and `?` are wildcards. `!name` reads a folder that is normally skipped. |
| `catalog.ignore_files` | empty | File names to skip. Example: `*.bak`. |
| `catalog.ignore_extensions` | empty | More extensions to skip. `!ogg` reads an extension that is normally skipped. |
