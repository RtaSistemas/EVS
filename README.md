![EmuPipeline: messy files in, game library out](docs/images/cover.webp)

# EmuPipeline

**EmuPipeline cleans and prepares your retro game library.** It sorts ROMs, gives each picture to the correct game, and makes pictures, videos, and discs smaller. It also writes the game list that EmulationStation reads.

[![CI](https://github.com/rtasistemas/evs/actions/workflows/ci.yml/badge.svg)](https://github.com/rtasistemas/evs/actions)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://python.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](pyproject.toml)

Version 5.1 · Linux PC (desktop) · ES-DE and EmuDeck · FBNeo and MAME arcade sets

You can use the **Control Center**, a page that opens in your browser, or the terminal. The text on the screen is in Portuguese.

![The Control Center after a run of six steps](docs/images/control-center.webp)

## What it does

| Before | After |
|---|---|
| ROMs are in no special order. | ROMs are sorted and have correct names. |
| Pictures have random names. | Each picture is with its game. |
| PNG and JPG pictures are large. | WebP pictures are much smaller and look the same. |
| Videos use different formats. | Videos use H.265. |
| Disc images are large. | Discs are CHD, RVZ, or CSO files. |
| There is no game list. | EmulationStation has a `gamelist.xml` file. |

```mermaid
flowchart LR
    A["Your files<br/>ROMs, pictures, videos"] --> B["EmuPipeline"]
    D["DAT file<br/>list of correct games"] --> B
    B --> C["Sorted ROMs"]
    B --> E["Pictures with<br/>the correct names"]
    B --> F["Small videos<br/>and discs"]
    B --> G["gamelist.xml"]
```

## Your files are safe

- A **simulation** shows what will occur and changes nothing. The Control Center always starts in this mode.
- EmuPipeline does not delete a file that it replaces. It moves the file to a hidden folder, and you can [put it back](docs/recover-files.md).
- A step reads the full new file before it replaces the old file.

## Install

You do not need Python. You need a 64-bit Linux PC with glibc 2.39 or newer (for example Ubuntu 24.04, Fedora 40, Bazzite, or Arch).

1. Download `emupipeline-linux-x86_64.tar.gz` and its `.sha256` file from the [Releases page](https://github.com/rtasistemas/evs/releases/latest).
2. Open a terminal in the folder of the download.
3. Run these commands:

```bash
sha256sum -c emupipeline-linux-x86_64.tar.gz.sha256
tar -xzf emupipeline-linux-x86_64.tar.gz
mkdir -p ~/.local/bin && mv emupipeline ~/.local/bin/
emupipeline --version
```

To install from the source code, see [Install](docs/install.md#install-from-the-source-code).

## First use

1. Start the Control Center:

   ```bash
   emupipeline --web
   ```

2. Fill in the **Comece aqui** screen: your folders and your DAT file. See [Prepare your folders](docs/folders.md).
3. Open **Ferramentas e pastas**. Click **Instalar ou atualizar…** to install the programs that are missing.
4. Open **Executar**. Click **Marcar os prontos** to select the steps that can run now.
5. Keep the mode on **Simular**. Start the run and read the result.
6. Select the **Executar** mode and start the run again. Your files change now.

To do the same work in the terminal:

```bash
emupipeline tools install --missing   # install the missing programs
emupipeline --pipeline --dry-run      # simulate
emupipeline --pipeline                # the real run
```

## Guides

| Guide | Read it to |
|---|---|
| [Install](docs/install.md) | Install the program and the external programs. |
| [Prepare your folders](docs/folders.md) | Set the folders for ES-DE or EmuDeck. |
| [Control Center](docs/control-center.md) | Know each area of the screen. |
| [Steps](docs/steps.md) | See all the steps, their order, and the three modes. |
| [Steps for ROMs](docs/steps-roms.md) | Sort, check, compare, and compress ROMs. |
| [Steps for pictures](docs/steps-images.md) | Organize, convert, enlarge, and repair pictures. |
| [Steps for videos, game list, and ports](docs/steps-media.md) | Make videos smaller, and make the list and the launchers. |
| [Recover files](docs/recover-files.md) | Put back a file that a step replaced, or free the disk space. |
| [Catalog and DATs](docs/catalog.md) | Compare the ROMs of many devices, and download DATs. |
| [Command line](docs/command-line.md) | See all the commands and options. |
| [Settings](docs/configuration.md) | See the settings and their defaults. |
| [Problems and logs](docs/troubleshooting.md) | Correct a problem, and find the logs and the reports. |
| [Words](docs/glossary.md) | See the meaning of a word. |
| [Developers](docs/developers.md) | Change the code or add a step. |

The design decisions are in [DECISIONS.md](docs/DECISIONS.md) (in Portuguese). The measurements for each step are in [EVIDENCE.md](docs/EVIDENCE.md).

## Related projects

- [box3d](https://github.com/RtaSistemas/box3d) makes the art for the games.
- [ESTh](https://github.com/RtaSistemas/ESTh) draws the theme of ES-DE.

---

[Issues](https://github.com/rtasistemas/evs/issues) · [Releases](https://github.com/rtasistemas/evs/releases) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)
