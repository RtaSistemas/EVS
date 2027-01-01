# Changelog

This file records all the important changes of this project.

The format comes from [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
The versions follow [Semantic Versioning](https://semver.org/).

The entries before 5.2.0 were written in Portuguese and translated later. They use the step numbers
of their time (see the table at the top of `docs/EVIDENCE.md`) and the current names of the presets.

---

## [Unreleased]

---

## [5.2.0] — not released yet

Summary for users: `docs/releases/v5.2.0.md`.

### ⚠️ The full project is in English (D41)

- **Panel, terminal, log, and reports** are in English, in the style of ASD-STE100.
- **The presets have English names:** `old_scan`, `faded_cover`, `bad_jpeg`, `transparent_logo`, `sharpen_light`, `sharpen_strong`, `sharpen_upscaled`, `normalize_cover`, `normalize_logo`, `normalize_screen`. Your configuration is converted automatically (schema 10). Your own preset with an old name stays.
- **Nothing is processed again:** a picture that was done with the old name of a preset still counts as done.
- **The CSV reports have English columns.** The triage window still opens the reports of an older version. If you have a script that reads the reports, change the names of the columns.
- **The documents, the comments, and the tests** are in English. A test refuses new text in Portuguese.

### 🐛 Corrected

- The catalog showed the files at the top of the library with a Portuguese name for the folder. It is `(root)` now.
- The questions in the terminal accept `y` and `yes`.

---

## [5.1.1] — 2027-01-01

Summary for users: `docs/releases/v5.1.1.md`.

### 🎨 One identity with box3d and ESTh (EVS-WO-009, D40)

- **Icon** in the browser tab and at the top; the name in Barlow Condensed.
- **Inter** replaces Exo 2 in the interface. Share Tech Mono stays in paths, values, and the log.
- **Each color has a function:** magenta only in the brand (the progress bar is cyan now); titles in the color of the text. The values did not change.
- **README** with the new cover and the other two projects.

- **Drawn icons** replace the emoji, also in each status (Connected, Completed, missing…), in the color of the text.

### 🐛 Corrected

- **First start:** without a configuration, Catalog, DATs, Triage, and Kept files showed "Loading…" and did not stop. Now they tell that the configuration is missing, and the message at the top is yellow: it is not an error.
- **Release without a binary:** a test of the panel read the log before it was drawn. It failed on the tag `v5.1.0` and prevented the release of the files.

---

## [5.1.0] — 2027-01-01

Summary for users: `docs/releases/v5.1.0.md`.

### ⚠️ The steps have a name, not a number (2027-01-01)

- **Terminal:** `--step compress_roms` replaces `--step 12`; the same in `--skip` and in `favorites save --steps`. An old number is refused, the message tells the correct name, and nothing runs.
- **Panel:** the only number is the position in the sequence. The list follows the recommended sequence in each group.
- **Terminal menu:** lines 1 to 14, without gaps.
- **Saved favorites** stay valid (they keep the name).
- **Plugins:** `StepMeta` has no `menu_number` now.

### ★ New documentation (2027-01-01)

- **The README is now one page:** what it is, how to install it, and the first use. The rest is in 14 guides in `docs/`, in English in the style of ASD-STE100 (short sentences, one instruction in each sentence). The official dictionary was not checked for each word.
- **New pictures** of each area of the panel, and corrected diagrams.
- **A test checks the guides:** length of the sentences, links, pictures, names of settings, and the table of steps.
- **Corrected:** the first simulation of the pipeline ended with an error in step 9, because the folder of ROMs did not exist yet. Now it gives a warning and completes.
- **Corrected:** the panel counted an optional program (7-Zip) as a tool that a step needs.

### ★ New look of the panel (2027-01-01)

- **One area at a time:** Run, Pictures, Catalog and DATs, Results, Tools and folders. Before, 13 cards were on the same screen.
- **Text of 13 px or more** (before, 8 px in some places), no text in uppercase, and one primary button in each area.
- **Light theme**, which this browser remembers. The dark theme is still the default.
- **The progress shows in the menu** in each area.
- **Corrected:** after a conversion, the preview still showed the old pictures and answered "Picture not found".
- **Corrected:** an error message covered the buttons of the header.

### ★ Sequence of the steps and favorites (2027-01-01)

- **You select the sequence of the steps** in the panel: drag them, or use the buttons ↑ and ↓. A sequence that gives a worse result causes a warning and does not stop you.
- **Favorites with a name** keep the steps, the sequence, the mode, the files at the same time, and what to do if a step fails. In the terminal: `emupipeline --favorite "Pictures only"` and `emupipeline favorites list|save|delete`.
- **The recommended sequence includes the manual steps.** Before, "Enlarge" selected with the pipeline ran last, after the WebP and the `gamelist.xml`.

### 🔬 Review with real evidence: step 12, compress ROMs (2027-01-01)

- **A `.bin` without a `.cue` stopped the step for one hour** (`chdman` does not end with it). Now it is compressed with a temporary `.cue`. A BIOS and a loose track are skipped, with the reason.
- **Three bad files stopped the full batch.** Empty, cut, without a track, or not a GameCube/Wii disc: skipped before the program starts, and the simulation tells which ones.
- **A CUE made in Windows operates:** with a BOM, with different uppercase, or with an accent in a different encoding. Your `.cue` does not change.
- **From EmuDeck:** PS2 ISO with zstd (`compress.dvd_codec`), approximately 4 times faster to compress and to read, and approximately 2% larger. PSP also as CHD (`psp_format: chd`), the `.cue` of Dreamcast, and the folders `cdtv` and `cdimono1`.
- The CHD of a DVD is compared with the source ISO (SHA-1), and is not only checked internally.
- The summary tells that `delete_original`, set to on later, does not remove the originals that are already compressed.

### 🔬 Review with real evidence: step 11, launchers of Ports (2027-01-01)

- **The name of a folder could run a command.** ES-DE gives the `Exec=` line to the shell and does not remove the escape. A folder with `` `command` `` in its name ran the command, and with `$` or quotation marks the game did not open. These characters become `_` in the launcher file.
- **A program without the permission to run opens.** From a zip, it gave "Permission denied", or it was not found.
- **The correct program is selected:** by its contents (on an NTFS disk, `LICENSE` was selected), with the helper programs last (the crash reporter of Unity won over the game), and also in subfolders (`Game/Game-1.0/…`).
- After the first Windows game, ES-DE showed the programs of Wine as games (16 became 220).
- A folder name that is not UTF-8 stopped the step, and the next ports got no launcher.
- `output_dir` equal to `source_dir` is refused: the launcher went into the game and, in games that a script opens, it opened itself.
- New warnings: wine, gamemoderun, or mangohud is missing; loose files; launchers without their game; a variable with an incorrect name.
- GameMode and MangoHud are also valid for Windows games. The simulation does not show what is already done.
- The existing launchers are made again one time; the previous ones are in the kept files.

### 🔬 Review with real evidence: step 9, gamelist.xml (2027-01-01)

- **Year and manufacturer in ES-DE.** The DAT had the two, and the step discarded them; the game screen was empty. The company that published with a license goes in "publisher". What you or the scraper wrote still wins.
- Simulate and audit read the existing `gamelist.xml`: they tell how many games are new, tell if nothing would change, and give an error if it is not readable. Before, they told a result that the run refused.
- A BIOS (`neogeo.zip`) is not a game in the list now.
- A folder with a name that is not UTF-8 stopped the step, and no gamelist was made. Now only that game is left out, with the reason.
- A clone without a genre in `catver.ini` uses the genre of its parent. An empty genre is not written now.
- The cache of the DAT is made again one time, automatically.
- Panel: after each run, the folder indicators and the "missing: …" messages change without a reload of the page. "entries" is now "games in the list".

### 🔬 Review with real evidence: step 8, videos (2027-01-01)

- **Damaged videos do not stop the batch now.** Three empty or cut files stopped all the work, and a new run stopped at the same place: the good ones were never done. Now they are skipped with the reason, also in the simulation. A cut video is recorded.
- These operate now: a video with a cover in the file (the cover stays a cover), with an odd width or height, and with ADPCM or WMA audio (it becomes AAC; PCM also).
- With `smart_skip: false`, each run compressed its own result again and lost quality each time. Now it does not repeat.
- AV1 is not encoded again to H.265, which is less efficient.
- One read of `ffprobe` for each video before the decision; before, two.

### 🔬 Review with real evidence: step 16, normalize (2027-01-01)

- **A picture that is already correct is not written again.** A JPEG or WebP that had the correct size was compressed again, lost quality, and used space in the folder of kept files. Now it counts as "already at the size".
- A WebP logo stays WebP. Before, it became a PNG up to six times larger. JPEG, BMP, and GIF become PNG (GIF also in step 13: it does not keep a smooth edge).
- Hidden remains (`.emupipeline-partial-*`) of a program that was stopped by force are removed after 1 hour, also by the image steps (6, 7, 13, and 16). Before, they stayed.
- The message about pictures without a profile tells which folder names the step looks for.

### 🔬 Review with real evidence: step 13, image presets (2027-01-01)

- **A white logo does not go away now.** `transparent_logo` (and `normalize_logo`, of step 16) deleted all the white of the picture. Now only the background is removed, from the edge; a picture that is already transparent loses no color. A logo that the previous version damaged comes back with `emupipeline trash restore`. To remove the white inside also: `{transparent: {inside: true}}`.
- A picture of one color only became 1 empty pixel when the margin was cut. Now it stays as it was, with the reason.
- A logo as JPEG or BMP with a transparent background becomes PNG. Before, the background was white again, without a warning.
- Lossless WebP stays lossless, and pixel art as WebP is enlarged without new colors.
- `bad_jpeg` and `old_scan`: the median removed detail and made a usual JPEG worse; now it is `despeckle`. `faded_cover` and `old_scan` change the contrast less.
- New: `imaging.apply.folders`, to apply the preset only in some folders (example: `marquees`).
- A file that is empty, cut, or not a picture: skipped with the reason, also in step 16. The simulation counts the same as the run.

### 🔬 Review with real evidence: step 7, enlarge pictures (2027-01-01)

- Sharpening after the enlargement is not in the default now. Measured with real art, it made halos and moved the picture away from the real one. To use it, select `upscale.post_preset: sharpen_upscaled`; a configuration that has this value keeps it.
- Your own folder of models (`upscale.models_dir`) can have any name: without "models" in the path, all the pictures failed.
- A result that is too large for the format (WebP: 16383 pixels): the picture is skipped before the work, with the reason. Before, it failed after the enlargement.
- A file that is empty, cut, or not a picture: skipped with the reason, without an error in the step and without a stop of the batch.
- A picture with a side of 1 pixel does not go to the network (it gave an error without a defect).
- Faster: with one picture at a time, ImageMagick uses all the cores. For 7680x3840, the work outside the network went from 31 s to 11 s.
- Ctrl+C, in all the steps that work in a batch: what is in the queue does not start. In step 7, the interrupted picture does not count as an error.

### 🔬 Review with real evidence: step 15, image triage (2027-01-01)

- Blurred: the old measure did not find most of the blurred covers; the new one does not depend on the contrast.
- Pixel art: a gray photo and a PNG of 256 colors are not in this class now. In step 7 they would be enlarged with large pixels.
- Duplicates: the pixels are compared. Before, 64 different pictures were one group.
- Damaged: a file that is empty, cut, or not a picture is in the report, with the reason.
- Report and panel: folder and size of each picture; pixel art also in the HTML; a name that is not UTF-8 does not stop the report.
- Faster: 223 pictures in 37 s (before: 144 s); the second time, 1.5 s (before: 26 s).
- Configuration: `imaging.triage.blur_detail` replaces `blur_sharpness` and `pixel_art_min_sharpness` (the migration gives a warning if you changed them).

### 🔬 Review with real evidence: step 6, convert to WebP (2027-01-01)

- More accurate color (*sharp YUV*) with the same quality 85 and the same time; also for upscale, presets, and normalize.
- Art with flat colors stays lossless when this gives the smaller file. Before, some were larger and worse than the PNG.
- `sf2.jpg` and `sf2.png` together: in the second run, the skipped one replaced the WebP of the other. Now it stays skipped, with a warning.
- A WebP that is a different picture with the same name: the two stay. Before, the PNG went to the kept files as "already made from this picture".
- A file that is empty, cut, or a web page, and a picture larger than what WebP accepts: skipped with the reason. The simulation also tells which ones are damaged.
- Panel: a file name that is not UTF-8 gave "Internal error of the panel" in the preview.

### 🔬 Review with real evidence: step 5, organize pictures (2027-01-01)

- Pictures of LaunchBox (`Metal Slug 2-01.png`) and of Skraper (`sf2-image.png`) match now. Before, almost none matched.
- The libretro name, with the full version, finds the exact version. Before, the cover of a bootleg could be used as the main one.
- A game gets one picture only: `sf2.png` and `sf2.webp` do not stay together.
- `Darius_II.png` does not go to *Darius* now; *F-Zero* is not "Zero" now.
- Between two equal covers, the region that comes first in `roms.filter_regions` wins, not the alphabetical order.
- A file that is empty, cut, or a web page saved as `.png` does not become a cover. The log tells which ones, and names the broken links and the similar names that you must examine.
- If none of the selected steps ran (without the DAT), the run ends with an error. Before, the panel showed "Completed".

### 🔬 Review with real evidence: step 4, compare two folders (2027-01-01)

- The same file with a different name was shown as "only in folder A" and "only in folder B". Now it is "same contents, other name", with the name on the other side.
- The same folder on the two sides, one in the other, or a file in the place of the folder: the step stops and tells the problem (before, it ended with ✓ and a count without a meaning).
- It tells which hidden folders and broken links it did not read, when the two folders are empty, and when they are equal. "Different" always tells where the other file is.

### 🔬 Review with real evidence: step 3, validate ROMs (2027-01-01)

- The step now checks the **contents** of each zip. Before, it compared only the names: a zip that was damaged, incomplete, or of a different version counted as "Found", and a good ROM with a different name counted as missing.
- It tells what is missing in each incomplete zip, the missing CHD and BIOS, the repeated ones, and the parts.
- The list of missing games has the title and the parent game, and does not count what `roms.blacklist` removes.
- Step 2: a ROM with an accent in an old format (latin-1) was left out without a warning; now it is shown with the reason.

### 🔬 Review with real evidence: step 2, organize ROMs (2027-01-01)

- A damaged zip is not copied as a good one now. igir trusts the CRC that is written in the zip; now the contents are read, one time for each file.
- An incorrect ROM in the output (old version or partly copied) is replaced by the correct one, and the previous one goes to the kept files. Before, it stayed there and counted as good.
- The reason for each file that is left out is the real one: damaged, repeated, without its disc (CHD).
- Remains of an interrupted copy (`sf2.zip.1eu7o97`) are removed from the output.
- The log gives a warning about a loose arcade ROM without a zip, and tells how much is left to check in a large collection.

### 🔬 Review with real evidence: step 1, split the DAT (2026-12-31)

- A file that is not a DAT (web page, zip, old format) or has no games is an error now, and the previous DATs stay. Before, a page saved as `.dat` ended with ✓ and removed all the DATs of the folder.
- `roms.blacklist` is valid for the start of a word: `hack` removed *Shackled* and *Chack'n Pop*. The games that are left out are in the log and in `blacklisted_games.txt`.
- Simulate and audit show exactly the DATs that the run writes.
- Memory with a DAT of the size of MAME: from 2 GB to 55 MB.
- A run that is stopped by force does not leave hidden `.txn_…` folders now.
- `emupipeline config set` operates on a new computer.
- The command "To undo" at the end of the run really does the undo. Before, it refused each file that kept its name (for all the steps that write in place).

### 🎯 It does what it promises: ES-DE, the correct cover, the keyboard (2026-12-31)

**ES-DE and EmuDeck**
- The pictures go where ES-DE looks for them: `paths.images/<system>/<type>/<name of the ROM>` (`images.organization_mode: es-de`, the new default, with `images.media_folder`). An old configuration stays in `subfolders`.
- A clone that is in your folder of ROMs also gets a picture.
- A ROM in a subfolder that you made (`capcom/dino.zip`): the cover goes to the same subfolder, where ES-DE looks for it.
- `gamelist.xml` uses the path relative to the folder of ROMs. Before, it was relative to the folder of the file, and ES-DE did not find the games.
- The emulator that you selected in ES-DE (`<alternativeEmulator>`) does not prevent the read now, and stays in the file.
- An unreadable `gamelist.xml` is not changed: the step stops with an error. Before, it was replaced.
- Launchers of Ports: ES-DE shows only the `.desktop`, not the `autorun.sh` also.

**The cover on the correct game** (measured on the DAT of FBNeo, 9,355 games)
- A different number is a different game. The cover of KOF 98 went to KOF 97, and the one of Mortal Kombat 2 to 3.
- The title is valid without its subtitle and with its other name: Metal Slug, Street Fighter II, Samurai Shodown, and Darkstalkers match now.
- The original game wins over the hack, the bootleg, and the homebrew with the same title.

**Terminal**
- `--pipeline` leaves out, with a warning, a step with an input that was never configured. A user without videos got no `gamelist.xml`. A configured folder that is missing is still an error.
- `emupipeline --help` lists the other commands.

**Accessibility of the panel**
- All the functions operate with the keyboard only and with a 200% zoom: the focus is always visible and never behind the bar.
- A screen reader gets the progress and the errors; each button has a name; the page has headings.
- An error message stays until you close it.

**Removed**
- `ports.rename_plus_folders`: it did nothing (schema 8).

### 🚀 Performance and use of the panel (2026-12-31)

**Performance**
- **Large batches:** the control of the files at the same time became slower with each file of the list. The simulation of 5,000 pictures went from 13.4 s to 1.9 s.
- **Files at the same time:** the default is one for each CPU core, up to 8 (before: always 4).

**First configuration**
- The screen opens on **Start here**, with 5 fields. No path is mandatory: an empty field uses a folder in the base folder.
- Each field has a readable name; the key for the terminal is next to it.

**Steps**
- Only what can run is selected. The step tells what is missing (`missing: master DAT`), and the button **Ready** (before, "Pipeline") tells what was left out and why.
- The list of steps comes first, and Simulate/Audit/Run is always visible, next to the button.
- "deletes files" is now "changes files": the previous ones are kept. An output folder that the program will make is not red now.
- **Undo** in the result of the run, without the terminal.

### ✂️ Removed (2026-12-31)

- **`safety.delete_mode: permanent`:** nothing is deleted with no way back now. Disk space becomes free only with `emupipeline trash purge`.
- **Copy of step 4** (`compare.copy_common`, `compare.output_dir`): the step only compares. The folder that it made stays as it is.
- **Step 10 (KPI report).**
- **Size `deck` of step 16** (`imaging.normalize.device`): normalize always uses the 1920×1080 size. Pictures that are already normalized go through the step one more time.
- **Publication on PyPI.**

The old configuration is converted automatically (schema 7).

### 🛡️ Simulation of all the flows: losses and pictures (2026-12-31)

**Loss of files, corrected**
- **Split the DAT (step 1)** wrote over your own DAT with the same name. Now yours goes to the kept files.
- **Compare folders (step 4), with the copy:** your own file in the output folder was deleted in the next run. Now the step stops, tells which one it is, and deletes nothing.

**Accessibility of the panel (WCAG 2.2 AA)**
- Gray text with sufficient contrast, buttons and checkboxes with a free area of 24 px, and the status of the folders for a screen reader. The CI checks each screen and window with axe-core.
- `archive pack` gives a warning when a record of downloads is unreadable.

**GameCube and Wii (RVZ), found with the real program**
- The compression to RVZ had never operated: the block size, which `dolphin-tool` needs, was missing. The originals stayed in place.
- The fixed version of `dolphin-tool` (0.2606.2) stopped during the conversion. Now it is 0.2512.1, the last one that passed the stress test.
- The check accepted a damaged RVZ. Now the SHA-1 of the disc in the RVZ must be the one of the source.

**Pictures**
- An animation (GIF, animated WebP, APNG) became its first frame, without a warning. Now it stays as it is and is counted.
- A photo with a rotation mark was on its side after normalize and upscale.
- The color profile was deleted and the colors could change; CMYK is now written as sRGB.
- The presets and the upscale wrote WebP with the quality 75 of ImageMagick; now `webp.quality` is used. The upscale works without loss until the final file, and enlarged pixel art is written lossless.
- The upscale compares the output with the original: a black or damaged picture (defective GPU) does not replace it.
- A stop immediately after the write does not cause the preset to be applied two times now.

**Locks and messages**
- A `.cue`/`.gdi` with a track that is not in the folder made `chdman` run without an end. Now it is an error that names the track.
- A video that would not be smaller does not replace the original now.
- Panel, select a folder: a list that came slowly deleted the path that you were typing, and Enter went to a different folder.
- A full disk is told with these words. The reasons for a refusal are not shown as `Failed(reason=…)` now.

**Proof:** `tests/integration/test_no_file_loss.py` runs all the steps with the real programs and stops the process before each file operation. It checks with the SHA-256 that nothing was lost and that all of it comes back.

### 🔎 Steps and commands: no silent locks (2026-12-31)

- **gamelist.xml:** the name, description, genre, and picture that were in the file (yours or from the scraper) are not replaced by the ones of the DAT now. A `catver.ini` that does not exist, or without genres, causes a warning.
- **Ports:** a launcher that you edited goes to the kept files before it is made again, with a warning; what did not change is not written again.
- **Videos:** a warning tells which attachments (fonts) and data tracks of the original do not fit in the MP4.
- **Compress:** `a.cue` and `a.iso` gave the same CHD, and the second was shown as "already exists"; now it is named. Formats that are not compressed and loose discs at the root also.
- **Compare folders:** it reads the contents, not only the name; "same name, different contents" is a separate group. The CSV report lists each file.
- **`trash purge`** with the disk disconnected told "Deleted"; now it tells what it did not find and that it is still kept (also the panel).
- **A damaged record of DATs** was shown as "no DAT downloaded". A benchmark in which all the models fail ends with an error.
- **`tools.<id>.path`** with a name that does not exist used a different program, without a warning: now it stops. `tools.ffmpeg.path` is not used for `ffprobe` also now.
- **Time limits** are configurable (0 = no limit): `videos.timeout_min`, `compress.timeout_min`, `upscale.timeout_min`, `roms.igir_timeout_min`. `imaging.limits.time` above 300 s had no effect.
- **Disk report, folders without permission, and a log that cannot be written:** warnings in the place of no message.

### 🗂️ Catalog and panel: no silent locks (2026-12-31)

- **A scan of the `Emulation` folder of EmuDeck** put all the games in one system ("roms"). Now it finds `Emulation/roms`.
- **`catalog diff`:** the same large file was shown as "different version" if only one device was scanned with `--full`. A file that was not read also; now it is in "not possible to compare".
- **A file with an error** is tried again in each scan (before, the warning went away, and only `--rescan` read it again).
- **`catalog.full_hash_max_mb: 0`** was used as 1024. Now it does what the screen tells: only the quick fingerprint.
- **Links** to folders and files are followed (games on the SD card), with a protection against loops. With the SD card removed, nothing is removed from the catalog.
- **The scan tells what it skips:** extensions, folders, and links. PICO-8 cartridges and audio tracks named in a CUE/GDI are read now. `!name` in `catalog.ignore_dirs` and `ignore_extensions` reads a name of the default list.
- **Panel:** the triage gives a warning if the report is of a different folder of pictures. The preview tells the total and has a filter by name (it stopped at 500). The catalog shows "Quick only" and a scan that did not end. The log tells when older lines are not on the screen.

### 🕹️ ROMs: nothing is left out without a warning (2026-12-31)

- **BIOS:** steps 1 and 2 left it out, and Neo Geo games did not open. Now it always goes, and the log gives a warning if a game needs a BIOS that you do not have.
- **Clones:** a user who had only the clone got no game. Now the best clone stays (official before hack, then `roms.filter_regions`); with the parent in the folder, only the parent goes.
- **What is left out:** step 2 told only "completed". Now it lists each file that is not copied and the reason, in the log and in `rom_manager-<date>.csv`. Simulate and audit show the same numbers.
- **Complete zips refused:** igir refused the game if the DAT named a ROM that nobody has (`nodump`), if the zip had one more file, or, in DATs such as the one of MAME, if it did not contain the BIOS again.
- **Kept files** in `.emupipeline-original` in the folder of ROMs came back into the library. They are not read now.
- **`roms.organize_subfolders`** did nothing. Now it makes one folder for each driver; it is off by default.
- **`igir.cache`** was in the folder where the program was started. Now it is in `<base_dir>/.cache`.
- **Validate and gamelist (steps 3 and 9):** they tell how many files are not `.zip`; step 9 names the zips that are not in the DAT.
- **Ports (step 11):** with more than one program, the selection is always the same, and the log tells which one it is and which ones are the others.

### 🔎 Nothing is skipped without a message (2026-12-30)

- **Upscale, size:** a picture with a long side of 640 px or more was skipped (almost all the covers). Now only above 4K: `upscale.max_long_side`, default 3840, 0 = no limit. A picture with almost one color is not skipped now; the triage still shows it in the report.
- **Upscale, simulate and audit:** they told that all the pictures would be enlarged. Now they count what the real run does: skipped, pixel art, and neural network.
- **Each step tells what it skipped:** how many files, why, and which option changes this. If nothing was done because all the files were skipped, it is a warning. Formats and folders that were not read (hidden, links, below `scan.max_depth`) are also shown.
- **Compress:** a system folder without a format, with disc images in it, causes a warning and is not ignored.
- **The measure of pictures is much faster** (triage and upscale): to count the colors of a picture of 12 MP took 32 s. `imaging.triage.pixel_art_max_colors` now accepts up to 4096.

### 🎮 Use with EmuDeck (2026-12-29)

- **Compare two devices:** `emupipeline catalog diff pc deck` shows what is missing on each one (with the necessary space), the same games with a different name or folder, and the ones with the same name in a different format or version (ISO on one side, CHD on the other). It compares the contents. `--system` limits it to one system, and `--csv` writes the full list.
- **Compress, folders of EmuDeck:** `gc`, `megacd`, `tg-cd`, `primehacks`, `pcfx`, `amigacd32`, and the Japanese variants were skipped without a warning (only `gamecube` and `segacd` were accepted). The step now uses the table of names of the catalog and the aliases of `catalog.system_aliases`.
- **Compress, games with more than one disc:** with `delete_original`, the `.m3u` still named the removed `.cue`. Now it names the compressed disc, and lists that were already broken are repaired. The previous list goes to the folder of kept files.
- **Organize ROMs (step 2) never operated with igir 5:** the command used `--prefer-regions` and `--threads`, which do not exist. igir refused it, and the pipeline stopped at step 2. Now it uses `--single --prefer-region` (only with `exclude_clones`), `--reader-threads`, and `--writer-threads`, and a test runs the real igir in the CI.
- **Organize ROMs, `enable_igir: false`:** the step failed because igir was missing, although it was off. Now it is skipped.
- **Error message of an external program:** if the program writes its error to the standard output (igir), the reason is in the log.
- **Settings, folder selector:** "New folder" or "Select" immediately after you typed a path used the previous folder. The buttons now wait until the list is complete.
- **README:** current screens of the panel, with the primary one at the start.

### 🛡️ Corrections of lot N (2026-12-18)

- **Organize pictures, an exact match wins over a close one:** a close name of the game itself won over the exact picture of a clone. With `fuzzy_action: report_only`, the close match was only reported and nothing was placed, and in a later run a close match replaced an exact one. Now the exact match always wins. Between exact matches (or between close ones), the picture of the game itself wins over the one of a clone. In `report_only`, each close match is reported and does not block the others.
- **Restore after two changes of name:** `a.png` → `a.webp` (convert) and `a.webp` → `a.png` (upscale with PNG output) in the same run. A restore moved the `a.webp` of a later run (or a new file of the user) to `restore-…` without `--replace-existing`. Now this name does not count as an output of the run, and the file stays.
- **Picture with `%` from a symbolic link:** the hard link in the temporary folder was a link to the relative symbolic link (step 5 makes them like this). There it was broken, or it pointed to a different file. Now it is a link to the real file.
- **Panel, two at the same time:** two `emupipeline --web` on the same port, started together, were both accepted. Now the second one stops with "port … in use".
- **KPI report in audit/simulate:** the count of the kept files set the WAL on and migrated an old `state.db`. Now it only reads, in each mode.

### 🛡️ Corrections of lot K (2026-12-18)

- **Organize pictures:** the ROM name of a clone (`sf2ce.png`) won over the cover of the game itself found by title, and it also replaced the correct cover. Now the picture of the game itself always wins; the one of a clone is used only when there is no other. Old record (without the clone mark): the DAT tells, from the recorded source, if it was a clone.
- **Restore a write with the same name:** `mslug.mp4` encoded in place (and pictures of normalize/presets) gave "Already exists, not replaced", although it was the unchanged output of the run. The manifest now keeps the size and the date of the new output. A restore keeps it in a run `restore-…` and gives the original back. An output that changed later is still a conflict.
- **Restore a chain in the same run:** `a.png` → `a.webp`, and then the `a.webp` enlarged in place. Without `--replace-existing`, nothing came back; with it, `a.png` and the intermediate `a.webp` came back. Now only `a.png` comes back (the current `a.webp` goes to the kept files `restore-…`).
- **Optimize videos without ffmpeg:** each video gave an error until the breaker stopped the batch. Now the step stops at the start, in each mode, with the installation instruction.
- **Optimize videos, Ctrl+C:** it was shown as `ERROR … ffmpeg failed (255): … received signal 2`. Now it is "interrupted (Ctrl+C); the original stays". The reason for a real failure has the last full lines of ffmpeg (before, 300 characters that were cut in the middle of a word).
- **Optimize videos, performance:** the source is not read fully only to look for records of other steps while the database has none.
- **Command line:** `--skip 3,` (one more comma) is accepted. `--dry-run` with `--audit`, and `--threads 0`, stop with code 2 and do not run without a message. "chdman (chdman) not found" is now "chdman not found".

### 🛡️ Corrections found in runs of the program (lot L, 2026-12-18)

- **Picture with `%` in its name:** ImageMagick replaces `%d`/`%o`/`%x` with the number of the scene. `50%d off.png` made it read `500 off.png` (an incorrect picture replaced the one of the user) and write to a lost name. Now no path with `%` gets to `magick`. The input goes through a hard link (or a copy) with a safe name in a temporary folder. The output is written there and moved to its destination. The temporary file next to the file has `_` in the place of `%`.
- **Audit with a latin-1 name:** `--audit` with a file name that is not UTF-8 ended the run with `UnicodeEncodeError` when it wrote `audit_report.json`/`.html`. Now the name is shown as `\xe9` in the reports, and a failure to write a report is a warning in the log.
- **Validate ROMs with a latin-1 name:** a zip with a name that is not UTF-8 stopped the step when it wrote `validation_report.txt`. Now the name has the bytes of the disk.
- **Log with a latin-1 name:** the terminal and `pipeline.log` showed `--- Logging error ---` with a traceback and lost the line. Now the name is shown as `\xe9` in the terminal, the text log, and the JSON log.
- **`roms.filter_regions`:** the text was divided at the commas directly into arguments of igir (`USA,--output,/` became an option). Now it accepts only region codes with 2 to 5 letters, with commas between them. Spaces, more commas, and lowercase letters are corrected (`WORLD, usa,` → `WORLD,USA`).
- **Catalog with a bind mount or a btrfs subvolume:** the key of the volume was the UUID + the path relative to the mount point. `/mnt/sd` and a bind of `/mnt/sd/roms`, or `/home/x` and `/x` on a btrfs of Fedora, had the same key, and the scan of one deleted the rows of the other. Now the key includes the mounted folder of the file system (FSROOT of `findmnt`). Volumes in the catalog get the new key in the next scan without a loss of rows (mount at the root of the file system, or the same folder as the last scan).
- **KPI report (step 10):** the kept files in `.emupipeline-original/` were not in the disk count, and a file deleted during the count stopped the step. Now there is a line for the kept files (the same count as `emupipeline trash list`), and a file that goes away or does not open is left out.
- **`dats status` with a damaged record:** a line of `dats.lock.json` without `path` (or that is not a record) made the command print only `✗ path` and stop with 2. Now the line is shown as `invalid`, with the reason and the solution (`emupipeline dats fetch` replaces it), and the others are still checked.
- **`dats fetch` without space:** the space was checked only after the download and the extraction (up to 2 GB for MAME) in the folder of the DATs. Now it is checked before the download (size announced by the release; file of the repository: the reserve of 1 GB) and before the extraction (size declared in the zip).
- **`upscale-bench`:** it ignored `upscale.gpu_id` and `upscale.threads` (it measured a different GPU and different threads from step 7). When upscayl-bin failed, it showed the stdout (progress only) and not the error, which goes to stderr. Now it makes the command with the same options as the step and shows the stderr.

### 🛡️ Corrections found in runs of the program (lot M, 2026-12-18)

- **Breaker for each step:** `safety.breaker.steps` accepted any JSON, and the step stopped when it ran (`int("x")`). Now it accepts only the ids of known steps and the keys of the breaker (`enabled`, `max_consecutive_errors`, `max_error_ratio`, `min_errors`), with the same limits. All other values are refused field by field (422 in the panel).
- **Panel on a port in use:** `--web` showed the address with the token and opened the browser before it opened the port, and then stopped with `[Errno 98] address already in use` (code 3). The page opened the OTHER panel. Now the port is opened first (the same socket goes to uvicorn). If it is in use, the program stops with 2 and `port N in use; use --port N+1`, without an address and without a browser.
- **Catalog, system from a latin-1 folder:** a folder name that is not UTF-8 became a system with the escape code in `scan`, `status`, and the panel. Now the name is read as cp1252 (or latin-1, if a byte does not exist in cp1252) before it becomes a system. UTF-8 names do not change; an alias of the config with `é` matches the folder. Systems that were recorded with `\xe9` change in the next scan.
- **Savings of WebP with links of step 5:** with `images.mode: symlink`, the "before" of step 6 followed the link to the PNG of the inbox, and the summary showed `−62%` when almost nothing was removed from the disk. Now a link that is replaced by a file counts as 0 bytes before (the PNG of the inbox is still there), and the report tells that it was a link and that no space became free. Also for upscale, presets, and normalize.
- **Panel after Cancel:** a file that ended after the Cancel was not in the progress (`/api/status` told 1, the timeline and the log told 2). Now the end of the batch always publishes the final counts.
- **`--check-env` and the panel agree:** upscayl was shown as ⚠️ (optional) while the card of step 7 told that it was necessary. Now the two read `ToolSpec.needed_by`: the line tells which steps do not run without the tool, and "optional" is only for what no step needs. The exit code is still for the automatic pipeline.

### 🛡️ Corrections found in runs of the program (lot J, 2026-12-17)

- **Organize pictures:** with `sf2.png` and the cover of the clone `Street Fighter II' - Champion Edition.png` in the inbox, `sf2.png` in the library had the cover of the clone (all exact matches were equal, and the alphabetical order of the path decided). Now the ROM name wins over the title, the title wins over a close match, and the picture of the game itself wins over the one of a clone. A clone cover that was already placed is replaced by the one of the game in the next run.
- **Restore a run of videos/pictures:** `kof97.avi` came back, and the `kof97.mp4` that the run wrote stayed next to it (the next optimize skipped the two). The manifest now keeps the output with a different name (`replaced_by`: path, size, and date). A restore keeps it in a run `restore-…` before it gives the original back, if it is still the written file. An output that changed later is a conflict (nothing is deleted; `--replace-existing` keeps it). The terminal and the panel tell which outputs were removed. Old manifests restore as before.
- **Catalog with latin-1 names:** `catalog scan` of a folder with a name that is not UTF-8 stopped (SQLite refuses surrogates), and such files were skipped. Now the name has its original bytes (a BLOB in the same column, without a change of the schema), and the next scan finds the same row. Latin-1 tracks named in the `.cue` are connected, and `devices`/`status` show `\xe9`.

### 🛡️ Panel on the network and installation of tools (2026-12-17)

- **Install as administrator from the panel:** the check looked only at the interpreter and the package. A venv of root in the home folder of the user passed, and after a new name for it, `pkexec` ran a different Python as root. Now each folder up to `/` (of the interpreter, the package, and each entry of `sys.path` before it) must belong to root and not be writable by the user, and the command runs with `python -I`.
- **Panel on the network by its name:** `http://Gaming-PC:8765` gave 400 (the browser sends the name in lowercase, and the list had `Gaming-PC`); `<name>.local` was not accepted; only the IP of the default route was accepted (not the VPN, the second cable, or the IPv6 addresses). Now the names are in lowercase, with `<name>.local`, and the addresses of all the interfaces are accepted.
- **Two panels on the network on the same computer:** the cookie of the token had the same name on all the ports, and only the first copy was read. To open the second panel disconnected the first with 401. Now the cookie is `emupipeline_token_<port>`, and each correct copy is valid. If you had the panel open, open the address with the token again.
- **Redirection of the token:** `//other.site/x?token=…` sent the browser to a different site after the token became a cookie. Now the destination is always a path of the panel.
- **Panel on the network started again:** the open page stayed in "SERVER OFFLINE" (the old token gives 401, and the browser stops the connection). Now a permanent message tells to open the new address from the terminal, and the page tries again automatically (with a longer wait each time); also after an error response of the server.
- **Installation of a tool that fails at the end:** the message told "the previous version is still in use", but a new installation of the same version had already deleted the previous folder. A return to a kept version that failed deleted that folder, and `tools.lock.json` kept the version that was undone. Now the previous folder is deleted only after the new one is active (and it comes back after a failure), and the lock goes back to its old contents.

### 🛡️ Regressions of the previous cycle (2026-12-17)

- **Split of the DAT:** step 1 moved each `*.dat` of `paths.output_dats` that it had not made to the folder of kept files, including the master DAT and your own DATs. Now it removes only what it made before (list in `.emupipeline-dat-split.json`); without the list, nothing is removed. The config refuses `paths.dat_file` in `paths.output_dats`.
- **Library of a previous version:** a picture that was already converted to WebP (and enlarged, with a preset) came back as PNG in step 5, and step 6 replaced the finished WebP by a conversion of the original. Now the old record counts as not changed when the file exists in a different format. A WebP that decodes and has no record stays (the PNG goes to the kept files).
- **Config that did not load:** `compare.output_dir` was checked against the folders of the library also with `compare.copy_common` off. A `paths.output_roms` equal to `<base>/output` made each command stop with 2 (also `trash restore`). Now this check is only for `copy_common` on.
- **Old folder of the comparison:** the output folder made by the previous version (without the mark) was always refused. Now it is accepted if it has only files with the names that will be copied again. Simulate and audit give a warning when it would be refused.
- **Folder of kept files:** the line of the manifest now comes before the move of the file (a kill in the middle left an original without a record). A move that fails cancels the line.
- **Videos:** a write in place does not read the full new video to calculate its hash when there is no record to inherit.
- **Temporary files of the previous version:** `game.partial.chd` and `.tmp_<name>_xxxxxxxx` from an interrupted run are now removed (older than 1 h, only with the exact name of a file that the step writes, only in its folder).
- **Names that are not UTF-8 (latin-1):** they do not stop the record of placed pictures of step 5, the CSV for each file, `unmatched_images.txt`, or the terminal now (`trash restore` moved the files and stopped when it printed). In the terminal the bytes are shown as `\xe9`.

### 🧪 Flows with the real program (2026-12-17)

- **Normalize with linked pictures:** with `images.mode: symlink` (step 5), step 16 stopped with `ValueError` in all the modes. Now the media folder is the one of the link (its target is not followed or changed).
- **ImageMagick and upscayl are mandatory (D13):** without `magick`, the image steps (6, 7, 13, 15, 16) stop at the start, in each mode, with one error line and the installation instruction. Before, the simulation told success, and the real run tried each file until the breaker stopped it. `--check-env`, the panel (missing tools), and `/api/steps` now count the two as mandatory.
- **Compress without the tool:** without `chdman` (or `dolphin-tool`, `maxcso`), step 12 told that it skipped the system and that there was no ROM to compress, and ended with success. Now, if there are ROMs that need the missing tool, the step stops before the first file with an error and the installation instruction.
- **Cancel in the panel stops the current step:** before, it was valid only between two steps (an upscale of hours continued to its end). Now the step gets the request: it starts no new files, the current ones end and stay as they are, and the step ends as canceled with the counts of what ended.
- **gamelist.xml without a change:** step 9 wrote the file again and kept a copy in the folder of kept files in each run, also with nothing new. Now, if the result is equal to the current file, nothing is written or kept.
- **`<path>` of gamelist.xml:** it was relative to the folder above the ROMs (`./roms/sf2.zip`), while `<image>` was relative to the folder of the gamelist. With the gamelist in the folder of ROMs, ES-DE did not find the games. Now the two are relative to the folder of the gamelist (`./sf2.zip`); outside it, the full path. A game with the old path is recognized and keeps its favorites and its play count.
- **Videos: simulate and audit count the same as the real run:** step 8 read the current codec (ffprobe) only in the normal mode. Simulate and audit counted videos that already had the target codec. The codec is now read (read only) in each mode.
- **Ctrl+C in the terminal:** `emupipeline` (menu, `--pipeline`, `--step`) ended with code 0, as a success. Now it ends with 130, the same as `catalog` and `tools`.
- **Options of the terminal are checked:** `--skip abc` gave a traceback, `--skip 99` was ignored, `--skip` without `--pipeline` opened the menu, and `--step 1 --pipeline` ran the full pipeline. Now each case stops with a clear message and code 2.
- **Settings with the correct number of each step:** the screen told "Compare (step 9)" (it is 4) and "Ports (step 10)" (it is 11). A test checks each "step N" of the descriptions against the menu.
- **Message of the breaker:** it counted at the moment of the stop ("3 errors in 3 files … 0 not processed"), while the summary showed 4 errors. Now it tells when it stopped and the counts at the end.
- **Open a folder without xdg-open:** the panel showed `[Errno 2] No such file or directory: 'xdg-open'`. Now it tells that `xdg-open` is missing (package `xdg-utils`), the command to install it, and the path of the folder.
- **Compare without folders:** the message told to "give dir_a/dir_b as parameters", which no interface does. Now it tells to set `compare.source_a` and `compare.source_b` (Settings or `emupipeline config set`).
- **`catalog` without a configuration:** `catalog status` (and init, devices…) without `--db` and without a configuration ended with code 1. Now it ends with 2, the same as the other cases of "not configured".

### 🔁 Really not processed two times (2026-12-16)

- **Upscale after a different step:** the record of what was done used the contents. A preset, normalize, or convert changed the enlarged picture, and the next upscale enlarged it again. Now the new contents inherit the records of the previous ones. The upscale also does not enlarge again what it enlarged with a different scale or model: to do this, restore the original.
- **Normalize ↔ convert:** a PNG logo (transparency) became WebP, and the next normalize did it again (a loss in each run). The WebP now counts as normalized.
- **Kill in the middle:** the record is written before the output replaces the previous file. An error or a kill between the two does not enlarge 2× → 4×.
- **metrics.json:** the processed files do not include the classes of the triage (small, blurry…) or the files that were already done (`already_done`, `up_to_date`, `no_profile`, `already_converted`, which are skipped now).
- **Steps in processes:** each file went to a folder of kept files with a different `run_id`. Now all of them are in the same run, and `trash restore <run_id>` finds all.

### 🛡️ Audit: catalog, configuration, and terminal (2026-12-16)

- **Catalog, one scan at a time:** two scans of the same `catalog.db` at the same time (terminal and panel) deleted the rows of each other. Now the second one is refused with a clear message (code 2). The lock is in `<catalog.db>.lock`.
- **Catalog, a FIFO in the folder:** a FIFO, a socket, or a device between the ROMs stopped `catalog scan` without an end. Only regular files are read; all others count as ignored.
- **Catalog, empty folder:** the scan of a network folder that was not mounted (empty root) deleted the full volume from the catalog. With zero files in a volume that had files, nothing is removed, and there is a warning.
- **DAT with a repeated title:** with the cache of the DAT, a clean title (example: `Tetris (USA)` and `Tetris (Japan)`) could point to a different game from the first read of the XML. Now the cache gives the games in the sequence of the DAT. Between two parents with the same title, the first of the DAT wins (a parent still wins over a clone).
- **Damaged settings database:** if `settings.db` is not a SQLite database (or is locked), `emupipeline config` showed `cannot rollback - no transaction is active` and a traceback. Now it shows the real error and the path of the database, with code 2.
- **`trash` and `--check-env` without a configuration:** they showed a traceback. Now they tell where to configure (or which fields are incorrect) and end with code 2.
- **Catalog with an incorrect configuration:** `emupipeline catalog` ignored it without a message (also an `EMUPIPELINE_CONFIG` with a file that does not exist) and used the defaults. Now it shows the refused fields and ends with code 2. Without any configuration it is the same as before (`--db` is mandatory). The cache of the DAT, with an incorrect configuration, tells that it will read the DAT without the cache.
- **External programs without stdin:** `catalog scan` could stop without an end on a `.7z` with an encrypted header, because `7z` asked for the password in the terminal. No external program gets the stdin now (it gets `/dev/null`).

### 🛡️ Safety of the files of the user: audit of the core (2026-12-16)

- **Folder of kept files:** the original moves only after its record in the index. If the line of the manifest cannot be written, the file goes back. A file name that is not UTF-8 (example: `Pokémon.png` in latin-1) is now recorded and restored (before, the file was not in the list and, in a write in place, the new version was also lost).
- **Damaged manifest:** a cut or damaged line is skipped and counted (`trash list`, `trash restore`, and the panel show how many), and does not stop list/restore/purge of all the runs. A line that a power failure cut does not join the next one.
- **Compare folders:** `compare.output_dir` (deleted and made again) cannot be, contain, or be in a folder with files of the user (`paths.images`, ROMs, videos, inbox, `compare.source_a/b`, `compress.output_dir`, ports): the config refuses it. Before, if it was set to the library, all of it was deleted and did not go to the folder of kept files. The step replaces only a folder that it made (hidden file `.emupipeline-folder`) or an empty one. An old folder with files stops the step with an error, and nothing is deleted (empty it one time).
- **Permissions:** a write in place (WebP, upscale, preset, video…) gave each file the mode 0600 (only the owner can read it; a different user, Samba, or ES-DE of a different account could not open it). Now the replaced file keeps its mode, and a new file follows the umask.
- **Old temporary files:** the removal of partial files permanently deleted, in the full tree of videos and ROMs, each `*.partial.*` or `.tmp_*` older than 1 h (example: your own `Game (Disc 1).partial.iso`). Now the temporary files of the program have a name of their own (`.emupipeline-partial-…`, hidden). Only these are removed, and only in the folders where the step writes.
- **Long names:** a file with a correct name near the limit of 255 bytes could not be written in place (`File name too long`). Now the temporary name is made shorter in bytes, without a cut in a character, and keeps the extension.
- **State database between processes:** two processes that opened a new `state.db` at the same time (example: panel and terminal) could fail with `table ... already exists` or `database is locked`. The migration now runs in a write transaction and reads the version again in it. The change to WAL tries again while the database is busy.
- **Restore:** a file with an error goes to `failed` with the reason, and the others still come back. The terminal shows each failure and ends with code 1. The panel gives the list, and a disk error is a clear message (500).

### 🛡️ Web panel: audit of security and concurrency (2026-12-17)

- **Panel on the network (`--host`):** the printed address has a new token in each run (`?token=…`), which becomes a cookie HttpOnly/SameSite=Strict. Without it, the API answers 401. The `Host` accepts only the names and the addresses of this computer (prevents DNS rebinding). On `127.0.0.1` nothing changes.
- **Install for the system from the panel:** refused when the user can change Python, the package, or the binary (they would run as root). Use "This user" or `sudo emupipeline tools install … --prefix system` in the terminal.
- **PyInstaller binary:** benchmark, catalog, DATs, pack, and installation of tools operate again from the panel (without `-m emupipeline`).
- **A save of the Settings during a run** does not change the presets or the limits of ImageMagick of that run.
- **Restore/delete kept files** keeps the panel busy (nothing starts in the middle); a new config is applied with the same lock.
- **Cancel immediately after the start** of a command or an installation stops the process when it starts; the "running" event comes before the end.
- **Preview:** the cache serves only a complete before/after pair and removes files by pairs.
- **Folder selector:** a path that is too long or a `~user` that does not exist gives 400, not 500.

### 🧰 Review of the steps (2026-12-17)

- **Organize + convert:** the same picture is not placed or converted again in each run. A picture that was replaced in the inbox gets to the library (before, it went to the trash).
- **gamelist.xml:** favorites, play count, and scraper fields of ES-DE are kept; the previous file goes to `.emupipeline-original/`. The picture is also found with `organization_mode: flat`, for clones, and as `.jpeg`/`.gif`.
- **DAT split:** DATs of previous runs (driver without games, BIOS off, split off) go out of the folder and do not get to igir.
- **Compress:** `.img`, `.mdf`, `.pbp`, and `.cdi` (which chdman does not read) are skipped without an error and do not trigger the breaker. A PS2 ISO becomes a CHD with `createdvd`. CUE/GDI tracks with spaces (with or without quotation marks) are recognized.
- **Optimize:** all the video, audio, and subtitle tracks go to the MP4 (before, one of each; the 2nd audio track was lost). The check compares the number of streams of each type with the source.
- **Ports:** `.AppImage` is found now. The `Exec=` of the `.desktop` follows the specification (`100%_Orange_Juice`, `$`, quotation marks, and a backquote in the name do not break the launcher).

### 🧰 Tools, DATs, and packs: audit (2026-12-17)

- **Downloads:** only HTTPS, also in the redirections; the token of GitHub does not go to a different address. A download that is smaller than announced, a cut connection, or Ctrl-C leaves no `.part` and no incomplete file.
- **Installation:** the new program runs before it becomes the `current` one. If it does not operate, nothing changes and the previous version stays. If the record fails, `current` goes back to the previous one.
- **`tools update`:** the same version with a different file (example: ffmpeg master-latest) is installed again. A version newer than the tested one (installed with `--latest`) is kept; `--force` goes back to the tested one.
- **`archive verify`:** it reports more files with a hidden name, a symbolic link in the place of a file (or in a folder), and a `SHA256SUMS` that is different from the manifest.
- **`archive pack`:** a symbolic link in the folders of downloads or DATs does not go into the pack (it would take a file from outside). It is skipped and is in the summary.
- **Shown version:** after an update, the new version is shown (the cache does not mix files with the same date).

### 🖥️ Corrections of the interface, round 3 (2026-12-17)

- **Isolated reports:** `/api/reports/<name>` serves only `.csv`, `.json`, `.html`, `.txt`, and `.log` (the others are not in the list and give 404), with its own CSP (`sandbox`, without scripts and without access to the panel). The `<style>` of the reports is valid again.
- **Triage:** the HTML has small thumbnails in it (long side 160 px, up to 300). It opens the same from the panel and from the disk (before, it used `file://`, which the panel refuses).
- **Settings:** an error without a field (`(config)`, unknown name) is shown in a message at the top and does not break the screen. Errors of a group (`imaging`) and in a field (`tools.<id>.path`, `imaging.presets.<name>`) are shown next to it. A 409 (a different tab saved) reads the new version and keeps your changes on it; examine them and save again. Incomplete JSON stays in the box (and counts as a change). A double click on "restore" saves one version only.
- **Panel:** a double click on "Install" sends one request only. The general failure of a run (example: library in use) is in the Progress. A refusal of Run does not delete the previous log, and Run is off during an installation or a command. To open the window of a running command again does not delete its output.
- **Windows:** the folder selector gets the focus and gives it back; Tab does not go out of the open window; "missing tools" gives the focus back to Run.

### 🗂️ Catalog: names of Batocera/RetroBat and wildcards (2026-12-13)

- **Folders of Batocera and RetroBat:** `wswan`, `wswanc`, `amiga500`, `amiga1200`, and `amiga4000` are recognized (checked in the `es_systems` of the two projects). Their other names were already the same as in ES-DE.
- **Wildcards in the ignore lists:** `catalog.ignore_dirs` accepts `*` and `?` (example: `Hacks*`). The new field `catalog.ignore_files` has patterns of file names (example: `*(Beta)*`, `*[BIOS]*`). Square brackets are text, not a wildcard; uppercase has no effect. Names without a wildcard operate as before.

---

## [5.0.0] — 2026-12-12

### 🔍 Quality round 2 (2026-12-10)

Three independent reviews (the pull request, modules without an audit, and the interface) and a check in the browser.

**Files of the user and security**
- **Organize:** a DAT with `../../outside` wrote the picture outside the library; a name with `/`, `\`, or `..` is skipped now.
- **Ports:** `autorun.sh` is made with `shlex`. A folder with the name `Game $(command)` ran the command when the game opened. Gamemode and MangoHud became one name only, and the program was looked for in the PATH.
- **Archive verify:** paths of the manifest that go out of the pack are reported; more files also.
- **`trash purge`:** refuses a negative age or `nan` (which deleted all).
- **`dats fetch`:** a new download repairs a damaged DAT; the file in place always goes to `versions/`; an unreadable lock is not written again.
- **optimize/normalize:** `intro.avi`/`intro.mp4` and `mario.jpg`/`mario.png` (logo) do not replace each other.
- **Configuration:** `$VAR` in the paths is expanded before the `base_dir` is added.
- **gamelist.xml:** `<name>` (before, `<n>`: no name in ES-DE); pictures outside the folder of the gamelist do not cause a stop now.

**Catalog**
- A file name that is not UTF-8, a zip with an incorrect name, or an unreadable folder does not stop the scan now; an unreadable folder does not delete its games from the catalog.
- New index (schema 2, automatic migration): the 2nd scan of 10 thousand files went from 9.6 s to 0.23 s.

**Panel**
- The confirmation of a real run uses the current config (after `delete_original` was set to on, it told that nothing would be deleted).
- The installation plan that you examined is the one that is installed (destination and version).
- Windows with the keyboard: the focus goes in, Esc closes, the focus comes back; Tab in the Settings goes to the next field.
- Double clicks, old answers of the preview, and the status of the commands after a reload of the page.
- Cancel stops with SIGINT first (the cleanup runs); a process of root is not shown as "canceled"; the benchmark writes without a buffer.
- Triage: 100 groups of duplicates at a time at most.
- Disk space: what the temporary file already wrote does not count two times.

### 🔍 Audit: failures, security, and performance (2026-12-10)

**Files of the user**
- **Restore brought the incorrect version.** A file that was kept two times in the same run (preset and then upscale) came back as the intermediate version. Now the first one comes back; the intermediate ones stay and are shown as "intermediate versions".
- **Games with more than one track** (`Game (Track 2).bin` named by a CUE/GDI) are not compressed track by track now.
- **CSO/ZSO with `delete_original`** is decompressed and compared with the ISO before the ISO is removed (the header was not sufficient).
- **Disk space with writes at the same time**: each write reserves what it will write; the others subtract it.
- **Power failure**: the new file goes to the disk (`fsync`) before it replaces the old one.
- The removal of old partial files does not go into the folder of kept files now.
- Two files with the same destination (`sf2.png` and `sf2.jpg` → `sf2.webp`): one is skipped with a warning, and does not replace the other.
- **DAT**: the exact name of the ROM ("Tetris (Tengen)", "mahjong_game") is looked for as it is; before, it could match a different game.
- Simulate does not migrate `state.db`; the DAT and `metrics.json` come from the config of the run.

**Panel**
- Really one task at a time (steps, tools, commands): an installation of tools during a command is refused now.
- **Cancel** is also for commands and the installation of tools (forgotten password, stopped download).
- The preview of a preset changes when the preset changes; a preview or thumbnail is never incomplete in the cache.
- A different page cannot read the API of the panel (`Sec-Fetch-Site`): a picture on a different site ran ImageMagick without a limit.
- A path with a NUL byte: error 400, not 500.
- The Settings fit a narrow screen (the menu becomes a band at the top).
- **A command or an installation without output for too long is stopped** (60 min for commands, 20 min for an installation: forgotten password window, stopped download). The limit is for the time without output, not for the total time. The scan of the catalog writes its progress each minute or more frequently.

**Downloads**
- A download that is larger than announced (+10%) is stopped.
- A `.tar` with chained links is refused in each version of Python.

**Performance**
- **Each picture is read one time for the hash**, not 2–3: during the work on a file, the SHA-256 of the same contents is kept (`hashing.remember`, key volume+inode+size+mtime: any change reads again).
- The close search in the DAT is approximately 6 times faster (300 searches in 20 thousand titles: 8.0 s → 1.25 s; identical results).
- The hash of `is_done`/`mark_done` is calculated outside the lock of the database (the threads do not wait for each other).
- Live events (SSE): the cost depends on what is new, not on the full buffer.
- The log of the panel and the output of commands are added in a batch, one time for each frame; the output of commands has a size limit.

### 🧱 Technical debts (2026-12-10)

- **`main` and pull requests (D26).** The branch `main` becomes the stable point; each delivery comes with a pull request, and only the owner merges.
- **Browser tests in the CI.** The CI did not install Playwright, and the tests of the panel in a real browser were skipped in each run. Now the integration job installs Playwright (fixed version) with Chromium and fails if it is missing. Each browser script needs a test that runs it.

### 📦 DATs from the internet and backup pack — work order EVS-WO-008

Record in [`docs/DECISIONS.md`](docs/DECISIONS.md) (D25).

- **`emupipeline dats`** (`list`, `fetch`, `status`, `check`): downloads DATs of FBNeo, libretro, and MAME; checks that each one is a DAT; keeps the old versions in `versions/`; records them in `dats.lock.json`. `paths.dats_dir` selects the folder (default `<base>/dats`).
- **`emupipeline archive pack|verify`**: puts the downloaded tools and DATs in a folder with `MANIFEST.json`, `SHA256SUMS`, and a README; checks before and after. Nothing is sent to any other place.
- **Panel.** Card "DATs from the internet": download (source, names, or part of a name), see the status of each DAT (ok, changed, missing), and pack (with "only show what goes in" on by default). It runs the same commands as the terminal.
- **Mutation.** `dats/store.py` and `archive/pack.py` are in the mutation test.

### 🛡️ Corrections of the failure report (group 1)

- **Unknown key.** Each section of the configuration refuses a key with a typing error, with "did you mean …?" (before, only `scan`, `normalize`, and `tools`).
- **`--reverify`.** The text tells only what the code does: step 12 (CHD/RVZ/CSO).
- **One run at a time, between processes.** A real run, a restore, and a deletion of kept files hold a `flock` on `<base>/.emupipeline/run.lock`. The second process stops and tells who holds it (PID, what, since when). Simulate and audit do not need it.
- **Without space, no write.** The steps that write in place check the space before each file, and stop if less than 1 GB would stay free (`core/space.py`). Simulate and audit show the estimate.
- **Select folders and files on the screen.** The selector of the Settings now also selects files (DAT, catver.ini, gamelist.xml, and catalog.db have `kind: file` in the schema). It makes a new folder, shows shortcuts to the home folder and to SD cards and mounted disks, accepts a typed path, and shows hidden names on request. The text fields with a folder (`compare.source_a/b`, `compare.output_dir`, `compress.output_dir`) have the selector, and the import of a DAT in the catalog selects the file. Before, the file fields got a folder.
- **Mutation.** `core/space`, `core/runlock`, and the modules of the panel that change or show files (`originals_api`, `command_jobs`, `triage_view`, `settings_api`) are in the mutation test. It found an error of grammar and some responses without a test of the exact contents.
- **Work orders.** Each work order gets a summary in Portuguese at the top (a test checks it). Removed in 5.2.0 (D41).

### 🖥️ All from the panel — work order EVS-WO-007

Decision of the owner; record in [`docs/DECISIONS.md`](docs/DECISIONS.md) (D24). One line for each task:

- **T0 — Kept files.** A card that lists the runs with kept files, restores them (simulates and confirms; does not replace an existing file without your agreement), and permanently deletes them by age (shows the space; zero days needs its own confirmation).
- **T1 — Verify again.** Option "Verify again the CHD/RVZ/CSO (step 12)" (`--reverify`), off each time the panel opens.
- **T2 — Benchmark of the upscale.** `emupipeline upscale-bench` with a form and live output.
- **T3 — Triage with thumbnails.** Duplicates, blank, blurred, and small, with thumbnails from the panel (the CSP refused the `file://` of the HTML report).
- **T4 — Catalog.** Summary (volumes, DATs, % identified for each system), scan with a folder selector, and import of a DAT.
- **T5 — Documentation.** D24, README (table of the screen), CLAUDE.md.

### ⚙️ Configuration in the database, edited in the panel — work order EVS-WO-006

Decision of the owner; record in [`docs/DECISIONS.md`](docs/DECISIONS.md) (D23, replaces D5). One line for each task:

- **T0 — Settings database.** `~/.config/emupipeline/settings.db`; each save is a version (when, and who: panel, terminal, import).
- **T1 — Load from the database.** One validation, refusal field by field; the old `config.yaml` is imported one time and then ignored with a warning.
- **T2 — Terminal.** `emupipeline config show|get|set|unset|history|restore|import|export`.
- **T3 — API of the panel.** Read, save (422 field by field, 409 for a conflict), history, restore, folder selector.
- **T4 — Settings screen.** Made from the schema: range, choices, default, and explanation of each field; folder selector; history with "what changes"; opens automatically when nothing is configured.
- **T5 — Tests.** Each test has its own database; the isolation guard also checks a "real" database; `core/settings.py` is in the mutation test.
- **T6 — Documentation.** D23, README, CLAUDE.md.

### ⚠️ Incompatible changes (WO-006)

- `config.yaml` is not read in each run now: it is imported one time (the file does not change). After that, make changes in the panel or with `emupipeline config set`.
- `--config` was removed from `emupipeline` and from `emupipeline trash`. Different database: `EMUPIPELINE_SETTINGS=<file>`.
- `config.yaml.example` was removed: the explanation of each field is on the screen (and in `emupipeline config show`).
- The refusal messages of the configuration name the field with periods (`videos.crf`).

### 🗂️ One folder for each type of media — work order EVS-WO-005

Decisions of the owner; record in [`docs/DECISIONS.md`](docs/DECISIONS.md) (D22). One line for each task:

- **T0 — Configurable reading.** `scan.recursive` (default `true`) and `scan.max_depth` (default: no limit; `0` = only the folder) are for each step.
- **T1 — Schema 5.** `paths.images`, `paths.images_inbox`, and `paths.videos`; the old config is migrated automatically, with a note for each key.
- **T2 — Not processed two times.** `state.db` records what each step made (contents + settings); the next run skips it. If the file or the configuration changed, it runs again.
- **T3 — In place.** Convert, enlarge, presets, normalize, and optimize videos write in the same folder; the previous file goes to `.emupipeline-original/`. Organize reads the inbox.
- **T4 — Step 14 removed**, with the typed confirmation of the panel: the conversion keeps the PNG.
- **T5 — Documentation.** README (folders, steps, configuration), D22, CLAUDE.md, example of the config.

### ⚠️ Incompatible changes (WO-005)

- `paths.input_imgs`, `output_imgs`, `videos_dir`, `upscale_input`, and `upscale_output` become `paths.images`, `images_inbox`, and `videos` (automatic migration).
- Removed: `imaging.apply.{folder, output_dir, replace_source}`, `imaging.normalize.{folder, output_dir}`, `imaging.triage.folder`, `webp.delete_original`, `videos.delete_original`.
- Pictures and videos are changed in place (you can restore the previous ones).
- Step 14 (clean the originals) does not exist now; `emupipeline trash purge` makes the space free.

### 📁 Originals next to the file — work order EVS-WO-004

Decisions of the owner; record in [`docs/DECISIONS.md`](docs/DECISIONS.md) (D21). One line for each task:

- **T0 — One folder scanner.** `core.paths.walk_files` replaces 11 loose scans; it skips each hidden folder below the root. Corrected: a folder in a hidden one (`~/.var/app/…`, Flatpak) was scanned as empty; Compress, gamelist, Validate, Compare, KPI, and Clean went into hidden folders.
- **T1 — Folder of originals.** A discarded or replaced file goes to `.emupipeline-original/<run>/` **in the folder of the file** (same disk, only a rename), with `noload.txt` so that ES-DE does not show the folder. `emupipeline trash list|restore|purge` is the same and still finds the old runs; `purge` removes the folder when it is empty.
- **T2 — Texts.** The summary, the panel, and the CLI tell "folder of originals".
- **T3 — Route of the upscale on by default** (`upscale.route: true`): skips blank and large pictures, enlarges pixel art with the nearest neighbor.
- **T4 — Documentation.** README 8.1, D21, CLAUDE.md, example of the config.

### ⚠️ Incompatible changes (WO-004)

- Discarded files do not go to `base_dir/.emupipeline-trash` or `~/.local/share/emupipeline/trash` now; they go to `.emupipeline-original/` next to each file. You can still restore the old runs.
- `upscale.route` is `true` when the config does not tell a value.
- No step reads a hidden folder (name that starts with `.`) in the configured folders.

### 🧰 One specialist for each function — work order EVS-WO-003

Principles D13 (one tool for each function, no fallback), D14 (one implementation for each function), and D15 (each test starts red), in [`docs/DECISIONS.md`](docs/DECISIONS.md). One line for each task:

- **T0 — Written rules with tests.** `tests/conventions/test_single_source.py`: hash, external program, `which`, readable size, and `magick` in one place only; no optional `import` with a fallback; only `xdg-open`.
- **T1 — Single modules.** `core/hashing.py` and `core/exec.py` replace 5 copies of the hash and 7 loose calls of `subprocess`.
- **T2 — pydantic is mandatory.** The fallback validation was removed.
- **T3 — Path of a program only in `tools.<id>.path`** (schema 2, automatic migration; the old key is refused with the name of the new one).
- **T4 — ImageMagick, the only image engine.** AppImage 7.1.2-35 fixed with its SHA-256; its own policy (only the used formats, no URL/script) and limits (`imaging.limits`). `decode_check` also refuses a warning: a cut JPEG gives only a warning and code 0.
- **T5 — Pillow removed** from the product, the tests, and the lock.
- **T6 — One upscaler: `upscayl-bin`** with the fixed Real-ESRGAN models; `upscale.model` and `upscale.models_dir` (your own NCNN models). waifu2x and the original Real-ESRGAN binary were removed. The binary gives 0 also with an incorrect model: the step checks the model before and decodes the output after.
- **T7 — `emupipeline upscale-bench`:** time and error (RMSE) of each model and tile on your GPU.
- **T8 — Image triage (step 15, report only):** small, blank, blurred, pixel art, and duplicates; CSV and HTML; measures in a cache in `state.db`.
- **T9 — Image presets (step 13):** closed and validated operations, presets of the program and your own (`imaging.presets`); output in a different folder by default.
- **T10 — Route of the upscale from the triage** (`upscale.route`): skips blank and large pictures, enlarges pixel art with the nearest neighbor; the sharpening after the upscale becomes a preset (`upscale.post_preset`, schema 4).
- **T11 — Before/after preview** of a preset in the panel.
- **T12 — Normalize for ES-DE (step 16)** to the size of a Deck or a TV; restoration presets **made again from measurements**: the old ones made all the test pictures worse (D20).
- **T13 — Study of ES-DE (D16):** no AVIF (ES-DE does not read it), no miximage step (ES-DE makes them), a hidden folder is not hidden in a default ES-DE.
- **T14 — Close title measured (D17):** `difflib` stays; `rapidfuzz` was 11 times faster, but had errors in 9 cases that `difflib` had correct.
- **T15 — Mutation test** (`mutmut`) on eight safety modules, with a target of zero survivors (weekly job). In the first round, 370 of 1,231 mutants survived, in modules with 100% coverage.
- **T16 — Documentation:** `CLAUDE.md`, `docs/DECISIONS.md` (D7–D20), README (sections 7.14–7.16, NCNN models), `config.yaml.example` with the section `imaging`.

### 🐞 Defects that the tests of this order found

- `verify`: the stderr and the stdout of chdman/dolphin-tool were joined without a separator in the message; an unknown level of verification became `basic` without a message.
- Config: an empty path (`""`) became the current folder (or the `base_dir`, in `paths`); now it is refused at the load.
- dHash: an error without stderr told only `dHash: `.
- The conversion to WebP painted the transparent background white (logos got a white rectangle); now the transparency is kept.

### ⚠️ Incompatible changes (WO-003)

- In `upscale`, these were removed: `engine`, `workers`, `noise`, `recursive`, `post_process`, and `unsharp`. The migration (schemas 3 and 4) converts them: `engine` → `model`, `workers` → `threads`, `unsharp` → a preset in `imaging.presets` used by `post_preset`. An old key in a migrated config is refused with the name of the new one.
- The migration removes `tools.waifu2x` and `tools.realesrgan`.
- `paths.bin_*` and `compress.*_bin` moved to `tools.<id>.path`.
- Pillow and waifu2x are not used or installed now.
- An empty path in the config is an error (before, it became the current folder).

### 🛡️ Safety of the files of the user — work order EVS-WO-001

Decisions in [`docs/DECISIONS.md`](docs/DECISIONS.md). One line for each task:

- **T0 — CI on each push.** The CI runs on each branch and pull request, installs only from `uv.lock`, and tests Python 3.11–3.14.
- **T1 — Path guard.** The config refuses `/` and the full home folder; a folder that a step deletes or makes again (example: `compare.output_dir`) must be in the `base_dir`. Compare replaces its full output folder atomically.
- **T2 — Trash on each volume.** A file that a step deletes or replaces goes to a trash **on the same disk** (`safety.delete_mode: trash`, default). New commands `emupipeline trash list | restore | purge`. Each summary of a run tells how much went to the trash, and that the space becomes free only when it is emptied.
- **T3a — Check before the discard.** Clean decodes the WebP before it deletes the PNG (before, it looked only at the size).
- **T3b/T3c — Write in two phases.** Compress and Optimize write to `.partial` and check the output (`chdman verify`, `dolphin-tool verify`, CSO/ZSO header, `ffprobe` with the duration). Only then they rename it and discard the original. New `compress.verify_level` (`basic`/`full`) and option `--reverify`.
- **T4 — Organize in three phases.** It plans, decides (exact wins over close; the highest score wins), and places. Record `.emupipeline-placements.json`; new option `images.fuzzy_action` (`place`/`report_only`). The audit report shows the type of match and the score, with escaped HTML.
- **T5 — Clean without a confirmation does not delete.** `process_file` called directly (without `confirmed`) deletes nothing.
- **T6 — Tests isolated from the computer.** The suite uses a false HOME, XDG, and config, blocks the network, and proves it in a test of its own. The program does not look for `config.yaml` at the root of the repository now.
- **T7 — Rules become tests.** `tests/conventions/test_rules.py` checks the rules of `CLAUDE.md` with the AST (no `print`, discard only with the trash, programs only with `locate`, mode guard before the I/O, 3 tested modes, no `pickle`, suppressions with a reason…).
- **T8 — Breaker.** A batch in which all the files fail stops automatically (`safety.breaker`: 10 errors in sequence, or 20% of the attempts with 3 errors or more; adjustable for each step).
- **T9 — Tools with a fixed version.** `tools install` installs the tested version and checks the SHA-256 in the manifest. `--latest` for the newest; without a checksum, only with `--allow-unverified` (terminal). Lock in `tools.lock.json`.
- **T10 — DAT cache in SQLite.** `.cache/dat-cache.db` replaces the pickle next to the DAT; the key is the SHA-256 of the contents. The identity of the DAT is in `metrics.json` and in the audit report.
- **T11 — Reproducible CI and tested binary.** Fixed versions of uv, Node, igir, twine, and PyInstaller; the binary goes through a smoke test with all the steps; weekly `pip-audit`. Ruff gets the rules for security (S), generic exceptions (BLE), and complexity.
- **T12 — The version is in one place.** `__version__` comes from the metadata of the package (`pyproject.toml`).
- **T13a — Context of the run.** Each run has a `run_id` and keeps the config of its start.
- **T13b — End of the config singleton.** `load_config()` gives an immutable `AppConfig`; `get_config()` loads only when it is called. Steps read the config of the run, also if the panel loads a new one in the middle. `config.yaml` has a `schema_version`. `emupipeline.core.config.cfg` stays for one version, with a warning.
- **T14 — Coverage.** `cli.py` is measured; trash, verification, paths, and context need 100% of the lines and branches.
- **T15 — Safer panel.** Requests that change something and come from a different origin get 403; strict CSP, without inline styles or scripts; local fonts; Swagger documentation off.
- **T16 — Documentation.** `CLAUDE.md` with each rule and its test; `docs/DECISIONS.md`; README with the trash, the restore, and the new options.

### ⚠️ Incompatible changes

- The minimum Python is **3.11** (3.10 is at its end of life).
- `ConfigLoader` was removed. Use `get_config()` / `load_config()`.
- The DAT cache in pickle is not read now (it is made again one time, in SQLite).
- `tools install` without a fixed version (ffmpeg, ImageMagick, igir) needs `--latest` and, without a checksum, `--allow-unverified`.

### 🐛 Corrected in this work order

- The release binary had no steps (`--collect-submodules` was missing).
- WebPConverter stopped in `ProcessPoolExecutor` (`cannot pickle '_thread.lock'`).
- `maxcso --zst` does not exist: ZSO uses `--format=zso` and the extension `.zso`.
- Organize: with more than one thread, a close match could replace an exact one.
- The file log still pointed to the old folder after a new load of the config.

### ✨ Added

- **Installer of tools** (`emupipeline tools check | install | update | remove | doctor`): downloads the newest version of ffmpeg/ffprobe, igir, chdman, dolphin-tool, maxcso, 7-Zip, ImageMagick 7 (extracted AppImage, without FUSE), waifu2x, and Real-ESRGAN. It checks the checksum (SHA-256/SHA-512) when the source publishes one. It installs in `/opt/emupipeline/tools/<tool>/<version>` with a link `current` and links in `/usr/local/bin` (or `~/.local` on SteamOS). It never replaces a file that it did not make, keeps the previous version, and recognizes manual installations in `/opt/<tool>`.
- **Tools screen in the panel**: status of each tool, selection of the destination, installation plan to examine, live progress, removal; administrator password with `pkexec`. Steps with a missing tool get the tag "missing X", and the panel gives "Install now" before the run.
- `python -m emupipeline` operates as the command `emupipeline`.

- **One executor** (`core/pipeline.py`): terminal, menu, and web panel run the steps with the same code. `--pipeline` and `--step` now end with code 1 when a step fails.
- **Register of tools** (`tools/manifest.py`, `tools/locate.py`): one place tells where each external program is (config → managed installation → `/opt/<tool>` → PATH). The environment check knows 11 tools (before, 3) and recognizes installations that scripts made in `/opt`.
- **Context of the run** (`core/context.py`): `--threads` is only for the run and does not change the global config.

- **Control Center (web panel)** — `emupipeline --web` opens an interface in the browser, in the style of box3d: selection of steps, mode (simulate, audit, run), live progress with Server-Sent Events, log with a filter, check of the tools, and list of reports. Options `--host`, `--port`, and `--no-browser`. New extra: `pip install "emupipeline[web]"` (FastAPI + uvicorn).
- A real run asks for a confirmation; the step "Clean the originals" runs only after a typed word in the panel.
- A step that writes `ERROR` to the log is shown as an error in the panel (before, only exceptions and the `error` counter).
- `OriginalCleaner(confirmed=True)` — the confirmation comes from the caller, without a terminal.
- `ConfigLoader.path` — path of the loaded config.yaml.
- `add_global_handler()` / `remove_global_handler()` in `core/logger.py` — connects a handler to all the loggers of the pipeline.

- **Catalog of ROMs between devices** (`emupipeline catalog`) — phases 1 and 2:
  - `import-dat`: imports Logiqx DATs (No-Intro, Redump, FBNeo) and MAME `-listxml` into a SQLite database; more than one DAT at the same time; a new version of a DAT replaces the previous one.
  - `scan`: scans the folder of ROMs of a device and identifies each file by its contents: zip and 7z by the index (without extraction), CHD by the SHA1 of the header, raw ROM by CRC32+SHA1, RVZ/CSO and others by a quick fingerprint. Incremental scan (a file without a change is not read again). It recognizes the disk by its UUID, finds `Emulation/roms`, connects tracks to the `.cue`/`.gdi`/`.m3u`, and normalizes the names of system folders (PS1 → psx).
  - `devices` and `status`: what each device has and how much the DATs identify.
  - Config: `paths.catalog_db` and section `catalog` (`full_hash_max_mb`, `system_aliases`, `ignore_dirs`, `ignore_extensions`).
- **`core/dat_parser.py`** — streaming reader of DATs, with the size, CRC32, SHA1, and MD5 of each `<rom>` and `<disk>`.
- **`DatMaster`** uses the new reader (less memory for large DATs), keeps the files of each game in `GameInfo.roms`, and has `find_by_hash()`. `CACHE_VERSION` is now 5.1 (the cache is made again one time).

### 🐛 Corrected

- Register of steps: a direct import of one step (example: in tests) prevented the discovery of the others; the pipeline could be incomplete.
- The menu (option 99) and `--pipeline` now count as an error a step that writes ERROR to the log (example: igir missing), as the panel did.
- CI: lint (ruff), format, and types (strict mypy) pass; before, they failed.

### 🗑️ Removed

- **Textual TUI** (`emupipeline --tui`, `emupipeline-tui`, extra `[tui]`). The option `--tui` now only tells you to use `--web`.

---

## [5.0.0 in development] — 2026-02

### ✨ Added

- **Package** (`pyproject.toml`) with the entry point `emupipeline`, which pip can install
- **Validation of the config with Pydantic v2** — errors of type/range at the start with readable messages; fallback to a manual validation when Pydantic is not installed
- **EnvironmentChecker** — check of the external dependencies before the pipeline starts (ffmpeg, ffprobe, igir, magick, waifu2x, realesrgan)
- **ExecutionMode enum** — three modes: `NORMAL`, `DRY_RUN`, `AUDIT`
- **AuditReport** — thread-safe record of all the planned operations in the AUDIT mode; exports JSON and HTML
- **StagingTransaction and `atomic_write`** — each write goes to a staging folder; atomic commit with `rename()` on the same file system; automatic rollback after an exception
- **StepRegistry with autodiscover** — steps registered with the decorator `@register`; external plugins with `entry_points`
- **StepMeta / StepProtocol** — formal interface with `id`, `menu_number`, `group`, `pipeline_order`
- **MetricsCollector** — metrics for each step: duration, throughput (files/s), compression ratio (bytes_in/bytes_out)
- **JsonFormatter** — optional structured JSON log (`global.structured_logging: true`)
- **ProcessPoolExecutor for WebPConverter** — real use of more than one CPU core
- **step_clean.py** — `OriginalCleaner` separated from `WebPConverter` (one responsibility; always asks for a confirmation)
- **Dry-run mode by injection** of `ExecutionMode` in the constructor (replaces the monkey-patch of a class variable)
- **Control of oversubscription** — `VideoOptimizer` uses `threads // 2` and does not compete with the ffmpeg processes
- **Cache with a hybrid SHA-256** — first 512KB + last 64KB + mtime + size; includes `CACHE_VERSION` for a change of schema
- **Test suite** — more than 300 assertions in unit and integration tests; minimum coverage of 75%
- **CI/CD GitHub Actions** — lint (ruff), type check (mypy), tests on Python 3.10/3.11/3.12, build, and automatic publication on PyPI
- **pre-commit hooks** — ruff, mypy, bandit, security checks
- **Dynamic menu** made from the register of steps
- `src-layout` — the distributed code is separate from the development code

### 🔧 Changed

- `cli.py` with a formal entry point replaces `main.py`
- `BaseProcessor.dry_run` removed as a class variable; `mode: ExecutionMode` in the constructor replaces it
- `ConfigLoader` uses `ConfigSchema` (Pydantic) internally; the public interface `.get()` stays compatible
- `DatMaster._dat_hash()` → `_dat_fingerprint()` with a hybrid SHA-256 (before, MD5 of 64KB)
- `step_convert.py` — `delete_original` removed; the deletion moved to `step_clean.py`
- `VideoOptimizer` uses `atomic_write`, not a direct rename
- Folder structure moved to `src/emupipeline/` (src-layout)
- Symlinks made by `ImageOrganizer` are always relative

### 🐛 Corrected

- **Race condition** in the dry-run: the monkey-patch of a class variable changed all the instances with more than one thread
- **ffmpeg zombies**: orphan processes after a time limit now get SIGKILL with `os.killpg`
- **Partial damage**: a failure in the middle of `step_optimize` never leaves a damaged file at the destination
- **Old cache**: the MD5 of 64KB did not find changes in the middle or at the end of the DAT; the hybrid SHA-256 does
- **Pickle with an old schema**: `CACHE_VERSION` makes the cache not valid when `GameInfo` changes
- **CPU oversubscription**: VideoOptimizer limited the Python workers and did not count the ffmpeg child processes

### ❌ Removed

- `main.py` (replaced by `cli.py`)
- `lib_emudeck/` and `lib_core/` (removed in v4; not in v5)
- `delete_original` of `WebPConverter` (moved to `OriginalCleaner`)

---

## [4.0.0] — 2026-01

### ✨ Added

- The two parallel projects (`lib_emudeck/` + `EmuPipeline/`) in one structure
- `BaseProcessor` with a lock for the stats (`threading.Lock`) — no race conditions
- Bigram index in `DatMaster` for an O(k) fuzzy search (before, O(n·m))
- `GameInfo` with `__slots__` — less memory for 50k+ objects
- Lazy loading of steps in `main.py` — a missing dependency has an effect on one step only
- Relative symlinks in `step_organize` — they stay valid when the folders move
- Pickle cache with a check by MD5 of 64KB
- Global dry-run with the flag `--dry-run`
- `step_ports.py` — `.desktop` launchers for Linux and Windows (Wine)
- `step_clean.py` — separate deletion of the originals

### 🔧 Changed

- `normalize_string()` in `dat_manager.py` only (before, in 3 places)
- One `ConfigLoader` (before, two with incompatible logic)
- `resolve_driver()` and `sanitize_driver_name()` joined

### 🐛 Corrected

- Zombie processes of ffmpeg after a time limit
- File handle leak in `Image.open()` without a context manager
- Temporary `.mp4` files after a failure (atomic rename)
- A WebP with an unusual size did not delete the original
- Absolute symlinks broke when the project moved

---

## [3.x] — Previous history

Versions 3.x and older have no formal documentation.
The commit history of the git repository is the primary reference.
