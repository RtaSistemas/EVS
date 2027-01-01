# Steps for ROMs

[← All guides](../README.md#guides) · [All steps](steps.md)

## Split DAT

This step cuts the large DAT file into small DAT files, one for each driver. Organize ROMs uses them.

**Reads** `paths.dat_file` · **Writes** `paths.output_dats`

- It removes the games that have a word of `roms.blacklist` in the title. The word counts at the start of a word: `hack` removes "(Hack)", but not "Shackled". The report `blacklisted_games.txt` lists them.
- It always keeps the BIOS files. Without them, the games do not start. `roms.generate_bios_file` puts them in a separate DAT.
- It keeps the clones, because Organize ROMs selects them.
- With `roms.split_by_driver: false`, it writes one DAT with all the games (`roms.combined_filename`).

The step stops with an error if the file is not an XML DAT, or if no game stays. The DAT files of the earlier run stay.

It moves its own old DAT files to the [kept files](recover-files.md). It does not change your other files in the folder.

## Organize ROMs

This step checks your ROMs against the DAT, gives them the correct names, and copies them. Your input files do not change. It uses the program `igir`.

**Reads** `paths.input_roms` · **Writes** `paths.output_roms`

**What it copies:**

- Each BIOS that you have. If a game needs a BIOS that you do not have, the log tells you.
- One version of each game (`roms.exclude_clones: true`, the default). It uses the parent. If you do not have the parent, it uses the best clone: an official version first, then the order in `roms.filter_regions`.
- All the clones, if you set `roms.exclude_clones: false`.

With `roms.organize_subfolders: true`, each driver has a subfolder. The default is `false`, because EmuDeck reads the ZIP files directly in the system folder.

**What it does not copy.** The log and the report tell you the reason for each file:

| Reason | What to do |
|---|---|
| Clone of a game that goes | To copy all the clones, set `roms.exclude_clones: false`. |
| Word of the blacklist | Change `roms.blacklist`. |
| Different content | The version is different, or a file is missing in the ZIP. Use a ROM set of the same version as the DAT. |
| Damaged | The ZIP does not open completely. Download it again. |
| Name that igir cannot open | The name has accents in an old format. Rename the file. |
| No disk (CHD) | The game also needs a CHD file. Put it in `<game>/<disk>.chd`. |
| Not in the DAT | It is homebrew, a hack, or another file. Copy it yourself if you want it. |
| Repeated | Another file has the same game. |

If a file in the output folder is damaged or has the wrong version, the step replaces it. The old file goes to the kept files.

**Time.** A full FBNeo collection (9,355 ZIP files) needs some minutes. Later runs read a good file again only if its size or date changes.

**How to keep the clones** (`roms.merge_mode`, with `exclude_clones: false`):

| Value | Meaning |
|---|---|
| `nonmerged` | Each ZIP has all that the game needs. It uses more space. Recommended for EmuDeck. |
| `split` | The ZIP of a clone has only the files that are different from the parent. |
| `merged` | The parent and its clones are in one ZIP. |

To skip this step, set `roms.enable_igir: false`.

## Validate ROMs

This step tells you which ROMs are good and which games are missing. It only reads your files.

It compares the **content** of each ZIP with the DAT, not only the name.

| Result | Meaning |
|---|---|
| Complete | All the ROMs of the game are there, also with other names or together with the ZIP of the parent. |
| Incomplete | ROMs are missing or are from another version. The report names them. |
| No disk (CHD) | The ZIP is good, but the CHD file is not in the folder. |
| Damaged | The ZIP does not open completely. |
| Repeated, part of a game, not in the DAT | The report tells you which game it is. |
| `.7z` | The step compares only the name. |

**Reports:** `validate_roms-<date>.csv` has one line for each file. `validation_report.txt` has the missing games. The log names the BIOS files that are missing.

## Compare folders

This step compares `compare.source_a` with `compare.source_b`, with their subfolders. It only reads your files.

| Result | Meaning |
|---|---|
| Common | Both folders have the same name and the same content. |
| Same name, different contents | The name is the same, but the content is not. |
| Same contents, different name | The content is the same, but the name is not. |
| Only in folder A / Only in folder B | The other folder does not have this content. |

The CSV report has all the files. To compare devices that are not connected at the same time, use the [catalog](catalog.md).

## Compress ROMs

This step makes disc images smaller, in the same formats as EmuDeck. It finds the system from the name of the subfolder in `paths.input_roms`.

| Format | Subfolders | Program |
|---|---|---|
| CHD | `psx`, `ps2`, `dreamcast`, `saturn`, `segacd`, `3do`, `neogeocd`, `pcenginecd`, `pcfx`, `amigacd32`, `cdtv`, `cdimono1` | `chdman` |
| RVZ | `gc`, `wii`, `primehacks` | `dolphin-tool` |
| CSO (or ZSO, CHD) | `psp` | `maxcso` (CHD: `chdman`) |

Other common names also work (for example `ps1`, `gamecube`, `megacd`). Add your own names in `catalog.system_aliases`.

```mermaid
flowchart TD
    A["Disc image"] --> B{"Is it a complete disc?"}
    B -- No --> S["Skip it and tell the reason"]
    B -- Yes --> C["Compress"]
    C --> D{"Does the check find<br/>the same content?"}
    D -- No --> E["Delete the new file.<br/>Show an error."]
    D -- Yes --> F{"delete_original?"}
    F -- "false (default)" --> G["Keep the two files"]
    F -- true --> H["Move the source disc<br/>to the kept files"]
```

**Good to know:**

- PS2 `.iso` files and CHD files for PSP use the fast zstd codec, as in EmuDeck. PCSX2 2.0 and PPSSPP 1.17 read them. For an older emulator, set `compress.dvd_codec: chdman`.
- The tracks that a `.cue` or `.gdi` file names go into one CHD. A `.cue` from Windows works also when the letter case is different. Your `.cue` does not change.
- A `.bin` file without a `.cue` also works, if it is the data track of a disc.
- An `.m3u` list changes to the compressed discs when the source discs are not there any more.
- If two discs would make the same file (`a.cue` and `a.iso`), the step compresses only one. The log names the other.
- The step cannot read `.img`, `.mdf`, `.pbp`, and `.cdi` files alone. Convert them to CUE/BIN or GDI first. Extract a `.zip` first.
- The step skips an empty or cut file, a BIOS, and a `.cue` whose track is missing. The report tells you the reason.

**Settings:** `compress.delete_original`, `compress.output_dir`, `compress.psp_format`, and `compress.verify_level`. See [Settings](configuration.md#compress-roms).

**To check the files that you have already,** use `emupipeline --step compress_roms --reverify`. It makes again each file that fails.
