# Catalog and DATs

[← All guides](../README.md#guides)

You can have ROMs on a PC, on SD cards, and on external disks. The catalog records what each device has, and tells you what is missing. It only reads your files. It does not copy or delete ROMs.

It identifies a file by its **content**, not by its name.

![The catalog in the Control Center](images/catalog.webp)

```mermaid
flowchart LR
    DAT["DAT files"] -->|"import-dat"| DB[("catalog.db")]
    PC["PC folder"] -->|"scan --device pc"| DB
    SD["SD card or disk"] -->|"scan --device hd-1"| DB
    DB -->|"status"| R["What each device has"]
    DB -->|"diff"| M["What is missing"]
```

## Make the catalog

In the Control Center, open **Catalog and DATs**. Click **Import a DAT…**, then **Scan a folder…**. In the terminal:

1. Import your DAT files. Do this again when a DAT changes.

   ```bash
   emupipeline catalog import-dat "dats/Nintendo - Game Boy.dat" dats/mame.xml
   ```

2. Scan each device. Give a short name to each device.

   ```bash
   emupipeline catalog scan ~/Emulation/roms --device pc
   emupipeline catalog scan /run/media/$USER/SDCARD --device handheld-sd
   emupipeline catalog scan /media/hd1/psx --device hd-1 --system psx
   ```

3. See the result.

   ```bash
   emupipeline catalog devices
   emupipeline catalog status --device handheld-sd
   ```

4. Compare two devices.

   ```bash
   emupipeline catalog diff pc handheld-sd
   emupipeline catalog diff pc handheld-sd --system psx --csv missing.csv
   ```

To scan the card of a handheld, put the card in the PC. The catalog knows the card by its disk ID, so the mount folder can change.

## Options of the scan

| Option | Meaning |
|---|---|
| `--device NAME` | The name of the device. Necessary. |
| `--system NAME` | All the files are of this system. |
| `--dry-run` | Only count the files. |
| `--threads N` | Files at the same time. Use 1 for an HDD or SD card, and 4 or more for an SSD. |
| `--full` | Full hash also for large files. It is slow. |
| `--rescan` | Read all the files again. |
| `--no-detect-root` | Do not look for `Emulation/roms` or `roms` in the folder. |

`--db FILE` uses another catalog file. Only one scan can run at a time.

The second scan is fast, because it reads only the files that changed. It removes the files that are not on the device any more. It removes nothing if you stop the scan, if a folder is empty now, or if a disk is not connected.

## How it identifies a file

| File | Method |
|---|---|
| `.zip`, `.7z` | The name, size, and CRC32 of each file inside. It reads only the index. |
| `.chd` | The SHA1 in the header |
| `.cue`, `.gdi` | The full hash and the list of tracks |
| `.m3u` | The list of discs |
| `.sfc`, `.gba`, `.iso`, `.bin`, … | The full CRC32 and SHA1 |
| `.rvz`, `.cso`, `.wbfs`, `.pbp`, … | A quick fingerprint: the size, the first MB, and the last MB |

- A file larger than `catalog.full_hash_max_mb` also gets only the quick fingerprint.
- A quick fingerprint finds the same file on two devices. It cannot find a file in a DAT.
- The scan skips pictures, videos, saves, and hidden folders. The result tells you what it skipped. To change this, see [Settings](configuration.md#catalog).

## Read the status table

| Column | Meaning |
|---|---|
| Files | Number of files |
| Units | Each file inside a ZIP or 7z, and each loose file |
| Identif. | Units that a DAT knows |
| Not identif. | Units that no DAT knows: hacks, homebrew, or a DAT that you did not import |
| Quick only | Files that have only the quick fingerprint |
| Errors | Files that the scan could not read |

## Read the comparison

Scan the two devices again first, if their files changed.

| List | Meaning |
|---|---|
| Missing on … | Games that only the other device has, and the space that they need |
| The same, with a different name or folder | The same content. You do not need to copy it. |
| The same name, but a different format or version | For example, `Game.iso` on one device and `Game.chd` on the other |
| The same name, but it was not possible to compare | A file had an error, or its fingerprint is missing. Scan the two devices with `--rescan`. |

A `.cue` or `.gdi` counts as one game with its tracks. The screen shows 20 games of each list. `--csv FILE` writes all of them.

## System names

The catalog knows the folder names of ES-DE, EmuDeck, Batocera, and RetroBat. For example, `ps1`, `PS1`, and `playstation` are all `psx`. Add your own names in `catalog.system_aliases`.

Arcade sets of different versions (`mame`, `mame2003plus`, `fbneo`) stay separate. A ZIP for one version does not work with another version.

## Download DATs

| Command | Meaning |
|---|---|
| `emupipeline dats list` | Show what each source has (`fbneo`, `mame`, `libretro`). |
| `emupipeline dats fetch fbneo` | Download the default DAT. For `libretro`, give names or `--match`. |
| `emupipeline dats status` | Show your DATs, and check that the files are good. |
| `emupipeline dats check` | Check that the sources answer. |

The files go to `paths.dats_dir`. EmuPipeline keeps the older versions in `versions/`.

To use a DAT in the steps, set `paths.dat_file` to its path.

## Make a backup pack

A pack has the DATs and the programs that EmuPipeline downloaded.

```bash
emupipeline archive pack --dry-run   # show what goes into the pack
emupipeline archive pack --out DIR   # make the pack
emupipeline archive verify DIR       # check a pack
```

The pack has `MANIFEST.json` (the source of each file) and `SHA256SUMS`. EmuPipeline does not send it to the internet. Each file keeps the license of its authors.
