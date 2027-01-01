# EmuPipeline

**EmuPipeline cleans up and prepares your retro game library.** It puts ROMs in order, matches game pictures to the correct games, makes images and videos smaller, and writes the list file that your game menu needs.

[![CI](https://github.com/rtasistemas/evs/actions/workflows/ci.yml/badge.svg)](https://github.com/rtasistemas/evs/actions)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://python.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](pyproject.toml)

Version 5.0 · Linux PC (desktop) · FBNeo and MAME arcade sets

You can use the **Control Center**, a page that opens in your browser (`emupipeline --web`), or the terminal.

![The Control Center after a simulation of the full pipeline](docs/images/control-center.webp)

---

## Contents

1. [What EmuPipeline does](#1-what-emupipeline-does)
2. [Words you must know](#2-words-you-must-know)
3. [Quick start](#3-quick-start)
4. [Install](#4-install)
5. [Prepare your folders](#5-prepare-your-folders)
6. [How the pipeline works](#6-how-the-pipeline-works)
7. [The steps in detail](#7-the-steps-in-detail)
8. [Safe modes: dry run and audit](#8-safe-modes-dry-run-and-audit)
9. [Command line](#9-command-line)
10. [Control Center (web interface)](#10-control-center-web-interface)
11. [ROM catalog (compare devices)](#11-rom-catalog-compare-devices)
12. [Download DATs and make backup packs](#12-download-dats-and-make-backup-packs)
13. [Configuration reference](#13-configuration-reference)
14. [Output files and logs](#14-output-files-and-logs)
15. [Troubleshooting](#15-troubleshooting)
16. [For developers](#16-for-developers)
17. [Glossary](#17-glossary)

---

## 1. What EmuPipeline does

You can have thousands of game files. They have different names. They are in different folders. Some files are too large. Some pictures have no game.

EmuPipeline does this work for you. You start it one time. It does each task in the correct order.

| Before | After |
|---|---|
| ROMs are in no special order | ROMs are sorted and named correctly |
| Pictures have random names | Each picture is linked to its game |
| PNG pictures are large | WebP pictures are about 70% smaller |
| Videos use different codecs | Videos use H.265 (small and good quality) |
| No game list exists | A `gamelist.xml` file exists for EmulationStation |
| Ports have no launcher | Each port has a `.desktop` launcher |

### Who needs this tool

Use EmuPipeline if you:

- keep a large arcade or console ROM library;
- use EmulationStation (ES-DE) or EmuDeck on a Linux PC;
- want one repeatable process, not many manual tasks.

### Safety

EmuPipeline can delete and replace files. Therefore it has these protections:

- **Two safe modes.** In these modes, it does **not** change your files. Read [section 8](#8-safe-modes-dry-run-and-audit) before your first real run.
- **An originals folder.** A step does not delete your file. It moves the file to the hidden folder `.emupipeline-original/` next to it (same disk; ES-DE does not show it). You can put the file back. See [section 8.1](#81-recover-a-deleted-or-replaced-file-the-originals-folder).
- **A check before a delete.** A step deletes an original only after it reads the new file and finds no problem.
- **A stop on many errors.** When most files fail (for example, a program is missing), the step stops.
- **One run at a time.** A real run, a restore, and a delete of originals take a lock on the library (`<base_dir>/.emupipeline/run.lock`). If the Control Center and a terminal (or two terminals) try to change the same files together, the second one stops and says who holds the lock (PID, what, since when). If the first process crashes, the lock goes away by itself. A simulation and an audit change nothing and do not need the lock.
- **A stop when the disk is full.** The previous file stays next to the new one, so a step that changes files in place needs more space (up to 4× the size of the pictures that step makes). Before it writes each file, the step checks that 1 GB stays free after the write. If not, the step stops, nothing is half written, and the log says how much it needs and how much is free. A simulation or an audit shows the estimate. To free space: `emupipeline trash purge`.

```mermaid
flowchart LR
    A["Your raw files<br/>ROMs, pictures, videos"] --> B["EmuPipeline"]
    D["DAT file<br/>list of correct games"] --> B
    B --> C["Sorted ROMs"]
    B --> E["Linked WebP pictures"]
    B --> F["Small videos"]
    B --> G["gamelist.xml"]
    B --> H["Reports and logs"]
```

---

## 2. Words you must know

You do not need earlier knowledge. These six words appear in the whole document.

| Word | Meaning |
|---|---|
| **ROM** | A file that holds a game. Most are `.zip` files. |
| **DAT file** | An XML file that lists every correct game and its checksum. FBNeo, MAME, and Redump publish them. |
| **Driver** | The hardware that a game runs on, for example `cps1` or `neogeo`. The DAT file gives the driver. |
| **Clone** | A game that is a copy of another game (the *parent*) with small changes. |
| **Step** | One task in the pipeline, for example "convert pictures". There are 14 steps. |
| **Pipeline** | A group of steps that run one after the other. |

More terms are in the [glossary](#17-glossary).

---

## 3. Quick start

Download the program from the [Releases page](https://github.com/rtasistemas/evs/releases/latest) (you do not need Python). Run these commands in a terminal, in the folder of the download.

```bash
# 1. Check the download, then unpack it
sha256sum -c emupipeline-linux-x86_64.tar.gz.sha256
tar -xzf emupipeline-linux-x86_64.tar.gz
mkdir -p ~/.local/bin && mv emupipeline ~/.local/bin/
emupipeline --version

# 2. (Nothing to install: the program has the Control Center inside.)

# 3. Fill in the settings: open the Control Center (it opens on the Settings
#    screen when nothing is set), or import a file from another computer
emupipeline --web
#   or: emupipeline config import my-settings.json

# 4. Check the external programs, and install the missing ones
emupipeline tools check
emupipeline tools install --missing

# 5. Do a test run. This does not change any file.
emupipeline --pipeline --dry-run

# 6. Do the real run
emupipeline --pipeline
```

To install from the source code instead, see [section 4.1](#41-the-program). If you prefer a visual interface, run `emupipeline --web`. See [section 10](#10-control-center-web-interface).

If you are not sure, run `emupipeline` with no options. A menu opens. Choose one step at a time.

---

## 4. Install

### 4.1 The program

**Recommended: the binary.** Each release on the [Releases page](https://github.com/rtasistemas/evs/releases/latest) has `emupipeline-linux-x86_64.tar.gz`: one file with Python, all steps, and the Control Center inside. It runs on a 64-bit Linux PC with glibc 2.39 or newer (Ubuntu 24.04, Fedora 40, Bazzite, Arch, and newer). The commands are in [section 3](#3-quick-start). To update, replace the file.

**From the source code** (you need Python 3.11 or newer). The program is not on PyPI, so install it from the repository:

```bash
git clone https://github.com/rtasistemas/evs.git
cd evs
pip install -e ".[full]"
```

| Extra | What it adds | Why you need it |
|---|---|---|
| *(none)* | `pyyaml`, `pydantic` | All steps and the command line |
| `[web]` | FastAPI, uvicorn | The Control Center (web interface) |
| `[full]` | All of the above | Recommended |
| `[dev]` | Test and lint tools | For developers |

The release also has a wheel (`emupipeline-<version>-py3-none-any.whl`): `pip install "emupipeline-5.0.0-py3-none-any.whl[full]"`.

### 4.2 External programs

Some steps call other programs. EmuPipeline can find them, check their version, and install them for you.

```bash
emupipeline tools check              # what is installed, the version, and where
emupipeline tools install --missing  # install all missing programs that have a download
emupipeline tools install ffmpeg chdman
emupipeline tools update             # update the programs that EmuPipeline installed
emupipeline tools remove ffmpeg
emupipeline tools doctor             # FUSE, Vulkan, PATH, permissions, free space
```

You can do the same in the Control Center: open **Ferramentas e pastas** and click **Instalar ou atualizar…**

**Fixed versions.** By default, `install` installs the version that this release of EmuPipeline was tested with. It also compares the SHA-256 of the download with the value in the program. If the values are different, it stops.

| Option | Meaning |
|---|---|
| *(none)* | Install the tested version. Check its SHA-256. |
| `--latest` | Install the newest version. This version was not tested with EmuPipeline. The checksum is checked only when the source publishes one. In the Control Center, this is the box **Versão mais nova, não testada**. |
| `--allow-unverified` | Install also when no checksum is available. **Terminal only.** Use it only when you trust the source. |

At this time, `ffmpeg` and `igir` do not have a fixed version. To install them, use `--latest`. If the source has no checksum, also use `--allow-unverified`. For `igir`, you can also use `npm install -g igir`.

| Program | Used by step | Where EmuPipeline downloads it |
|---|---|---|
| `ffmpeg`, `ffprobe` | Optimize videos | BtbN FFmpeg-Builds (static build, SHA-256 checked) |
| `igir` | Organize ROMs | igir releases on GitHub |
| `chdman` | Compress ROMs (CHD) | npm package `@emmercm/chdman-linux-*` (static binary, SHA-512 checked) |
| `dolphin-tool` | Compress ROMs (RVZ) | npm package `@emmercm/dolphin-tool-linux-*` (SHA-512 checked) |
| `maxcso` | Compress ROMs (CSO) | npm package `@emmercm/maxcso-linux-*` (SHA-512 checked) |
| `7zz` (7-Zip) | ROM catalog (`.7z` files) | 7-Zip releases on GitHub |
| `magick` (ImageMagick 7) | Convert to WebP, Upscale (post preset, pixel art), Image presets, Image triage, Normalize pictures, Preview | AppImage from the ImageMagick releases on GitHub, fixed version, SHA-256 checked (extracted, so FUSE is not necessary) |
| `upscayl-bin` and its models | Upscale pictures | Upscayl NCNN releases on GitHub, fixed version; models from the Real-ESRGAN release, fixed version. Both SHA-256 checked. It needs Vulkan: a GPU (AMD, Intel, NVIDIA), or Mesa lavapipe on the CPU (slow). |
| `wine`, `findmnt` | Port launchers, ROM catalog | Not downloaded. Install them with your package manager. |

#### Where the programs go

| Destination | Programs | Links | Password |
|---|---|---|---|
| `system` | `/opt/emupipeline/tools/<program>/<version>/` | `/usr/local/bin/` | Yes (root) |
| `user` | `~/.local/opt/emupipeline/tools/<program>/<version>/` | `~/.local/bin/` | No |

The default (`--prefix auto`) is `system` on Bazzite, Fedora, Arch, Debian, and Ubuntu. On SteamOS, the default is `user`, because a SteamOS update can delete files outside your home folder. On Bazzite, `/opt` and `/usr/local` are kept after updates.

How the installation works:

1. EmuPipeline finds the version (the tested version, or the newest with `--latest`) and shows you the plan: version, address, size, destination, and links.
2. It downloads the file to `~/.cache/emupipeline/downloads`.
3. It checks the checksum. If the checksum is wrong, it deletes the download and stops. If there is no checksum, it stops, unless you used `--allow-unverified`.
4. It extracts the file and runs the program once to read its version (a program without a version option must be a Linux executable or a script). If the program does not work, it stops, and the previous version stays in use.
5. It moves the files into a new version folder. Then it points the `current` link to that folder. The previous version stays, so you can go back.
6. It creates the links in the `bin` folder. **It never replaces a file that it did not create.** If `/usr/local/bin/ffmpeg` already exists, EmuPipeline tells you and leaves it.
7. It records the installation. If this fails, the `current` link goes back to the previous version.

`update` installs again when the version is the same but the file changed (different checksum, or for downloads without a checksum, a different address or size). If you installed a version newer than the tested one with `--latest`, `update` without `--latest` keeps it. To go back to the tested version, use `--force`.

For the `system` destination, run the command with `sudo`, or use the Control Center. The Control Center asks for the administrator password with the system window (`pkexec`).

#### How the steps find the programs

The steps look for each program in this order:

1. the path in the settings, section `tools` (for example `tools.chdman.path`). If this file does not exist, the step stops with an error. It does not look for a different copy of the program;
2. the programs that EmuPipeline installed (`user` first, then `system`);
3. older manual installations in `/opt` (for example `/opt/ffmpeg/ffmpeg` or `/opt/igir/igir`);
4. the `PATH`.

Thus a step finds a program that EmuPipeline installed, also when the link folder is not in your `PATH`.

---

## 5. Prepare your folders

EmuPipeline reads the paths from its settings (Control Center → **Settings**, or `emupipeline config`). Paths that are not absolute start from `global.base_dir`.

**One folder for each media type.** Pictures and videos are changed **in place**. When a step replaces a file, the previous file goes to the hidden folder `.emupipeline-original/` in the same folder ([section 8.1](#81-recover-a-deleted-or-replaced-file-the-originals-folder)). Thus there is no "output" folder for pictures or videos.

This is a typical layout:

```text
~/Emulation/tools/downloaded_media/   <- paths.images (the ES-DE media folder)
│   └── <system>/covers, marquees, screenshots…
~/Emulation/tools/downloaded_media/ports/videos  <- paths.videos

~/Documents/emupipeline/          <- global.base_dir
├── dats/
│   ├── FinalBurn Neo (...).dat   <- paths.dat_file
│   └── catver.ini                <- paths.catver_ini (game categories)
├── source/
│   ├── roms/                     <- paths.input_roms
│   └── images/                   <- paths.images_inbox (loose pictures for step 5)
└── output/
    ├── roms/                     <- paths.output_roms
    ├── dats_generated/           <- paths.output_dats
    ├── reports/                  <- paths.output_reports
    ├── logs/                     <- paths.output_logs
    └── gamelist.xml              <- paths.output_xml
```

**To use the program with ES-DE or EmuDeck,** set these paths (the example is for the system `arcade`):

| Key | Value |
|---|---|
| `paths.output_roms` | The ROM folder of the system: `~/ROMs/arcade` (EmuDeck: `~/Emulation/roms/arcade`) |
| `paths.images` | The media folder: `~/ES-DE/downloaded_media` (EmuDeck: `~/Emulation/tools/downloaded_media`) |
| `images.media_folder` | `arcade/covers` (default): the system, then the type of picture |
| `paths.output_xml` | `~/ES-DE/gamelists/arcade/gamelist.xml` |

The name of the system is the name of its ROM folder. Close ES-DE before the step that makes `gamelist.xml`.

**You set only what you use.** The first screen of the Control Center (**Comece aqui**) asks for the base folder, your pictures, your ROMs, your videos, and the DAT. A path that you do not set uses a folder in `global.base_dir`: `media`, `roms`, `dats/arcade.dat`, and `output/…` for the results. A step whose input folder does not exist says so in the step list (`falta: …`) and is not selected.

**How deep the steps read.** `scan.recursive` (default `true`) and `scan.max_depth` (default: no limit; `0` = only the folder, `1` = also its direct subfolders). For ES-DE (`downloaded_media/<system>/<type>/file`), `2` is enough. A step never reads a hidden folder (a name that starts with `.`).

**A file is not processed twice.** EmuPipeline records, by content, each file that a step made and the settings it used (`.emupipeline/state.db`). The next run skips these files. When another step changes the file in place (a preset after the upscale, WebP after normalize), the new file keeps these records. A file that you change, or a different setting (for example a different normalize device), is processed again. Exception: the upscale never enlarges a picture that it enlarged before, also with a different model or scale (the sizes would multiply). To upscale with other settings, restore the original first (`emupipeline trash restore`).

**Important:** Put the DAT file in place before you start. Three steps need it (validate ROMs, organize pictures, make `gamelist.xml`). Two more steps read it themselves (split DAT, organize ROMs).

---

## 6. How the pipeline works

The automatic pipeline runs **7 steps**, in this order. In the Control Center you can change the order of the steps that you select, and save it as a favorite.

```mermaid
flowchart TD
    S([Start]) --> CHK{"Are all required<br/>tools installed?"}
    CHK -- No --> STOP([Stop and show hints])
    CHK -- Yes --> A

    A["1. Split DAT<br/>order 10"] --> B["2. Organize ROMs<br/>order 20"]
    B --> C["3. Compress ROMs<br/>order 25"]
    C --> D["4. Organize pictures<br/>order 50"]
    D --> E["5. Convert to WebP<br/>order 60"]
    E --> F["6. Optimize videos<br/>order 80"]
    F --> G["7. Make gamelist.xml<br/>order 90"]
    G --> Z([Done])

    style S fill:#27ae60,color:#fff
    style Z fill:#27ae60,color:#fff
    style STOP fill:#e74c3c,color:#fff
```

Note: The environment check in this diagram runs when you choose **99** in the menu. The command `emupipeline --pipeline` does not run it. Run `emupipeline --check-env` yourself before `--pipeline`.

### Manual steps

Seven more steps are **not** in the automatic pipeline. You start them yourself, because they take long, need extra programs, or delete data.

```mermaid
flowchart LR
    subgraph MANUAL["Manual steps (pipeline order 999)"]
        V["3. Validate ROMs<br/>find missing and extra games"]
        C["4. Compare folders<br/>find common files"]
        U["7. Upscale pictures<br/>neural network"]
        P["11. Port launchers<br/>make .desktop files"]
        R["13. Image presets<br/>sharpen, restore, logo"]
        T["15. Image triage<br/>report only"]
        N["16. Normalize pictures<br/>size for a 1080p screen"]
    end
```

### What each step gives to the next step

```mermaid
flowchart LR
    DAT["DAT file"] --> S1["Split DAT"]
    S1 -->|"small DAT files<br/>one per driver"| S2["Organize ROMs"]
    S2 -->|"sorted ROMs"| S3["Compress ROMs"]
    IMG["Raw pictures"] --> S5["Organize pictures"]
    DAT --> S5
    S5 -->|"linked pictures"| S6["Convert to WebP"]
    VID["Raw videos"] --> S8["Optimize videos"]
    S3 --> S9["Make gamelist.xml"]
    S6 --> S9
    S8 --> S9
    DAT --> S9
```

### What happens when a step fails

| Command | Behavior |
|---|---|
| `emupipeline --pipeline` | Stops at the first error (default). |
| `emupipeline --pipeline --continue-on-error` | Writes the error to the log and runs the next step. |
| Menu option 99 | Asks you if it must continue. |

---

## 7. The steps in detail

Each step has a **menu number**. Use it with `--step N`.

| Menu # | Name | ID | In pipeline? | Needs DAT? | Group |
|---|---|---|---|---|---|
| 1 | Split DAT | `dat_split` | Yes (10) | No* | ROMs & DATs |
| 2 | Organize ROMs | `rom_manager` | Yes (20) | No* | ROMs & DATs |
| 3 | Validate ROMs | `validate_roms` | No | Yes | ROMs & DATs |
| 4 | Compare folders | `compare_folders` | No | No | ROMs & DATs |
| 5 | Organize pictures | `organize_images` | Yes (50) | Yes | Images |
| 6 | Convert to WebP | `convert_webp` | Yes (60) | No | Images |
| 7 | Upscale pictures | `upscale_images` | No | No | Images |
| 8 | Optimize videos | `optimize_videos` | Yes (80) | No | Video & Metadata |
| 9 | Make gamelist.xml | `generate_metadata` | Yes (90) | Yes | Video & Metadata |
| 11 | Port launchers | `ports_launchers` | No | No | Extras |
| 12 | Compress ROMs | `compress_roms` | Yes (25) | No | ROMs & DATs |
| 13 | Image presets | `image_presets` | No | No | Images |
| 15 | Image triage | `image_triage` | No | No | Images |
| 16 | Normalize pictures | `image_normalize` | No | No | Images |

\* These steps read the DAT file themselves, from `paths.dat_file`.

Run `emupipeline --list-steps` to see this table from your installed version.

### 7.1 Split DAT (`dat_split`)

**Goal:** Cut the large master DAT into small DAT files, one for each driver. Remove games with a blacklist word in the title. The word counts at the start of a word: `hack` removes "(Hack)", not "Shackled". The log shows some of the removed games, and `blacklisted_games.txt` in `paths.output_reports` lists all of them.

**Input:** `paths.dat_file` · **Output:** `paths.output_dats`

If the master file is not a DAT in XML (a web page, a ZIP file, the old ClrMamePro text format, a file that is cut), has no game, or the blacklist removes every game, the step stops with an error and the DATs of the earlier run stay.

DATs that the step wrote in an earlier run and did not write again go to the originals folder (a hidden `.emupipeline-dat-split.json` file lists what the step wrote). Other `*.dat` files in the folder stay. If a file with the same name but other content is there (for example one of yours), it goes to `.emupipeline-original/` first. The master DAT cannot be inside `paths.output_dats`: the configuration refuses it.

```mermaid
flowchart TD
    A["Read each game<br/>in the master DAT"] --> B{"Does the title contain<br/>a blacklist word?"}
    B -- Yes --> X1["Remove it<br/>count: blacklisted"]
    B -- No --> D{"split_by_driver<br/>is true?"}
    D -- Yes --> E["Write one DAT<br/>for each driver"]
    D -- No --> F["Write one DAT<br/>with all games"]
```

BIOS files always stay, also when the title has a blacklist word: without them the games of that system do not start. `roms.generate_bios_file` only puts them in a DAT of their own. Clones stay too: step 2 chooses, because it can see which ROMs you have.

**Settings:** `roms.split_by_driver`, `roms.blacklist`, `roms.generate_bios_file`, `roms.combined_filename`.

### 7.2 Organize ROMs (`rom_manager`)

**Goal:** Check, rename, and sort your ROMs against the DAT files. This step calls the program **igir**.

**Input:** `paths.input_roms` and the DAT files · **Output:** `paths.output_roms`

**What goes to the output folder** (your input files are only copied, never changed):

- Every BIOS that you have. If a game needs a BIOS that is not there, the log tells you.
- With `roms.exclude_clones: true` (the default), one game for each family: the parent if you have it. If you do not have it, the best clone that you have: official versions before hacks and bootlegs, then the order in `roms.filter_regions`.
- With `roms.exclude_clones: false`, all the clones.
- With `roms.organize_subfolders: true`, one subfolder for each driver. The default is `false`, because EmuDeck expects the ZIP files directly in the system folder.

**What stays out is always told.** The log and the report `rom_manager-<date>.csv` list each file that was not copied, and why:

| Reason | What to do |
|---|---|
| Clone of a game that goes | Set `roms.exclude_clones: false` to copy all. |
| Blacklist word in the title | Change `roms.blacklist`. |
| Different content | The name is in the DAT, but the version is different, a file is missing in the ZIP, or the names inside it are different. Use a ROM set of the same version as the DAT. |
| Damaged | The ZIP does not open completely. Download it again. |
| Name that igir cannot open | The name has accents in an old format (latin-1). Rename the file. |
| No disk (CHD) | The ZIP is correct, but the game also needs a CHD file. Put it in `<game>/<disk>.chd`. |
| Not in the DAT | Homebrew, hacks, other files. Copy them yourself if you want them. |
| Repeated | The same game was found in another file. |

Simulate and audit read the ROMs and show the same numbers as the real run.

**The content is checked.** EmuPipeline reads each ZIP file completely before the copy and after it. It reads a good file only one time: later runs read it again only if its size or date changes. For `.7z` files, install 7-Zip (`emupipeline tools install 7zip`).

**A wrong file in the output folder is replaced** if you have the correct one: a ROM of an older version, or a damaged file. The old file goes to `.emupipeline-original/`.

A full FBNeo collection (9,355 ZIP files) needs some minutes, because igir reads all the files two times. The log tells you this.

With `exclude_clones: false`, the setting `roms.merge_mode` controls how clones are stored:

| Mode | Meaning |
|---|---|
| `nonmerged` | Each ZIP file holds everything that the game needs. Uses more space. Easiest. **Recommended for EmuDeck.** |
| `split` | A clone ZIP holds only the files that are different from its parent. |
| `merged` | The parent and all clones are in one ZIP. |

If `igir` is not installed, the step writes an error and stops. Set `roms.enable_igir: false` to skip it.

### 7.3 Validate ROMs (`validate_roms`) — manual

**Goal:** Tell you which ROMs in `paths.input_roms` are good, and which games are missing.

It reads **the content** of each `.zip` file and compares it with the DAT. The name of the file is not sufficient. It only reads your files; it changes nothing. It reads a good file only one time: later runs read it again only if its size or date changes.

| Result | Meaning |
|---|---|
| Complete | The file has all the ROMs of the game. Also: with another file name, with other names inside, or together with the ZIP file of the parent. |
| Incomplete | The name is in the DAT, but ROMs are missing or are from another version. The report names them. |
| No disk (CHD) | The ZIP is good, but the game needs a CHD file that is not in the folder. The content of CHD files is not read. |
| Damaged | The ZIP does not open completely. Download it again. |
| Repeated, piece of a game, not in the DAT | The report tells you which game it is equal to, or part of. |
| `.7z` | Only the name is compared. |

It also tells you which BIOS files are missing.

**Reports** (in `paths.output_reports`): `validate_roms-<date>.csv` has one line for each file. `validation_report.txt` has the missing games, without the games that `roms.blacklist` removes.

### 7.4 Compare folders (`compare_folders`) — manual

**Goal:** Show which files two folders have in common and which files are only in one folder.

It compares the folders `compare.source_a` and `compare.source_b`, with their subfolders. It only reads your files; it changes nothing. Where a file is in the folder is not important: only its name and its content count.

| Result | Meaning |
|---|---|
| em comum | The same name and the same content (SHA-256) on both sides. |
| mesmo nome, conteúdo diferente | The same name, but the content is not the same. |
| mesmo conteúdo, outro nome | The other folder has this content with a different name. The report gives the name. |
| só na pasta A / só na pasta B | The other folder does not have this content with any name. |

It reads the content only of files that have a file of the same size on the other side. The CSV report has all the files. The log also tells you which hidden folders and broken links it did not read. The step stops with an error if the two folders are the same folder, or if one is inside the other.

### 7.5 Organize pictures (`organize_images`)

**Goal:** Give each picture to the correct game. Picture names are often wrong, so the step tries three ways, from exact to fuzzy.

```mermaid
flowchart TD
    A["Take one picture"] --> B{"Is the file extension<br/>in images.valid_extensions?"}
    B -- No --> S1["Skip it"]
    B -- Yes --> C{"Does the file name equal<br/>a ROM name in the DAT?"}
    C -- Yes --> OK["Match found"]
    C -- No --> D{"Does the cleaned name equal<br/>a game title in the DAT?"}
    D -- Yes --> OK
    D -- No --> E{"Is the closest title at least<br/>fuzzy_threshold similar?"}
    E -- Yes --> OK
    E -- No --> NO["No match.<br/>Write the name to<br/>unmatched_images.txt"]
    OK --> F{"images.mode"}
    F -- symlink --> L["Make a relative link<br/>no extra disk space"]
    F -- copy --> CP["Copy the file"]
```

**When two pictures want the same game:** a ROM-name match beats a title match, and a title match beats a fuzzy one; then the higher score wins; then the picture of the game itself beats the picture of a clone (a clone's picture is saved under the parent's name). A later run replaces a placed picture only with a strictly better match.

One game gets one picture: `sf2.png` and `sf2.webp` are the same place. If two pictures are equally good, the region that is first in `roms.filter_regions` wins.

**Names from scrapers:**

| Name | Source | Result |
|---|---|---|
| `Arkanoid (World, older).png` | libretro | The full description finds the exact version, also a clone. |
| `Metal Slug 2-01.png` | LaunchBox | The number at the end does not count. |
| `sf2-image.png`, `sf2-thumb.png` | Skraper | The ending does not count. |
| `sf2-marquee.png`, `sf2-screenshot.png` | Skraper | With `es-de`, the picture is placed only if `images.media_folder` is of that type. |

An empty file, a web page saved as `.png`, or a cut file is never placed. The log gives their names, and the names of close matches, so that you can check them.

**How names are cleaned before the fuzzy test:** The step removes tags such as `(USA)` or `[!]`, changes letters to lowercase, and removes punctuation and extra spaces.

**Pick a good `images.fuzzy_threshold`:**

| Value | Result |
|---|---|
| `1.0` | Only exact cleaned names match. |
| `0.80` | Good balance. **Default.** |
| `0.0` | Everything matches. Many wrong matches. Do not use. |

**A wrong picture is worse than no picture.** The rules for titles:

- A title in the DAT also counts without its subtitle, and by each of its names: "Metal Slug" finds *Metal Slug - Super Vehicle-001*, and "Samurai Spirits" finds *Samurai Shodown / Samurai Spirits*. A short title that two games share ("Dungeons & Dragons") finds none of them.
- `2` and `II` are the same, and so are "The Simpsons" and "Simpsons, The".
- A close match forgives a typing error in a word. It never forgives a different number or an extra word: "KOF 98" is never KOF 97.
- When several games have the same title, the original game wins over a hack, a bootleg, or a homebrew game.

**Where the picture goes (`images.organization_mode`):**

| Value | Result |
|---|---|
| `es-de` | `paths.images/<images.media_folder>/<ROM name>`, where ES-DE looks. If the ROM is in a subfolder of `paths.output_roms`, the picture goes to the same subfolder. If you have a clone in `paths.output_roms`, it gets a picture too: its own, or the one of its family. **Default.** |
| `subfolders` | One folder for each driver (`cps1/sf2.png`). A configuration from an earlier version keeps this value. |
| `flat` | Everything in `paths.images`. |

### 7.6 Convert to WebP (`convert_webp`)

**Goal:** Change PNG and JPG pictures to WebP. The result is much smaller (87% with the 223 pictures of our test) and looks the same.

- The step uses many processes at the same time. This makes it fast.
- It works in `paths.images`. The `.webp` file goes in the same folder. The PNG or JPG goes to `.emupipeline-original/` only after ImageMagick reads the whole WebP without an error.
- If a good `.webp` file of the same picture already exists, it keeps the PNG or JPG in `.emupipeline-original/` and does not convert again. If the `.webp` file is a different picture, both files stay and the log tells you. If the `.webp` file is broken, it converts again.
- `webp.quality` is a number from 1 to 100. The default is 85. Upscale, presets, and normalize use it too when they write a `.webp`. Pixel art that upscale enlarges is written without loss.
- Art with few flat colors (a mask, a simple logo) is written without loss when that file is smaller.
- It does not convert these files, and tells you why: an empty or cut file, a web page saved as `.png`, a picture with a side of more than 16383 pixels (the limit of WebP), and the second of two files that give the same `.webp` (`sf2.jpg` and `sf2.png`).
- Transparency is kept. A logo with a transparent background stays transparent in the WebP file.

**In every picture step** (WebP, upscale, presets, normalize):

- An animation (GIF, animated WebP, APNG) is not touched, because the result would be only its first frame. The summary counts them.
- A photo with a rotation mark (EXIF) is really turned, so it does not lie on its side after the mark is gone.
- The color profile stays in the picture. A CMYK picture becomes sRGB.

### 7.7 Upscale pictures (`upscale_images`) — manual

**Goal:** Make small pictures larger (2×, 3× or 4×) with a neural network.

EmuPipeline uses one upscaler: `upscayl-bin` (Real-ESRGAN models, Vulkan). Install it with `emupipeline tools install upscayl`. This also installs the models.

| Setting | Meaning |
|---|---|
| `upscale.model` | The model. `realesrgan-x4plus` (default): scanned covers, photos, 3D. `realesrgan-x4plus-anime`: 2D art and illustrations. `realesr-animevideov3-x2`/`-x3`/`-x4`: fast, for simple art. |
| `upscale.models_dir` | A folder with your own NCNN models (`<name>.param` and `<name>.bin`). Empty: the installed models. The folder can have any name. |
| `upscale.scale` | `2`, `3` or `4`: the size of the result. |
| `upscale.tile` | `0` (automatic). A smaller number, for example `128`, uses less video memory. |
| `upscale.gpu_id` | `auto`, or the number of the GPU. |
| `upscale.parallel` | Pictures at the same time. With one GPU, use `1`. |
| `upscale.post_preset` | The preset that runs after the upscale (for example `nitidez_upscale`). Default: none, because the network already gives sharp edges; more sharpening adds halos. See [presets](#713-image-presets-image_presets--manual). |
| `upscale.max_long_side` | A picture with a longer side than this, in pixels, is not enlarged. Default `3840` (4K). `0`: no limit. |
| `upscale.route` | `true`: measure each picture first. Enlarge pixel art by nearest neighbour (sharp pixels, no new colors). Default `true` (`false`: the neural network enlarges every picture). |

The summary in the log shows how many pictures the step skipped, why, and which setting changes that. A simulation shows the same numbers as the real run.

The step also skips a file that is empty, cut or not a picture, and a picture whose result would be too large for the format (WebP: 16383 pixels). The log and the report tell you the reason. The network can change very small text: look at the result, and restore the original if you do not like it.

How the step works with each picture:

1. It checks that the model files exist. (The program itself accepts a wrong model name and reports success.)
2. It runs `upscayl-bin` on one picture.
3. It compares the result with the original: the size must be exactly 2×, 3× or 4×, and it must be the same picture. A GPU with a problem can write a black picture and report success; such a result is an error and the original stays.
4. It runs the `post_preset` on the result (ImageMagick). Until here nothing is compressed: the only loss is in the final file.
5. It reads the whole result. Only a result that reads without errors replaces the picture in `paths.images`. The previous picture goes to `.emupipeline-original/`.
6. It records the result. The next run does not enlarge it again (2× does not become 4×). This is also true with a different model or scale, because the sizes would multiply. To enlarge a picture with other settings, restore the original first (`emupipeline trash restore`).

If the program is missing, the step stops with the command that installs it. To find the best `model` and `tile` for your GPU, see [the benchmark](#upscale-benchmark).

#### Add your own NCNN model

`upscayl-bin` runs every NCNN model of the ESRGAN family. To add one:

1. Get the two files of the model: `<name>.param` and `<name>.bin`. (A model in PyTorch format, `.pth`, does not work. It must be converted to NCNN first.)
2. Put both files in one folder, for example `~/Emulation/models/`.
3. Set `upscale.models_dir: ~/Emulation/models` and `upscale.model: <name>`.
4. Run the benchmark to compare it with the installed models.

Before each run, the step checks that both files exist and that the `.param` file starts with the NCNN mark `7767517`.

#### Upscale benchmark

To choose `upscale.model` and `upscale.tile` for your GPU, run:

```bash
emupipeline upscale-bench --images 5 --tiles 0,128,256
```

For each model and tile, EmuPipeline takes pictures from `paths.images` (it does not change them), makes them smaller, enlarges them again with the model, and compares the result with the original picture.

| Column | Meaning |
|---|---|
| `s/imagem` | Seconds for one picture. |
| `RMSE` | Difference from the original. A smaller number is more faithful. |

The table also goes to a CSV file in `paths.output_reports`. Example on a computer without a GPU (Mesa lavapipe, 32×32 picture): `realesrgan-x4plus` 4.66 s, RMSE 0.0487; `realesr-animevideov3-x2` 0.94 s, RMSE 0.0580.

### 7.8 Optimize videos (`optimize_videos`)

**Goal:** Make videos smaller with ffmpeg. Use H.265 (default) or H.264.

```mermaid
flowchart TD
    A["Take one video"] --> B["ffprobe reads<br/>the video codec"]
    B --> C{"smart_skip is true and<br/>codec is already correct?"}
    C -- Yes --> SK["Skip the video"]
    C -- No --> D["ffmpeg writes a<br/>temporary file"]
    D --> X{"Temporary file<br/>is empty?"}
    X -- Yes --> ER["Error. Keep the original."]
    X -- No --> V{"ffprobe: same video, audio and<br/>subtitle streams, same duration?"}
    V -- No --> ER
    V -- Yes --> E["The new video takes the place.<br/>The original goes to .emupipeline-original"]
```

- `videos.crf` sets quality. Lower is better and larger. `28` is good for retro videos.
- Every video, audio, and subtitle track goes into the new `.mp4` (text subtitles become `mov_text`). If the new file has a different number of tracks of any of these kinds, it fails the check and the original stays. Attachments (for example fonts in an MKV) and data tracks are not copied: MP4 cannot hold them. A warning names them for each video. Picture subtitles (PGS, VobSub) do not fit in MP4, so such a video stays as it is (error in the summary).
- The program writes the new file first and replaces the old file only at the end. A crash cannot leave a broken video.
- A file that is empty, cut, not a video, or has only sound is skipped with the reason. It does not stop the other videos. A cut video is remembered, so the next run does not try it again.
- An embedded cover stays as the cover. A video with an odd width or height gets one more line of pixels, because H.265 and H.264 need even sizes.
- The sound is copied. Only a sound that MP4 cannot hold well (PCM, ADPCM, WMA) becomes AAC at 192 kbit/s. The log tells you.
- AV1 is more efficient than H.265. With `codec: libx265`, an AV1 video is skipped too.
- With `smart_skip: false`, a video that the step already made with the same settings is not encoded again.
- ffmpeg uses many CPU cores. Therefore the step uses only half of `global.threads` for its own workers.
- Each converted video gets one log line, for example `game.mkv: 48.0 MB → 19.0 MB (−60%) em 32 s`. If the new file is not smaller, it is thrown away and the old video stays (`ficaram como estavam — o novo não sairia menor` in the summary). The same settings are not tried again on that video.
- Skipped videos do not get a log line. The summary at the end counts them and gives the reason, for example `pulados — já estão em H.265 ou AV1`.
- The summary also shows the space that you saved, and the name of the per-file report (see [section 14](#14-output-files-and-logs)).

### 7.9 Make gamelist.xml (`generate_metadata`)

**Goal:** Write the `gamelist.xml` file that EmulationStation reads. It lists each game with its path, name, a short description (the driver), year, maker, category, and picture. The year and the maker come from the DAT. The categories come from `catver.ini`; a clone without a category gets the one of its original. Videos are not added to the list.

**Output:** `paths.output_xml`

- The game path is relative to the ROM folder, `paths.output_roms` (`./sf2.zip`), as ES-DE reads it. A picture outside that folder gets its full path.
- ES-DE reads the file from `~/ES-DE/gamelists/<system>/gamelist.xml`. **Close ES-DE before you run this step:** while it is open it keeps the old list in memory. It shows the new one only after a restart, and it writes the old data of each game that you change (a favorite, for example).
- Favorites, play counts, and the emulator that you chose in ES-DE stay in the file.
- A `gamelist.xml` that the step cannot read is not touched. The step stops with an error, also in a simulation.
- The simulation says how many games are new, or that the file is already up to date.
- A BIOS (`neogeo.zip`) is not a game and is not added. A year that the DAT does not know (`199?`) is left out. The DAT gives only the year, so ES-DE shows 1 January.
- A game in a folder whose name is not UTF-8 cannot be in the file. The step says which one, and writes the others.
- If nothing changed, the file is not written again.
- **Your text stays.** A name, description, date, maker, category, or picture that is already in the file (yours, or from a scraper) wins over the one from the DAT. The step fills only what is empty, its own old description (`Driver: …`), and a picture that does not exist any more. To use the text of the DAT, delete the field.
- If `paths.catver_ini` is set but the file does not exist or has no categories, a warning says so.

### 7.10 Port launchers (`ports_launchers`) — manual

**Goal:** Make a launcher for each "port" (a native Linux game or a Windows game that runs with Wine).

Each sub-folder of `ports.source_dir` is one port. For each port, the step finds the main program and writes two files to `ports.output_dir`: `autorun.sh` and a `.desktop` file. Use two different folders for the games and the launchers.

| Port type | What the step looks for | What runs |
|---|---|---|
| Linux | A Linux program (found by its content, not by its name), `.AppImage`, `.x86_64`, or `.sh` | The file directly. If it has no execute permission (usual after a zip), the launcher gives it when you open the game |
| Windows | A file in `ports.windows_extensions` (default `.exe`) | The file with `ports.windows_runner` (default `wine`) |

**How the step chooses.** It looks in the folder of the port, then in its sub-folders (4 levels), and stops at the first level with a program. The program with the name of the folder comes first. Crash reporters, installers, and uninstallers come last. If there is more than one, the log says which one it used.

**What the log tells you:** loose files that are not in a folder of their own, launchers whose game is gone (the step does not delete them), and a program that is missing (`wine`, `gamemoderun`, `mangohud`).

Windows games share one Wine folder, `.wine_ports`, in `ports.output_dir`. Proton does not open an `.exe` alone: use `umu-run`.

Options `ports.enable_gamemode` and `ports.enable_mangohud` add `gamemoderun` and `mangohud` before the command, also for Windows games. For Windows ports, `ports.windows_environment` sets extra variables such as `ESYNC` and `FSYNC`.

Each launcher folder and the Wine folder get a `noload.txt`, so that ES-DE shows the `.desktop` files only, and not `autorun.sh` and the programs of Wine too.

If you edited a launcher, the step makes it again and keeps yours in `.emupipeline-original/`, with a warning. A launcher that did not change is not written.

Each name and value goes into `autorun.sh` quoted, so a folder name with spaces, quotes, or `$(…)` cannot run a command. A Linux program runs as `./name` from its folder. In the file name of a launcher, `"`, `$`, `` ` ``, and `\` become `_`, because ES-DE gives the line to a shell. A folder whose name has a control character (for example a line break) or is not UTF-8 is skipped with a warning.

### 7.11 Compress ROMs (`compress_roms`)

**Goal:** Change large disc images into small formats, as EmuDeck does. The step finds the system from the **name of the sub-folder** in `paths.input_roms`.

| Format | Sub-folder names | Program |
|---|---|---|
| **CHD** | `psx` (`ps1`), `ps2`, `dreamcast`, `saturn`, `segacd` (`megacd`), `3do`, `neogeocd`, `pcenginecd` (`tg-cd`), `pcfx`, `amigacd32` (`cd32`), `cdtv`, `cdimono1` (`cdi`) | `chdman` |
| **RVZ** | `gc` (`gamecube`), `wii`, `primehacks` | `DolphinTool` |
| **CSO**, **ZSO** or **CHD** | `psp` | `maxcso` (CHD: `chdman`) |

- Sub-folders with other names are ignored. The log lists the ones with disc images, the discs outside a system folder, and the formats that the step does not compress (for example `.zip`: extract it first).
- If two discs would become the same file (`a.cue` and `a.iso`), only one is compressed. A warning names the other: rename it.
- If the program for a format is missing, the step skips that system and writes a warning.
- If the compressed file exists, the step skips it.
- Other known names of the same system work too, and your own names in `catalog.system_aliases` ([section 11](#11-rom-catalog-compare-devices)).
- A disc list (`.m3u`) changes to the compressed discs when the original discs are not there. It also repairs a list that an earlier compression broke. The previous list goes to `.emupipeline-original/`.
- A `.bin` or track file that a `.cue` or `.gdi` lists is not compressed alone. It goes into the CHD of its `.cue` or `.gdi`, and with `delete_original` it is removed together with it.
- `chdman` cannot read `.img`, `.mdf`, `.pbp`, or `.cdi` files alone. The step skips them ("skipped_unsupported" in the summary, not an error). Convert them to CUE/BIN or GDI first. A `.img` that a `.cue` lists goes in through the `.cue`.
- A PS2 `.iso` is a DVD and becomes a CHD with `chdman createdvd` and the zstd codec, as in EmuDeck: about 4 times faster to make and to read, and about 2% larger. PCSX2 2.0 reads it. For an old emulator, set `compress.dvd_codec` to `chdman`. PS2 CD games come as `.cue`/`.bin` and use `createcd`, like the other systems.
- Files that are not complete discs are skipped, with the reason, and nothing is changed: an empty or cut file, a BIOS in the system folder, a `.cue` or `.gdi` that names a track that is not in the folder, an `.iso` that is not a GameCube or Wii disc. (Without this check, `chdman` runs forever with some of them.)
- A `.bin` without a `.cue` is compressed too, when it is the data track of a disc. A `.cue` made on Windows works, also when the letter case or the accents of its file names do not match. Your `.cue` is not changed.
- Track names in a `.cue` or `.gdi` can have spaces, with or without quotes.
- An RVZ, and the CHD of a DVD, are checked against the source disc: the content must have the same SHA-1. (`dolphin-tool verify` alone accepts a damaged RVZ.) This reads both files once more.
- `compress.delete_original` is `false` by default. If you set it to `true`, the step deletes the source files after a good result (they go to `.emupipeline-original/`). For CSO/ZSO, the step then always does the full check (`verify_level: full`) before it removes the ISO.

### 7.12 Image triage (`image_triage`) — manual

**Goal:** Find pictures that have a problem. **This step only reads.** It does not change, move, or delete a picture.

The step measures each picture in `paths.images` with ImageMagick and gives it zero or more classes:

| Class | Meaning | Setting (default) |
|---|---|---|
| `small` | The long side is less than the limit. | `min_long_side` (640) |
| `broken` | The file is empty, cut, or not a picture. The report tells you the reason. | — |
| `blank` | Almost one color. | `blank_stddev` (0.02) |
| `blurry` | There is little fine detail, compared with the larger detail. | `blur_detail` (0.45) |
| `pixel_art` | Few colors, and the edges have no middle tones. | `pixel_art_max_colors` (256) |
| duplicate | The same picture, also in a different size, format, or quality. A perceptual hash finds the candidates, then the step compares the pixels. | `dhash_distance` (6 of 64 bits) |

The result is two files in `paths.output_reports`: `triagem-<date>.csv` and `triagem-<date>.html` (with small previews, at most 160 px, embedded in the file, so it opens the same from the panel or from disk; above 300 pictures the rest are listed by name). You decide what to do with each picture.

The measurements are kept in `.emupipeline/state.db`, by the content of the file. The next run measures only new or changed pictures. The defaults come from real art with known answers (`docs/EVIDENCE.md`, step 15). Limits: a small drawing with straight edges can be listed as pixel art, and a picture that was enlarged only a little can pass as sharp.

### 7.13 Image presets (`image_presets`) — manual

**Goal:** Apply one preset (a list of ImageMagick operations) to a folder of pictures.

| Setting | Meaning |
|---|---|
| `imaging.apply.preset` | The preset name. |
| `imaging.apply.folders` | Only the pictures in these media folders, for example `marquees`. Empty (default): all the pictures. Use it with the logo and scan presets. |


The step works in `paths.images`, in place. Each result is read completely before it takes the place of the picture; the previous picture goes to `.emupipeline-original/`. A result with an error is not kept. The same preset is not applied twice to a picture. A file that is empty, cut or not a picture is skipped, and so is a picture that the preset would delete completely (a picture of one color). The log and the report tell you the reason. A WebP without loss stays without loss.

**Built-in presets:**

| Preset | For |
|---|---|
| `nitidez_suave`, `nitidez_forte` | Light or strong sharpening. |
| `nitidez_upscale` | Sharpening after an upscale (for `upscale.post_preset`). |
| `pixel_art` | Enlarge 2× by nearest neighbour. |
| `logo_transparente` | Cut the margin and make the white background transparent, from the border to the logo. White inside the logo stays. A picture that already has transparency keeps all its colors. A JPEG or BMP becomes a PNG. |
| `scan_antigo` | Old scan: cut the margin, remove noise, correct faded colors. |
| `capa_desbotada` | Faded or yellow cover: correct each color channel. |
| `jpeg_ruim` | Noise and JPEG blocks: despeckle filter. |
| `normalizar_capa`, `normalizar_logo`, `normalizar_tela` | Used by step 16. |

The restoration presets were chosen by measurement, on real art that was damaged for the test (`docs/EVIDENCE.md`, step 13). Use them only on damaged pictures: a good picture can lose a little.

To clear the background color also inside the logo (for example, in the holes of the letters), make a preset with `{transparent: {inside: true}}`.

**Your own presets.** Add them in `imaging.presets`. Each item is an operation name, or a name with settings:

```yaml
imaging:
  presets:
    minha_capa:
      - {contrast_stretch: {per_channel: true}}
      - {unsharp: {sigma: 0.8, amount: 0.8}}
      - strip
```

Operations: `unsharp`, `adaptive_sharpen`, `auto_level`, `auto_gamma`, `white_balance`, `despeckle`, `median`, `denoise`, `contrast_stretch`, `modulate`, `deskew`, `trim`, `transparent`, `resize`, `extent`, `nearest_scale`, `srgb`, `strip`. Each setting has a type and a range. EmuPipeline checks the presets when it reads the config and stops with the name of the wrong field. No text from the config goes to ImageMagick directly.

**Preview.** In the Control Center, the **Prévia de preset** card shows one picture before and after a preset, side by side. The picture does not change. The preview files go to `<base_dir>/.cache/previews` (only the 40 newest files are kept).

### 7.14 Normalize pictures (`image_normalize`) — manual

**Goal:** Make covers, logos, and screenshots the correct size for your screen, for ES-DE.

Each media folder of ES-DE has a preset, with the size for a 1920×1080 screen:

| Folder | Preset | What it does |
|---|---|---|
| `covers`, `backcovers`, `3dboxes`, `physicalmedia` | `normalizar_capa` | fit in 1024×1024 |
| `marquees` | `normalizar_logo` | cut the margin, white background → transparent (from the border), fit in 800×320 |
| `screenshots`, `titlescreens` | `normalizar_tela` | fit in 1280×960 |

- The step works in `paths.images`, in place. The previous picture goes to `.emupipeline-original/`. A picture that is already smaller keeps its size.
- A picture that is already correct is not saved again, because a JPEG or a WebP loses quality each time. The summary counts it. A logo is correct when it has no margin, has transparency, and fits.
- A logo in JPEG, BMP, or GIF becomes a PNG, because it needs transparency. A PNG or a WebP keeps its format.
- A file that is empty, cut, or not a picture is skipped with the reason. An animation is skipped too.
- The pictures must be in folders with these names (for example `snes/covers`). A folder that is not in `imaging.normalize.profiles` is not touched. `miximages` is not in the list: ES-DE makes miximages itself (its offline generator).
- A picture that was already normalized with the same preset is skipped.

To change the map, set `imaging.normalize.profiles` (folder name → preset name).

---

## 8. Safe modes: dry run and audit

Every step supports three modes.

| Mode | Option | Changes files? | What you get |
|---|---|---|---|
| Normal | *(none)* | **Yes** | The real result |
| Dry run | `--dry-run` | No | Log lines that say what the step would do |
| Audit | `--audit` | No | The log, and a report of all planned actions |

```mermaid
flowchart LR
    CMD["emupipeline option"] --> M{"Which mode?"}
    M -- "none" --> N["NORMAL<br/>read and write files"]
    M -- "--dry-run" --> D["DRY RUN<br/>only write log lines"]
    M -- "--audit" --> A["AUDIT<br/>record each action<br/>in a report"]
    A --> R["audit_report.json<br/>audit_report.html"]
```

**Use this routine for each new library:**

1. Run `emupipeline --pipeline --dry-run`.
2. Run `emupipeline --pipeline --audit`. Open `audit_report.html` in `paths.output_reports`.
3. Read the list of actions. Look at the deletions with care.
4. Run `emupipeline --pipeline`.

Audit and dry-run modes only simulate the work. A step that needs the result of an earlier step can show less data in these modes.

### 8.1 Recover a deleted or replaced file (the originals folder)

In normal mode, some steps remove or replace your files:

- *Convert to WebP* replaces the PNG or JPG after the WebP is good.
- *Upscale pictures* replaces each picture with the larger one.
- *Compress ROMs* removes the `.iso`, `.cue`, and `.bin` files after the CHD, RVZ, or CSO is good.
- *Optimize videos* replaces the old video.
- *Organize pictures* replaces a picture when `images.overwrite` is `true`.
- *Image presets* and *Normalize pictures* replace a picture.

These files are **not deleted**. Each file goes to a hidden folder `.emupipeline-original/` **in its own folder**:

```text
roms/psx/game.iso   →   roms/psx/.emupipeline-original/20261204-153012-a1b2c3/files/game.iso
```

- The file stays on the same disk. EmuPipeline only moves it. It never copies a file.
- The folder contains an empty file `noload.txt`. ES-DE (version 3.1.0 and later) does not show a folder that contains this file. Do not delete it.
- No step reads a hidden folder. Thus a kept original is not compressed, converted, or listed in `gamelist.xml` again.

Each run has an ID, for example `20261204-153012-a1b2c3`. At the end of a run, EmuPipeline shows a line like this:

```text
12 arquivo(s) na pasta de originais (3.4 GB), em .emupipeline-original ao lado de cada
arquivo. O espaço só é liberado com emupipeline trash purge. Para desfazer:
emupipeline trash restore 20261204-153012-a1b2c3 --replace-existing
```

> **Important: the disk space is not free yet.** The kept originals use the same space as before. The space becomes free only after you purge them (step 4 below).

The command is `emupipeline trash`. It also finds the runs of older versions, which used `.emupipeline-trash/` and `~/.local/share/emupipeline/trash/`.

**To put files back:**

1. Show the runs that have kept originals:

   ```bash
   emupipeline trash list
   ```

2. Find the ID of the run. Do a test first. This shows what will occur, and does not move a file:

   ```bash
   emupipeline trash restore 20261204-153012-a1b2c3 --dry-run
   ```

3. Put the files back:

   ```bash
   emupipeline trash restore 20261204-153012-a1b2c3
   ```

   - EmuPipeline puts each file back in its original folder.
   - If a file with that name exists in the original folder, EmuPipeline does **not** replace it. It shows the file as a conflict. To replace it, add `--replace-existing`. Then the current file is kept too, so you can also get it back.
   - EmuPipeline compares each file with its SHA-256 before it moves the file. If the kept file changed, it does not move the file.
   - If the run replaced a file with a file of another name (`kof97.avi` → `kof97.mp4`, `sf2.png` → `sf2.webp`), the restore first puts that new file aside (you can restore it too), so the two files are not left side by side. If you changed the new file after the run (other size or date), EmuPipeline keeps it, does not put the original back, and shows a conflict; `--replace-existing` puts it aside and brings the original back.
   - The same goes for a file the run rewrote under the same name (`mslug.mp4` re-encoded, a picture resized in place): if the file is still the run's own output, the restore puts it aside and brings the original back, with no conflict. If one run renamed a file and then rewrote the new file (`a.png` → `a.webp`, then upscaled), only `a.png` comes back; the in-between `a.webp` stays in the originals folder.
   - If one run put aside the same file twice (for example, two steps changed the same picture), the restore brings back the **first** version: the file as it was before the run. The later versions stay in the originals folder, and the result lists them as `superseded`.
   - If one file cannot be put back (for example, no permission to write in its folder), EmuPipeline shows the file and the reason, puts back the other files, and ends with exit code 1. Run the restore again after you fix the problem.
   - If a line of the run's list (`manifest.jsonl`) is damaged (for example, after a power cut), EmuPipeline skips that line and tells you how many it skipped. The other files still come back.

4. When you are sure that you do not need the old files, purge them. This deletes the files permanently and frees the disk space. When the last run in a folder is purged, the `.emupipeline-original` folder is removed too:

   ```bash
   emupipeline trash purge --older-than 30 --dry-run   # show what will be deleted
   emupipeline trash purge --older-than 30             # delete runs older than 30 days
   ```

If a run is on an external disk that is not connected, `trash list` tells you. Connect the disk and try again.

There is no option that deletes them at once: only `emupipeline trash purge` frees the space.

---

## 9. Command line

```text
emupipeline [options]
```

| Option | Meaning |
|---|---|
| *(no option)* | Open the menu. |
| `--pipeline` | Run the 7 automatic steps. A step whose folder or file you never set is left out, with a message. A folder that you set but does not exist (a disk that is not connected?) is an error. |
| `--step N` | Run one step. `N` is the menu number. |
| `--favorite NAME` | Run a favorite: the saved steps, their order, and the saved options. `--dry-run`, `--audit`, and `--threads` replace the saved values. |
| `--list-steps` | Show all steps and exit. |
| `--skip N[,N...]` | With `--pipeline` only: skip these steps. Example: `--skip 6,8`. Each number must be a step of the pipeline. |
| `--stop-on-error` | With `--pipeline`: stop at the first error. This is the default. |
| `--continue-on-error` | With `--pipeline`: run the next step after an error. |
| `--dry-run` | Do not change files. |
| `--audit` | Do not change files. Make an audit report. |
| `--threads N` | Replace `global.threads` for this run. |
| `--reverify` | Step 12 only (compress ROMs): check the CHD, RVZ, and CSO files that exist already, and make again each one that fails the check. The other steps do not read this option. (Step 6 always checks the picture that it made before.) |
| `--check-env` | Check the external programs, then exit. |
| `--web` | Open the Control Center in the browser. See [section 10](#10-control-center-web-interface). |

Use only one of `--pipeline`, `--step`, `--favorite`, and `--web`. A wrong option or step number stops with a message and exit code 2. `Ctrl+C` stops with exit code 130.
| `--version` | Show the version. |

Other commands:

| Command | Meaning |
|---|---|
| `emupipeline config …` | Show, change, import, and export the settings. See [section 13](#13-configuration-reference). |
| `emupipeline tools …` | Check and install the external programs. See [section 4.2](#42-external-programs). |
| `emupipeline favorites list \| save \| delete` | Show, save, and delete favorites. Example: `emupipeline favorites save "Pictures" --steps 5,7,6`. The steps run in the order of the list. |
| `emupipeline trash list \| restore \| purge` | Put back or delete the files in the trash. See [section 8.1](#81-recover-a-deleted-or-replaced-file-the-originals-folder). |
| `emupipeline catalog …` | The ROM catalog. See [section 11](#11-rom-catalog-compare-devices). |
| `emupipeline upscale-bench` | Measure the upscale models on your GPU. See [the benchmark](#upscale-benchmark). |

### Examples

```bash
# Test the full pipeline without any change
emupipeline --pipeline --dry-run

# Run the full pipeline, but skip video optimization (8)
emupipeline --pipeline --skip 8

# Convert pictures with 12 workers
emupipeline --step 6 --threads 12

# Change one setting, then see it
emupipeline config set videos.crf=23
emupipeline config get videos.crf

# Open the menu
emupipeline
```

### The menu

The menu shows all steps in groups. Type a number and press Enter.

- A step number runs that step.
- `99` runs the full pipeline. It first checks the tools. If a step fails, it asks if it must continue.
- `0` exits.

### Where the settings are

The settings are in a small database: `~/.config/emupipeline/settings.db` (or `$XDG_CONFIG_HOME/emupipeline/settings.db`). To use a different file, set `EMUPIPELINE_SETTINGS`.

```mermaid
flowchart TD
    A["Start"] --> B{"Is there a version<br/>in settings.db?"}
    B -- Yes --> L["Use the newest version"]
    B -- No --> C{"Is there an old config.yaml?<br/>(EMUPIPELINE_CONFIG or ./config.yaml)"}
    C -- Yes --> I["Import it one time<br/>(the file does not change)"] --> L
    C -- No --> N["Nothing is set:<br/>the Control Center opens on Settings"]
    L --> F["Check all values"]
```

- Each save makes a new **version**. The program keeps all versions: who saved (Control Center, terminal, import) and when. You can put back an old version.
- After the one-time import, the program ignores `config.yaml` and writes a warning in the log. Change the settings in the Control Center or with `emupipeline config set`.
- A value that is not valid is never saved. The program shows the field name, the value, and the reason.
- A change that you save while a run is active applies to the next run.

---

## 10. Control Center (web interface)

The Control Center is a web page that runs on your own computer. Use it to choose steps, start a run, and watch the progress and the log.

The first picture of this document shows the main screen. This is the **Settings** window:

![The Settings window, with the options of the video step](docs/images/settings.webp)

### Start it

```bash
emupipeline --web
```

The binary has the Control Center inside. From the source code, install the `[web]` extra first ([section 4.1](#41-the-program)).

The command starts a small server and opens your browser at `http://127.0.0.1:8765/`. Stop the server with `Ctrl+C`.

| Option | Meaning |
|---|---|
| `--port N` | Use a different port. The default is `8765`. |
| `--no-browser` | Do not open the browser. Open the address yourself. |
| `--host ADDRESS` | Listen on a different address. The default is `127.0.0.1` (this computer only). |

> **Warning:** With `--host` set to a network address (for example `0.0.0.0`), the Control Center prints an address with a secret token (`http://…/?token=…`). Open that exact address: the token becomes a browser cookie, and without it every `/api` request gets `401`. A new token is made each time you start the panel. The panel also accepts only this computer's own names and addresses in the `Host` header (this blocks DNS rebinding). The token is the only password: anyone who has the address can start runs and delete files. Do not share it, and do not use `--host 0.0.0.0` on a network that you do not trust. The default (`127.0.0.1`) needs no token.

### The screen

The menu at the top changes the area: **Executar** (run), **Imagens** (pictures), **Catálogo e DATs**, **Resultados** (results), and **Ferramentas e pastas** (tools and folders). While a run is in progress, the menu shows its percentage. **Tema claro** changes to the light theme.

| Card | What it shows | What you can do |
|---|---|---|
| Header | Version, external tools status, server status | Open **Settings** |
| **Settings** (window) | Every setting, in groups, with its range, its choices, its default, and an explanation. A **folder picker** (📁) and a **file picker** (📄: DAT, catver.ini, gamelist.xml, catalog.db) for every path: shortcuts to your home and to SD cards and disks (`/run/media`, `/mnt`, `/media`), a box to type a path, **New folder…**, and a switch for hidden names. The history of versions. | Change and save. A value that is not valid shows its error next to the field (an error of the whole configuration shows at the top), and nothing is saved. JSON that is not finished stays in its box until you fix it. In **History**: see what changed in a version, and put it back. |
| **Steps** (Executar) | All steps in groups, with tags: `manual`, `muda arquivos` (changes files; the previous ones are kept), `falta: …` (a folder or a program that the step needs) | Select steps, or click **Prontos** for the automatic steps that can run now. A message names the ones that stay out, and why |
| **Sequence** (Executar) | The selected steps, in the order in which they run. A warning tells you when an order gives a worse result. | Drag a step, or use ↑ and ↓. **Recommended order** puts them back. |
| **Favorites** (Executar, above the steps) | The saved sequences | Select one to load its steps, order, mode, and options. **Save** keeps what is on the screen, with a name. |
| **Mode** and **Options** (Executar) | Simulate, Audit, or Execute, always visible above the run button | Set how many files run at the same time, stop or continue after an error, and **Check again the CHD/RVZ/CSO** (`--reverify`, step 12 only: it checks the files that the step made before and makes again each one that fails; it is off at each start) |
| **Folders** (Ferramentas e pastas) | Each folder from `paths`. Green: exists. Red: does not exist. Yellow: the program will make it (results). | Open a folder in the file manager |
| **Configuration** (Ferramentas e pastas) | The settings version in use and its base folder | **Edit** opens Settings. **Reload** reads a version that was saved somewhere else (the terminal, another tab). |
| **Progress** (Executar) | Each step with its state and time. While a step runs: files done of total, a bar, counts with clear names, the time left, and the files in work now. When a step ends: the counts, the space saved, and a link to the per-file report. | Cancel the run. After it, **Desfazer** puts back every file that the run replaced |
| **Log** (Executar) | Live log lines | Filter by level, follow, clear |
| **Tools** (Ferramentas e pastas) | Result of the external tools check | Check again, or click **Instalar ou atualizar…** |
| **Tools window** (**Instalar ou atualizar…**) | Each program: state, version, where it is, which steps use it | Choose the destination, see the plan, install, update, remove. See [section 4.2](#42-external-programs). |
| **Image triage** (Imagens) | The newest triage report (step 15): empty, blurry, small, and duplicate pictures, with thumbnails | **View** opens the thumbnails. The triage only reports: nothing changes. |
| **Preset preview** (Imagens, *Testar um ajuste de imagem*) | One picture before and after a preset | Choose a picture and a preset. Nothing changes on disk. See [section 7.13](#713-image-presets-image_presets--manual). |
| **Catalog** (Catálogo e DATs) | The ROM catalog: volumes, DATs, and the share of identified files per system | **DAT…** imports DATs. **Scan…** reads a ROM folder of a device (folder picker, device name, threads, full hash). The output of the command shows live. |
| **Internet DATs** (Catálogo e DATs, *DATs da internet*) | The DATs that you downloaded, by source, and whether each file is intact | **Download** a DAT, and **Pack** the downloads into a backup pack ("only show" is on by default). See [section 12](#12-download-dats-and-make-backup-packs). |
| **Upscale benchmark** (Imagens) | — | **Measure…** times each model on your GPU and compares it with the original (lower RMSE = more faithful). See [the benchmark](#upscale-benchmark). |
| **Originals** (Resultados) | The files that steps replaced and kept in `.emupipeline-original/`, by run, with the space used | **Restore** (it shows what will come back; a file that already exists is replaced only if you agree, and the current one is kept first). **Delete…** removes runs older than N days for good (it shows the space first; `0` deletes all). Both wait while a run is active. |
| **Reports** (Resultados) | Files in `paths.output_reports`. A green dot marks a file from the last run. | Open a report in a new tab. Only `.csv`, `.json`, `.html`, `.txt` and `.log` are served, in a sandbox: a report page cannot run scripts or call the panel. |

A step that needs a missing program shows the tag `falta <program>`. If you start it, the Control Center offers **Install now** first.

Step states: `○` waiting, `►` running, `✓` done, `✗` error, `–` skipped, `■` cancelled.

A step is marked as an error when it raises an error, counts an error, or writes an `ERROR` line to the log. For example, "Organize ROMs" is an error when `igir` is not installed.

### Safety rules

- The page always opens in **Simulate** mode. You must choose **Execute** yourself each time.
- Before a real run, a window lists every step that can delete files with the current config.
- **Cancel** stops the step that is running: files in work finish, and no other file starts. The step shows as cancelled, with the counts of the files that finished. The next steps do not start. (A step that works on the whole folder at once, not file by file, finishes first.)
- A command from a card (catalog scan, DAT import, DAT download, pack, benchmark) and a tool install run as a separate program. **Cancel** stops it: first gently (like `Ctrl+C`), then by force. An install that runs as administrator (`pkexec`, destination `system`) cannot be stopped from the page; close the password window, or wait.
- A command that writes no output for 60 minutes (a tool install: 20 minutes) is stopped, and the log says why.
- Only one run can be active at a time.

### Change the look

The page files are in `src/emupipeline/web/ui/`:

| File | Content |
|---|---|
| `style.css` | Colors and layout. All colors are variables at the top, in `:root`. |
| `index.html` | The structure of the page |
| `app.js` | The behavior. It reads `/api/*` and receives live events from `/api/events`. |
| `settings.js` | The Settings window, the folder and file pickers, and the history |
| `originals.js` | The Originals card |
| `commands.js` | The cards that run a command (catalog, DATs, benchmark) |
| `triage.js` | The Image triage card and its thumbnails |

There is no framework and no build step: edit a file and reload the page.

The colors and fonts come from the box3d Control Center.

### API

The server has a small JSON API. Its description is at `http://127.0.0.1:8765/api/openapi.json`.

---

## 11. ROM catalog (compare devices)

You can keep ROMs on many devices: a PC, handhelds, SD cards, and external disks. The catalog records what each device has. It identifies each file **by its content** (CRC32 and SHA1), not by its name. Then two files with different names but the same content are the same game. Two files with the same name but different content are different.

The catalog is one SQLite file (`catalog.db`). It does not change your ROMs. It only reads them.

> **Status:** The catalog records, identifies, and compares files. It does not copy or delete files: plans for that are not available yet.

### How it works

```mermaid
flowchart LR
    DAT["DAT files<br/>No-Intro, Redump,<br/>MAME, FBNeo"] -->|"catalog import-dat"| DB[("catalog.db")]
    PC["PC folder"] -->|"catalog scan<br/>--device pc"| DB
    SD["SD card or HD<br/>(mounted on the PC)"] -->|"catalog scan<br/>--device hd-1"| DB
    DB -->|"catalog status"| R["What is on each device,<br/>and what the DATs identify"]
```

A handheld that cannot run Python is not a problem. Put its SD card in the PC, and scan the card from the PC. The catalog knows the card by its disk ID (UUID), so the mount folder can change.

### Commands

```bash
# 0. Make the catalog file (scan and import-dat also make it)
emupipeline catalog init

# 1. Import the DAT files that you have (do this again when a DAT changes)
emupipeline catalog import-dat "dats/Nintendo - Game Boy.dat" dats/mame.xml

# 2. Scan each device. Give each device a short name.
emupipeline catalog scan ~/Emulation/roms --device pc
emupipeline catalog scan /run/media/$USER/SDCARD --device handheld-sd
emupipeline catalog scan /media/hd1/psx --device hd-1 --system psx

# 3. See the result
emupipeline catalog devices
emupipeline catalog status
emupipeline catalog status --device handheld-sd

# 4. See what is missing on each device
emupipeline catalog diff pc handheld-sd
emupipeline catalog diff pc handheld-sd --system psx --csv missing.csv
```

| Option of `scan` | Meaning |
|---|---|
| `--device NAME` | Required. The name of the device, for example `pc`, `rg35xx`, `hd-1`. |
| `--system NAME` | All files are of this system. Use it for a folder that holds only one system. |
| `--dry-run` | Count the files only. Do not read their content. Do not write the catalog. |
| `--threads N` | Read N files at the same time. The default is 1, which is best for HDDs and SD cards. Use 4 or more for an SSD. |
| `--full` | Calculate the full hash also for large files. This is slow. See below. |
| `--rescan` | Read all files again, also the files that did not change. |
| `--no-detect-root` | Do not look for `Emulation/roms` or `roms` in the folder. |

The catalog file is `paths.catalog_db` from the settings, or `<base_dir>/output/catalog.db`. Use `--db FILE` to use a different file. When nothing is set, `--db` is necessary.

Only one scan of a catalog runs at a time (terminal or panel). A second scan stops with an error. The scan follows links to folders and files, for example games on an SD card. It does not follow a link to a folder that the same scan already reads (a loop, or the same games twice). FIFOs and devices count as ignored. If the disk of a link is not connected, the scan shows a warning and removes nothing. When a scan finds no files in a folder that had files in the catalog (for example, a network share that is not mounted), it removes nothing and shows a warning.

### What the scan does with each file

| File | How the catalog identifies it | What it reads |
|---|---|---|
| `.zip` | Name, size, and CRC32 of each file inside, from the zip index | The index only |
| `.7z` | The same, with the `7z` program | The index only |
| `.chd` | The SHA1 in the CHD header. MAME DATs use this SHA1 for disks. | 124 bytes |
| `.cue`, `.gdi` | Full hash, and the list of tracks that belong to the game | A small text file |
| `.m3u` | The list of discs. It is not identified, because DATs do not list it. | A small text file |
| Other ROMs (`.sfc`, `.gba`, `.iso`, `.bin`…) | Full CRC32 and SHA1 | The full file |
| `.rvz`, `.cso`, `.wbfs`, `.pbp`… | A quick fingerprint (size, first MB, last MB) | 2 MB |

- Files larger than `catalog.full_hash_max_mb` (default 1024 MB) also get only the quick fingerprint. Use `--full` to get the full hash.
- A quick fingerprint finds the same file on two devices. It cannot match a DAT.
- RVZ, CSO and similar formats change the data. Their hash never matches the DAT of the original disc.
- The scan skips images, videos, text files, saves, hidden folders, and frontend folders such as `media` and `downloaded_media`. The result shows how many files of each extension, which folder names, and which links stayed out. PICO-8 cartridges (`.p8.png`) and the audio tracks that a `.cue` or `.gdi` names are read. Add your own names in `catalog.ignore_dirs`, `catalog.ignore_files`, and `catalog.ignore_extensions`. To read a name of the standard list, write it with `!`: `"!titles"` in `ignore_dirs`, `"!ogg"` in `ignore_extensions`. Folder and file names accept `*` (any text) and `?` (one character), without case: `*.bak`, `backup*`. Brackets are plain text, so `Game [USA].zip` is only that name.
- A folder that cannot be read is reported, and nothing in it is removed from the catalog. File and folder names that are not valid UTF-8 (for example Latin-1 names from an old disk) are cataloged too: the catalog keeps their original bytes, a new scan finds the same entry, and `status` and `devices` show the bad bytes as `\xe9`.

**Second scan:** a file with the same size and the same date as in the last scan is not read again. The second scan of a large disk is fast. A file that had an error is read again each time.

**Deleted files:** a file that is not on the device anymore is removed from the catalog after a full scan. An interrupted scan (`Ctrl+C`) does not remove anything.

### Compare two devices

`catalog diff ONE OTHER` compares the last scans. Scan both devices again first, if the files changed.

| List | Meaning |
|---|---|
| Falta em … | Games that are only on the other device, with the space that they need |
| Iguais, com outro nome ou pasta | The same content with a different file name or in a different folder. You do not need to copy it. |
| Mesmo nome, mas outro formato ou versão | The same name and system, but different content: for example, `Game.iso` on one device and `Game.chd` on the other, or a different version |
| Mesmo nome, mas não deu para comparar | The same name and system, but one of the files had an error, or an older `--full` scan did not record the quick fingerprint. Scan both devices again with `--rescan`. |

- A device scanned with `--full` compares correctly with a device scanned without it.
- A `.cue` or `.gdi` counts as one game with its tracks. A `.m3u` is not a game: its discs are compared one by one.
- The screen shows the first 20 games of each list. `--csv FILE` writes all of them to a new file. It does not replace a file.
- If the last scan of a device did not finish, the command shows a warning, because the list can be wrong.

### Read the status table

| Column | Meaning |
|---|---|
| Arquivos | Number of files |
| Unidades | Units to identify: each file inside a zip or 7z, and each loose file |
| Identif. | Units whose SHA1, or CRC32 and size, match a file in an imported DAT |
| Não identif. | Units that no DAT knows: hacks, translations, homebrew, bad dumps, or a DAT that you did not import |
| Só rápido | Files with only the quick fingerprint |
| Erros | Files that the scan could not read (for example a damaged zip) |

### System names

Each device can use a different folder name for the same system. The catalog uses one name for each system. It knows the folder names of ES-DE, EmuDeck, Batocera, and RetroBat:

| Folder names | System |
|---|---|
| `psx`, `ps1`, `PS1`, `playstation`, `sony-playstation` | `psx` |
| `megadrive`, `genesis`, `md` | `megadrive` |
| `gc`, `gamecube`, `ngc` | `gc` |
| `pcengine`, `pce`, `tg16`, `turbografx16` | `pcengine` |
| `wonderswan`, `ws`, `wswan` | `wonderswan` |
| `amiga`, `amiga500`, `amiga1200`, `amiga4000` | `amiga` |

The full table is in `src/emupipeline/catalog/systems.py`. Arcade sets of different versions (`mame`, `mame2003plus`, `fbneo`) stay separate, because a zip for one version does not work with another version. Add your own folder names in `catalog.system_aliases`.

---

## 12. Download DATs and make backup packs

EmuPipeline can download the DAT files that are free to download (FBNeo, MAME, and the libretro database), and collect what it downloaded into one folder that you can keep as a backup.

```text
emupipeline dats list [source]                 what each source offers (fbneo, libretro, mame)
emupipeline dats fetch fbneo                   download the default DAT (libretro needs names or --match)
emupipeline dats status                        what you have, and whether the files are intact
emupipeline dats check [source]                do the sources still answer? (needs internet)
emupipeline archive pack [--out DIR] [--dry-run]   collect what was downloaded (tools and DATs)
emupipeline archive verify DIR                 check a pack against its manifest
```

DATs go to `paths.dats_dir` (default `<base_dir>/dats`). An older version is never deleted; it is kept in `versions/`. `archive pack` writes `MANIFEST.json` (where each file came from), `SHA256SUMS` and a README. The Control Center has a card for both (download, per-file state, pack with "only show" on by default). It only packs: **nothing is uploaded**. The pack grants no license; each file keeps its authors' license.

## 13. Configuration reference

Change the settings in the Control Center (**Settings**). Each field shows its explanation, its range, and its default. In the terminal:

| Command | Meaning |
|---|---|
| `emupipeline config show [--json]` | Show the current version. |
| `emupipeline config get videos.crf` | Show one value (with the default if you did not set it). |
| `emupipeline config set videos.crf=23 scan.max_depth=2` | Save a new version. The value is read as JSON (`23`, `true`, `null`, `[".png"]`); other text stays text. |
| `emupipeline config unset videos.crf` | Use the default again. |
| `emupipeline config history` | List the versions. |
| `emupipeline config restore 3` | Put back version 3 (as a new version). |
| `emupipeline config export backup.json` | Write the current version to a file (backup, or another computer). |
| `emupipeline config import backup.json` | Save a file as a new version. An old `config.yaml` also works. |

```mermaid
mindmap
  root((settings))
    global
      base_dir
      logging_level
      threads
    paths
      dat_file
      images, images_inbox, videos
      input and output folders
    scan
      recursive
      max_depth
    roms
      merge_mode
      filter_regions
      blacklist
    images
      mode
      fuzzy_threshold
    webp
      quality
    upscale
      model
      scale
    videos
      codec
      crf
    imaging
      presets
      triage
      normalize
    compress
      verify_level
    safety
      breaker
    catalog
    tools
```

### Main settings

| Section | Key | Default | Meaning |
|---|---|---|---|
| `global` | `base_dir` | `~/emupipeline` | Root folder. Relative paths start here. |
| `global` | `logging_level` | `INFO` | `DEBUG`, `INFO`, `WARNING`, or `ERROR`. |
| `global` | `threads` | one for each CPU core, maximum 8 | Number of files processed at the same time. |
| `global` | `structured_logging` | `false` | `true` writes the log file as JSON. |
| `roms` | `merge_mode` | `nonmerged` | `nonmerged`, `split`, or `merged`. |
| `roms` | `filter_regions` | `WORLD,USA` | Which clone stays when you do not have the parent: comma-separated codes of 2–5 letters (normalized to upper case). It is used only when `exclude_clones` is `true`. |
| `roms` | `exclude_clones` | `true` | Do not copy the clone of a game that you have. |
| `roms` | `organize_subfolders` | `false` | One subfolder for each driver. |
| `roms` | `blacklist` | empty | Remove games with these words in the title. |
| `roms` | `threads_io` | `4` | IGIR threads. Use 2–4 for an HDD, up to 8 for an SSD. |
| `images` | `mode` | `symlink` | `symlink` or `copy`. Use `copy` for external disks. |
| `images` | `organization_mode` | `es-de` | `es-de` (where ES-DE looks), `subfolders` (by driver), or `flat`. |
| `images` | `media_folder` | `arcade/covers` | With `es-de`: `<system>/<type of picture>` in `paths.images`. |
| `images` | `fuzzy_threshold` | `0.80` | From 0.0 to 1.0. |
| `images` | `fuzzy_action` | `place` | `place`: use close matches too. `report_only`: only write close matches in the report. An exact match always wins over a close match. |
| `webp` | `quality` | `85` | From 1 to 100. |
| `videos` | `codec` | `libx265` | `libx265` or `libx264`. |
| `videos` | `crf` | `28` | From 0 to 51. Lower is better quality. |
| `videos` | `smart_skip` | `true` | Skip videos that already have the target codec. |
| `upscale` | `model` | `realesrgan-x4plus` | See [section 7.7](#77-upscale-pictures-upscale_images--manual). |
| `upscale` | `scale` | `2` | `2`, `3` or `4`. |
| `scan` | `recursive` | `true` | `false`: read only the configured folder. |
| `scan` | `max_depth` | not set | Folder levels to read (`0` = only the folder). Not set: no limit. |
| `compress` | `delete_original` | `false` | Delete the source disc image after a good result. |
| `compress` | `output_dir` | `""` | Empty means "in the same folder". |
| `compress` | `rvz_compression` | `zstd` | `zstd`, `bzip2`, `lzma`, `lzma2`, or `none`. |
| `compress` | `rvz_level` | `5` | From 1 to 9. |
| `compress` | `psp_format` | `cso` | `cso`, `zso`, or `chd`. `chd` is faster to make and to read, and about the same size. PPSSPP 1.17 reads it. |
| `compress` | `dvd_codec` | `zstd` | Codec for the CHD of a DVD (PS2 `.iso`, PSP as `chd`). `zstd`: fast. `chdman`: its default codecs, slower and about 2% smaller. |
| `compress` | `verify_level` | `basic` | `basic` or `full`. `full` also decompresses each CSO/ZSO and compares it with the source. It is slow. With `delete_original: true`, CSO/ZSO always use `full`. |
| `safety` | `breaker.max_consecutive_errors` | `10` | Stop the step after this number of errors in sequence. |
| `safety` | `breaker.max_error_ratio` | `0.20` | Stop the step when this part of the attempted files fails… |
| `safety` | `breaker.min_errors` | `3` | …and at least this number of files failed. Skipped files do not count. |
| `safety` | `breaker.steps` | `{}` | Different limits for one step, by step id. Example: `{optimize_videos: {max_consecutive_errors: 5}}`. Only the four `breaker` keys above; an unknown step id or key is refused. |
| `safety` | `breaker.enabled` | `true` | `false`: never stop a step for errors. |
| `paths` | `images` | `media` | The picture library. Steps 6, 7, 13, 15 and 16 work here, in place. |
| `paths` | `images_inbox` | not set | Loose pictures that step 5 puts into `paths.images`. Not set: step 5 does not run. |
| `paths` | `videos` | not set | Videos. Step 8 works here, in place. |
| `paths` | `dats_dir` | not set | Where `emupipeline dats fetch` saves DATs. Not set: `<base_dir>/dats`. |
| `paths` | `catalog_db` | not set | File of the ROM catalog. Not set: `<base_dir>/output/catalog.db`. |
| `catalog` | `full_hash_max_mb` | `1024` | Larger files get only a quick fingerprint. `0`: all files. |
| `catalog` | `system_aliases` | `{}` | Your folder names, for example `"Jogos PS1": psx`. |
| `catalog` | `ignore_dirs` | `[]` | More folder names that the scan skips. `*` and `?` are wildcards. `!name` reads a folder of the standard list. |
| `catalog` | `ignore_files` | `[]` | File names that the scan skips, for example `*.bak`. `*` and `?` are wildcards. |
| `catalog` | `ignore_extensions` | `[]` | More file extensions that the scan skips. `!ogg` reads an extension of the standard list. |

> **Check delete settings.** Pictures and videos are changed in place, and `compress.delete_original` removes the source disc images. You can put every previous file back ([section 8.1](#81-recover-a-deleted-or-replaced-file-the-originals-folder)).

### Environment variable

| Variable | Meaning |
|---|---|
| `EMUPIPELINE_SETTINGS` | Full path to the settings database. Default: `~/.config/emupipeline/settings.db`. |
| `EMUPIPELINE_CONFIG` | An old `config.yaml` to import one time, when the database is empty. |

---

## 14. Output files and logs

| File | Made by | Folder | Content |
|---|---|---|---|
| `pipeline.log` | All steps | `paths.output_logs` | The full log. Old files rotate automatically. |
| `*.dat` | Split DAT | `paths.output_dats` | Small DAT files. |
| `gamelist.xml` | gamelist step | `paths.output_xml` | Game list for EmulationStation. |
| `validation_report.txt` | Validate ROMs | `paths.output_reports` | Missing and extra games. |
| `unmatched_images.txt` | Organize pictures | `paths.output_reports` | Pictures with no game. |
| `metrics.json` | `--pipeline` | `paths.output_reports` | Time and counts for each step. |
| `<step>-<date>.csv` | Steps that handle files one by one (videos, WebP, ROM compression, organize pictures, compare folders), only in Execute mode | `paths.output_reports` | One line for each file: result, reason, size before and after, change in %, seconds, details. Open it in a spreadsheet program. |
| `audit_report.json`, `audit_report.html` | `--audit` with `--pipeline` | `paths.output_reports` | List of planned actions. |
| `catalog.db` | `emupipeline catalog` | `paths.catalog_db` | The ROM catalog (SQLite). You can copy it to other computers. |

### Log format

In the default setting, log lines are plain text. Set `global.structured_logging: true` to write JSON lines in the log file. Each JSON line has these fields:

| Field | Meaning |
|---|---|
| `ts`, `level`, `logger`, `msg`, `thread` | Time, severity, source, message, thread ID |
| `run_id` | A random ID. It is the same for all lines in one run. Use it to find all lines of one run. |
| `step`, `file`, `duration_s`, `stats` | Added when the log line has them |

---

## 15. Troubleshooting

| Problem | Cause | Solution |
|---|---|---|
| `Nada configurado ainda` | The settings database is empty, and there is no old `config.yaml` to import. | Open `emupipeline --web` and fill in **Settings**, or run `emupipeline config import <file>`. |
| `config.yaml antigo: … ignorado` in the log | The settings are in the database now. The program does not read the file again. | Change the settings in the Control Center or with `emupipeline config set`. To use the file: `emupipeline config import config.yaml`. |
| `ERRO DE CONFIGURAÇÃO` with a field name | A value is not valid. Nothing was saved. | Read the field name and message. Correct the value. |
| "Outra janela gravou a versão N enquanto você editava" | Somebody saved a version (another tab, the terminal) after you opened Settings. | Settings reads the new version and keeps your changes on top of it. Check them and save again. |
| `igir não encontrado` | igir is not installed. | `npm install -g igir`. Or set `roms.enable_igir: false`. |
| ffmpeg errors | ffmpeg is missing or old. | Install ffmpeg 4.0 or newer. Run `ffmpeg -version`. |
| `ImageMagick 7 (magick) não encontrado` | ImageMagick 7 is missing. The picture steps (Convert to WebP, Upscale, Image presets, Image triage, Normalize pictures) stop at the start, in every mode, before any file. | `emupipeline tools install imagemagick` |
| `upscayl-bin (Real-ESRGAN NCNN) (upscayl-bin) não encontrado` | The Upscale step stops at the start. | `emupipeline tools install upscayl` |
| A step: program not found | The path in `tools.<id>.path` is wrong. | Correct the path. Make the file executable. Or remove the line, to use the program that `emupipeline tools install` installed. |
| Many pictures have no match | `fuzzy_threshold` is too high, or names are very different. | Try `0.70`. Read `unmatched_images.txt`. |
| Step says "DAT não encontrado" | `paths.dat_file` is wrong. | Correct the path. |
| Compress step: `ROM(s) em … precisam do chdman` | The tool for that format is missing. The step stops before it compresses anything, in every mode. | `emupipeline tools install chdman` (or `dolphin-tool`, `maxcso`). |
| Compress step skips a system | The folder name is not in the list. | Rename the folder. |
| `--web` says that packages are missing | Installed from the source code without the `[web]` extra. | `pip install -e ".[web]"`, or use the binary. |
| `catalog status` shows 0% identified | No DAT is imported, or the DAT is for a different system or version. | Run `catalog import-dat` with the correct DAT. |
| `catalog scan` reports "7-Zip não instalado" | The `7z` program is missing. The scan then uses a hash of the whole `.7z` file. | Install `p7zip` or `7zip`, then run the scan again. |
| The same SD card appears as a new volume after each scan | `findmnt` is missing, or the disk has no UUID (network folders). The catalog then uses the folder path. | Install `util-linux`, or mount the card at the same folder each time. |
| `tools install` says "precisa de root" | The `system` destination needs administrator rights. | Run the command with `sudo`, or add `--prefix user`. |
| `tools install` fails with "HTTP Error 403" from api.github.com | The GitHub API allows 60 requests per hour without a token. | Wait one hour, or set `GITHUB_TOKEN` in your environment. For FFmpeg, EmuPipeline then uses a fixed download address. |
| A step says "falta chdman" (or another program) | The program is not installed, or it is not where EmuPipeline looks. | Run `emupipeline tools install chdman`, or open **Tools** in the Control Center. |
| `--tui` says that it was removed | The text interface was removed. | Use `emupipeline --web`. |
| The Control Center does not open | The port is in use, or the browser did not start. | Use `--port 8800`, or open the address shown in the terminal. |

For more detail, set `global.logging_level: DEBUG` and read `pipeline.log`.

---

## 16. For developers

### 16.1 Layers

```mermaid
graph TB
    subgraph UI["User interface"]
        CLI["cli.py<br/>menu and options"]
        WEB["web/server.py + web/ui<br/>Control Center"]
    end

    subgraph REG["Registry (registry.py)"]
        AUTO["Finds steps in steps/<br/>and in plugins"]
    end

    subgraph CAT["Catalog (catalog/*.py)"]
        CATS["scanner, identify, dats,<br/>systems, status, db (SQLite)"]
    end

    subgraph STEPS["Steps (steps/*.py)"]
        S["15 step classes"]
    end

    subgraph CORE["Core (core/*.py)"]
        CFG["config.py<br/>config_schema.py"]
        PROC["processor.py<br/>BaseProcessor, WholeRunStep"]
        DAT["dat_manager.py, dat_parser.py<br/>DatMaster, DAT reader"]
        MODE["execution_mode.py<br/>modes and AuditReport"]
        TXN["transaction.py<br/>safe file writes"]
        MET["metrics.py"]
        LOG["logger.py"]
        ENV["env_checker.py"]
    end

    CLI --> REG
    WEB --> REG
    REG --> STEPS
    STEPS --> CORE
    CLI --> CAT
    CAT --> CORE
```

### 16.2 Step base classes

Every step class has a `meta` object (`StepMeta`) and a `run()` method.

| Base class | Use it when | You write |
|---|---|---|
| `BaseProcessor` | The step handles many files, one by one, in parallel | `process_file(path)` |
| `WholeRunStep` | The step works on a whole folder in one run | `run()` |

`BaseProcessor` gives you:

- `scan()` to list files;
- `run_parallel()` to use threads;
- `update_stat()` to count results (use it; it is thread-safe);
- `note(before=, after=, detail=)` inside `process_file()` to give file sizes and a short detail. The sizes go into the "space saved" line and the per-file report;
- `begin_files()`, `record_file()` and `end_files()` for a step that has its own loop. They give the same progress, summary and report as `run_parallel()`;
- `stat_labels` to give clear names to your result keys (general names are in `core/progress.py`);
- `run_subprocess()` to call a program, with a time limit and optional retries;
- the current mode and the audit report.

```mermaid
classDiagram
    class StepMeta {
        id
        menu_number
        label
        group
        description
        requires_dat
        pipeline_order
    }
    class BaseProcessor {
        run_parallel()
        scan()
        update_stat()
        note()
        record_file()
        run_subprocess()
        process_file()*
    }
    class WholeRunStep {
        run()*
    }
    class ExecutionMode {
        NORMAL
        DRY_RUN
        AUDIT
    }
    class AuditReport {
        record()
        export_json()
        export_html()
    }
    BaseProcessor <|-- WholeRunStep
    BaseProcessor --> ExecutionMode
    BaseProcessor --> AuditReport
    BaseProcessor --> StepMeta
```

### 16.3 Add a new step

1. Make `src/emupipeline/steps/step_<name>.py`.
2. Make a class. Add the `@register` decorator and a `StepMeta`.
3. Use a free `menu_number`. Use `pipeline_order = 999` for a manual step.
4. In your code, check the mode before you write any file. In `DRY_RUN`, only log. In `AUDIT`, call `self._audit.record(...)`.
5. Add tests in `tests/unit/test_steps/`.

```python
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta


@register
class HelloStep(WholeRunStep):
    meta = StepMeta(
        id="hello",
        menu_number=20,
        label="Say hello",
        group="Extras",
        description="Example step.",
        pipeline_order=999,
    )

    def run(self, **kwargs):
        self.logger.info("Hello")
        self.update_stat("processed")
```

Outside packages can add steps with the entry point group `emupipeline.steps` in their `pyproject.toml`.

### 16.4 Safe file writes

`StagingTransaction` writes to a temporary file first. At the end it renames the file to its final name in one operation. If an error occurs, it deletes the temporary files. Therefore a crash does not leave half-written files.

### 16.5 Tests

```bash
pip install -e ".[dev]"

pytest                 # all tests, with coverage (minimum 75%)
pytest --no-cov -q     # faster, no coverage
pytest tests/unit/test_steps/test_convert.py -v   # one file
```

| Folder | Content |
|---|---|
| `tests/unit/` | Tests for core modules and each step |
| `tests/integration/` | Steps with real files and the real programs (ImageMagick, ffmpeg, chdman, igir…), and the Control Center in a real browser (Playwright). A test is skipped when its program is missing; the CI installs them. |
| `tests/e2e/` | Full run with sample data |
| `tests/conventions/` | The rules of `CLAUDE.md`, checked on the source code (for example: no direct delete in a step, one place for each external program) |
| `tests/conftest.py` | Shared fixtures: `tmp_project`, `sample_dat`, `config_factory` |

Use `config_factory` in a test to get an isolated config. Each test has its own settings database (`EMUPIPELINE_SETTINGS`), and the suite never reads your real settings.

The safety modules (originals folder, paths, verify, presets, imaging, and others) also have a mutation test: `.github/scripts/mutation_gate.sh` (about 2 minutes). Every planted defect must make a test fail.

### 16.6 Code quality

```bash
ruff check src/ tests/          # lint
ruff format --check src/ tests/ # format
mypy src/emupipeline/           # types
pre-commit install              # run checks before each commit
```

GitHub Actions runs these checks and the tests on Python 3.11, 3.12, 3.13, and 3.14, on every push.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the contribution rules and [CHANGELOG.md](CHANGELOG.md) for the version history.

---

## 17. Glossary

| Term | Meaning |
|---|---|
| **Audit mode** | A mode that records all planned actions in a report. It does not change files. |
| **Bigram** | A pair of letters next to each other. The picture matcher uses bigrams to find similar names fast. |
| **Blacklist** | A list of words. A game with one of these words in its title is removed. |
| **Catalog** | A SQLite file that records the ROMs of each device, identified by content. |
| **catver.ini** | A file that gives a category to each arcade game. |
| **CHD** | A compressed disc-image format (MAME). |
| **Clone** | A game that is a changed copy of a parent game. |
| **CRF** | "Constant Rate Factor". It sets video quality in ffmpeg. 0 is best and 51 is worst. |
| **CSO / ZSO** | Compressed PSP disc-image formats. |
| **DAT file** | An XML list of correct games and their checksums. |
| **Driver** | The hardware that a game runs on. |
| **Dry run** | A mode that writes log lines only. It does not change files. |
| **EmulationStation** | A game menu program. It reads `gamelist.xml`. |
| **Fingerprint (quick)** | A short hash of the size, the first MB and the last MB of a file. It finds the same file on two devices. It cannot match a DAT. |
| **Fuzzy match** | A test that finds names that are almost the same. |
| **gamelist.xml** | The game list file for EmulationStation. |
| **H.265 (HEVC)** | A video codec that makes smaller files than H.264. |
| **IGIR** | A program that checks and sorts ROMs against DAT files. |
| **Menu number** | The number of a step in the menu and in `--step N`. |
| **Merge mode** | How clone games are stored: `nonmerged`, `split`, or `merged`. |
| **Pipeline** | A group of steps that run in a fixed order. |
| **Pipeline order** | A number. Steps with a low number run first. `999` means "manual only". |
| **Port** | A game that runs on Linux directly, or on Windows through Wine. |
| **ROM** | A file that holds a game. |
| **RVZ** | A compressed disc-image format for GameCube and Wii. |
| **Smart skip** | Skip a video when its codec is already correct. |
| **Step** | One task in the pipeline. |
| **Symlink** | A small file that points to another file. It uses almost no disk space. |
| **Unit** | In the catalog: one file inside a zip or 7z, or one loose file. The catalog identifies each unit. |
| **Upscale** | Make a picture larger with a neural network. |
| **WebP** | A picture format that gives small files. |

---

EmuPipeline 5.0 · [Issues](https://github.com/rtasistemas/evs/issues) · [Releases](https://github.com/rtasistemas/evs/releases) · [Changelog](CHANGELOG.md)
