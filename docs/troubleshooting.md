# Problems and logs

[← All guides](../README.md#guides)

## Settings

| Message or problem | What to do |
|---|---|
| `Nada configurado ainda` | Run `emupipeline --web` and fill in the first screen. Or run `emupipeline config import <file>`. |
| `config.yaml antigo: … ignorado` | The settings are in the database now. To use the file, run `emupipeline config import config.yaml`. |
| `ERRO DE CONFIGURAÇÃO` | A value is not correct, and nothing was saved. Correct the field that the message names. |
| "Outra janela gravou a versão N…" | Another window saved the settings. Your changes are still on the screen. Check them and save again. |
| `DAT não encontrado` | Correct `paths.dat_file`. |
| A step shows `falta: …` | Set the folder or install the program that the tag names. |

## Programs

| Message or problem | What to do |
|---|---|
| A program is `não encontrado` | Run `emupipeline tools install <program>`. For `igir`, you can use `npm install -g igir`. |
| `ROM(s) em … precisam do chdman` | Run `emupipeline tools install chdman` (or `dolphin-tool`, `maxcso`). |
| The path in the settings is wrong | Correct `tools.<program>.path`, or remove it. |
| `precisa de root` | Use `sudo`, or add `--prefix user`. |
| `HTTP Error 403` from api.github.com | GitHub allows 60 requests in one hour. Wait one hour, or set `GITHUB_TOKEN`. |
| ffmpeg errors | Use ffmpeg 4.0 or newer. Run `ffmpeg -version`. |

## Steps

| Problem | What to do |
|---|---|
| Many pictures have no game | Read `unmatched_images.txt`. Try `images.fuzzy_threshold` with `0.70`. |
| Compress ROMs skips a system | Rename the folder, or add the name in `catalog.system_aliases`. |
| ES-DE does not show the new list | Close ES-DE, make `gamelist.xml`, and open ES-DE again. |
| The disk is full after a run | The old files are still there. [Free the disk space](recover-files.md#free-the-disk-space). |
| `aborted_by_breaker` | Most files failed. Read the first errors in the log and correct the cause. |
| Another run has the lock | Wait for the end of the other run. The message tells you which program it is. |

## Control Center and catalog

| Problem | What to do |
|---|---|
| The page does not open | Open the address that the terminal shows, or use `--port 8800`. |
| `--web` says that packages are missing | Run `pip install -e ".[web]"`, or use the binary. |
| The catalog identifies 0% | Import the correct DAT. It must be for the same system and version. |
| `7-Zip não instalado` | Run `emupipeline tools install 7zip`, then scan again. |
| The same SD card is a new volume each time | Install `util-linux` (it has `findmnt`), or use the same mount folder. |

## Files that EmuPipeline writes

| File | Folder | Content |
|---|---|---|
| `pipeline.log` | `paths.output_logs` | The full log |
| `<step>-<date>.csv` | `paths.output_reports` | One line for each file: result, reason, sizes, and time |
| `metrics.json` | `paths.output_reports` | Time and counts of each step |
| `audit_report.json`, `audit_report.html` | `paths.output_reports` | The planned actions (`--audit`) |
| `validation_report.txt` | `paths.output_reports` | Missing games (Validate ROMs) |
| `unmatched_images.txt` | `paths.output_reports` | Pictures without a game (Organize pictures) |
| `triagem-<date>.html`, `.csv` | `paths.output_reports` | Pictures with a problem (Image triage) |

## Read the log

For more detail, set `global.logging_level` to `DEBUG`.

With `global.structured_logging: true`, each line of the log file is JSON. All the lines of one run have the same `run_id`. The other fields are `ts`, `level`, `logger`, `msg`, and `thread`. Some lines also have `step`, `file`, `duration_s`, and `stats`.

## Report a problem

Open an [issue](https://github.com/rtasistemas/evs/issues). Give the version (`emupipeline --version`), the step, and the part of the log with the error.

> **Before you send a log,** remove the names and the folders that are private.
