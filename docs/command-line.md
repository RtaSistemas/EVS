# Command line

[← All guides](../README.md#guides)

`emupipeline` without an option opens a menu. Type the number of the line and press Enter. `99` checks the programs and runs the full pipeline. `0` exits.

## Run steps

Use only one of `--pipeline`, `--step`, `--favorite`, and `--web`.

| Option | Meaning |
|---|---|
| `--pipeline` | Run the automatic steps. A step whose folder you did not set does not run, and the log tells you. |
| `--step STEP` | Run one step. The names are in [Steps](steps.md) and in `--list-steps`. |
| `--favorite NAME` | Run a favorite: its steps, order, and options. |
| `--web` | Open the [Control Center](control-center.md). |

These options change the run:

| Option | Meaning |
|---|---|
| `--dry-run` | Simulate. Do not change files. |
| `--audit` | Do not change files. Make a report of the planned actions. |
| `--threads N` | Number of files at the same time, for this run only. |
| `--skip NAME[,NAME...]` | With `--pipeline`: do not run these steps. Example: `--skip convert_webp,optimize_videos`. |
| `--stop-on-error` | With `--pipeline`: stop at the first error (default). |
| `--continue-on-error` | With `--pipeline`: run the next step after an error. |
| `--reverify` | Only for `compress_roms`: check the CHD, RVZ, and CSO files that exist already. Make again each file that fails. |

These options give information:

| Option | Meaning |
|---|---|
| `--list-steps` | Show all the steps. |
| `--check-env` | Check the external programs. |
| `--version` | Show the version. |
| `--help` | Show all the options. |

**Exit codes:** `0` is good, `1` is an error, `2` is a wrong option, and `130` is `Ctrl+C`.

## Other commands

Each command has `--help`.

| Command | Meaning |
|---|---|
| `emupipeline config` | Show and change the [settings](configuration.md). |
| `emupipeline tools` | Check and install the [external programs](install.md#install-the-external-programs). |
| `emupipeline favorites` | Show, save, and delete [favorites](steps.md#the-recommended-order). |
| `emupipeline trash` | [Put back or delete](recover-files.md) the kept files. |
| `emupipeline catalog` | The [catalog](catalog.md) of your ROMs. |
| `emupipeline dats` | [Download DATs](catalog.md#download-dats). |
| `emupipeline archive` | Make a [backup pack](catalog.md#make-a-backup-pack). |
| `emupipeline upscale-bench` | [Measure the models](steps-images.md#compare-the-models) on your GPU. |

## Examples

```bash
# Simulate the full pipeline
emupipeline --pipeline --dry-run

# Run the full pipeline without the videos
emupipeline --pipeline --skip optimize_videos

# Convert pictures, 12 files at the same time
emupipeline --step convert_webp --threads 12

# Save a favorite and run it
emupipeline favorites save "Pictures" --steps organize_images,upscale_images,convert_webp
emupipeline --favorite "Pictures"
```
