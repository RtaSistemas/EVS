# Prepare your folders

[← All guides](../README.md#guides)

Set the folders in the Control Center: **Settings** → **Start here**. Set only the folders that you use. A step without its folder shows `missing: …` in the list, and you cannot select it by mistake with **Select the ready steps**.

A path that is not absolute starts from `global.base_dir`.

## Folders for ES-DE and EmuDeck

This example is for the system `arcade`. Use the name of the ROM folder of your system.

| Setting | ES-DE | EmuDeck |
|---|---|---|
| `paths.output_roms` | `~/ROMs/arcade` | `~/Emulation/roms/arcade` |
| `paths.images` | `~/ES-DE/downloaded_media` | `~/Emulation/tools/downloaded_media` |
| `images.media_folder` | `arcade/covers` | `arcade/covers` |
| `paths.output_xml` | `~/ES-DE/gamelists/arcade/gamelist.xml` | `~/ES-DE/gamelists/arcade/gamelist.xml` |

> **Close ES-DE before you make `gamelist.xml`.** ES-DE keeps the old list in memory while it is open.

## Example of a base folder

```text
~/Documents/emupipeline/          global.base_dir
├── dats/
│   ├── FinalBurn Neo (...).dat   paths.dat_file
│   └── catver.ini                paths.catver_ini (game categories)
├── source/
│   ├── roms/                     paths.input_roms
│   └── images/                   paths.images_inbox (loose pictures to organize)
└── output/
    ├── dats/                     paths.output_dats
    ├── reports/                  paths.output_reports
    └── logs/                     paths.output_logs
```

Put the DAT file in its folder before you start. [Five steps](steps.md) use it. To download a DAT, see [Catalog and DATs](catalog.md#download-dats).

## Pictures and videos change in place

There is one folder for pictures and one folder for videos. There is no output folder for them. When a step replaces a file, the previous file goes to `.emupipeline-original/` in the same folder. See [Recover files](recover-files.md).

## Subfolders

| Setting | Default | Meaning |
|---|---|---|
| `scan.recursive` | `true` | Read the subfolders also. |
| `scan.max_depth` | no limit | Number of levels to read. `0` reads only the folder. For ES-DE pictures, `2` is sufficient. |

A step never reads a hidden folder (a folder whose name starts with `.`).

## A step does not do the same work two times

EmuPipeline records the content of each file that it made, and the settings that it used. The next run skips these files. It processes a file again if you change the file or the settings.

There is one exception. The step [Enlarge pictures](steps-images.md#enlarge-pictures) never enlarges the same picture two times, because the sizes would multiply. To enlarge it with other settings, [put back the original](recover-files.md) first.
