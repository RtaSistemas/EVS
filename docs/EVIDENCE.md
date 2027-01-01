# Evidence for each step

Each step is proved with the real program, one at a time. A separate checker, which uses no code of
the project, examines the result. This file records what was measured and what was not.

> The step numbers in this record are the ones before 5.1 (D39): 1 `dat_split`, 2 `rom_manager`, 3 `validate_roms`, 4 `compare_folders`, 5 `organize_images`, 6 `convert_webp`, 7 `upscale_images`, 8 `optimize_videos`, 9 `generate_metadata`, 11 `ports_launchers`, 12 `compress_roms`, 13 `image_presets`, 15 `image_triage`, 16 `image_normalize`.

> The preset names are the ones since 5.2 (D41). Before, they were `scan_antigo` (`old_scan`), `capa_desbotada` (`faded_cover`), `jpeg_ruim` (`bad_jpeg`), and `logo_transparente` (`transparent_logo`).

## Step 1: split the DAT (2026-12-31)

A real DAT of FBNeo (9,355 games, 15.5 MB) and one of the size of MAME (46,775 machines, 193 MB).
The second one was made from the first, because the test network did not permit the download from MAME.

| What was proved | Result |
|---|---|
| No game lost, repeated, or changed; same header | 9,355 of 9,355, in 22 DATs |
| igir 5.8.1 reads the 22 DATs and the master DAT | the same 9,355 games |
| List `hack, mahjong, quiz` | 790 left out, all listed; *Shackled* stays |
| Simulate × run (split or one DAT, with or without BIOS) | the same number of DATs |
| HTML page, zip, old text format, empty, cut, folder, no games | an error that tells what to do; the previous DATs stay |
| 24 stops (`kill -9`) in the middle, 3 of them during the replacement | no cut DAT; a new run recovers; nothing left over |
| Undo, with the command that the end of the run shows | the DATs come back byte by byte (before, 0 restored) |
| Time and memory, FBNeo | 1.4 s, 50 MB |
| Time and memory, size of MAME | 13.8 s, 55 MB (before: 15.1 s, 2,045 MB) |
| Panel: simulate, confirm, run | completed; the confirmation tells what this step does |

Not proved: the original DAT of MAME.

## Step 2: organize ROMs (2027-01-01)

Three collections with ROMs made for the test, and the real igir 5.8.1 and chdman: one with 27
difficult cases, one with 2,500 games (962 MB), and one with the full structure of FBNeo (9,355
games, 33 BIOS; names, clones, and BIOS of the real DAT, with small invented contents). The checker
opens each zip of the output, calculates the CRC of the contents, and compares it with the DAT.

| What was proved | Result |
|---|---|
| Full FBNeo, one for each family | 2,958 zips, 0 problems |
| Full FBNeo, all the clones | 9,320 zips, 0 problems; the other 35 are in the log, with the reason |
| Damaged, cut, or empty zip in the input | it does not go; if there is a different good clone, that one goes |
| Old ROM, other data, or damaged zip already in the output | replaced by the correct one; the previous one is in the kept files |
| Other name, in a subfolder, repeated, in parts, no BIOS, no CHD, `nodump` | copied correctly, or left out with the correct reason |
| Game with a CHD (chdman) | zip and CHD copied |
| 12 stops (`kill -9`) in the middle of the copy | 0 cut zips; a new run completes the work and removes the remains |
| Simulate × run | the same numbers; simulate writes nothing |
| Input folder | no byte changed |
| Time | 2,500 games (962 MB): 10 to 12 s; full FBNeo: 2 min, with other work on the computer |

Not proved: real commercial ROMs; an emulator that opens the games; `.7z` (tested only with a
simulated 7-Zip); the `split` mode was checked only by the program itself.

## Step 3: validate ROMs (2027-01-01)

The same collections as step 2. A separate checker makes the count again from the zips and the DAT.

| What was proved | Result |
|---|---|
| Full FBNeo (9,355 zips) | 9,320 good, the same as the checker and as igir |
| 2,500 games (962 MB) | 2,516 good of 2,525, the same as the checker |
| 25 difficult cases | 16 good, the same as the checker; the other 9 with the correct reason |
| Damaged, cut, empty, incomplete, of a different version | they do not count as found now (before, they did) |
| Other name, repeated, in parts, no BIOS, no CHD | each one with its reason |
| Name in latin-1 | read; in step 2, which depends on igir, there is a warning |
| Simulate × audit × run | the same numbers; simulate writes nothing |
| Time, full FBNeo | 15.5 s the first time, 2.3 s after that |
| DAT of the size of MAME | 10 s, 859 MB of memory |

Not proved: the contents of `.7z` and `.chd` are not compared with the DAT. The time of the first
read of a real collection (tens of GB) depends on the disk.

## Step 4: compare two folders (2027-01-01)

A separate checker makes the comparison again with MD5, without code of the project.

| What was proved | Result |
|---|---|
| 24 difficult files, 13 in A and 11 in B (accents in two forms, uppercase, repeated, moved, empty, links, latin-1) | 0 incorrect lines in 14 |
| 4,000 pairs, 1,000 of them with a different name (800 MB) | 0 incorrect lines in 4,014; 2 s, 48 MB of memory |
| One file of 700 MB on each side | 1.4 s, 41 MB (with the files already in the memory of the system) |
| Same folder, one in the other, a file in the place of the folder | it stops with an error and tells which one |
| The two folders at the end | MD5 of each file the same as before |

Not proved: the time on a slow disk or on a network, which depends on the read of the files of equal
size.

## Step 5: organize pictures (2027-01-01)

Art of box3d (223 different pictures) with the names that libretro, LaunchBox, and Skraper give to
pictures. The full DAT of FBNeo (9,355 games). A separate checker, without code of the project, tells
the game of each placed picture.

| What was proved | Before | Now |
|---|---|---|
| 4,964 names of libretro with a game in the DAT | 2,046 on the exact version, 58 on the incorrect game | 4,964 on the exact version |
| 2,984 names of LaunchBox (`Title-01`) | no match | 2,981 correct, 2 without a game, 1 incorrect |
| 2,984 names of Skraper (`sf2-image`) | 12 correct | 2,984 correct |
| 6,000 covers in the input, 2,442 families | — | 8,662 pictures placed, all correct; 5 s, 175 MB |
| 223 covers with mixed names | 9 versions with the cover of a different one | 1,519 placed, all correct |
| Empty file, cut file, and web page | became a cover | left out, with the reason |
| Second run | — | no change |
| The inbox at the end | — | MD5 of each file the same as before |

Limits: the error was *Moon War* × *Moonwar*. Covers of a different system in the same inbox can
match: of the 3,964 of the SNES, 347 match, almost all because an arcade game has the same name.
Damage in the middle of a picture is found only in step 6 or in the triage.

## Step 6: convert to WebP (2027-01-01)

The 223 pictures of box3d, as PNG. Chromium (a different reader) opened 90 pairs and compared each
pixel.

| What was proved | Result |
|---|---|
| 223 pictures | 64.4 MB → 8.5 MB (−87%), 22 s with 4 processes, no error |
| 90 pairs in Chromium | same size and transparency; mean difference 0.73 in 255, worst 1.84 |
| 26 difficult files (16 bits, palette, CMYK, rotated, link, `%`, latin-1, uppercase, animation…) | 18 converted; the others with the reason |
| `kill -9` two times in the middle and one more run | 223 of 223 originals kept, nothing left over |
| Undo | all the files come back, same MD5 |

Comparison with box3d, which writes with quality 95 (32 pictures at random; RMSE from 0 to 1):

| | Size | Mean error | Worst error | Larger than the PNG |
|---|---|---|---|---|
| EVS before (85) | 14.1% of the PNG | 0.0045 | 0.0117 | 2 |
| box3d (95) | 20.2% | 0.0031 | 0.0091 | 3 |
| EVS now (85) | 14.2% | 0.0039 | 0.0096 | 0 |

Limit: a picture larger than what WebP accepts is found only in the real run, not in the simulation.

## Step 15: image triage (2027-01-01)

Two sets: the 223 pictures of box3d, and 506 pictures with a known answer. The second set has 45
pictures at random in versions that are smaller, compressed, blurred, enlarged, gray, and with 256
colors. It also has 14 screens and scenes of pixel art, and 28 smooth drawings of the packages
`pyxel` and `arcade`. Screens of libretro games were not used: the test network does not permit it.

| What was proved | Before | Now |
|---|---|---|
| 223 pictures: time / second time | 144 s / 26 s | 37 s / 1.5 s |
| 223 pictures: largest group of duplicates | 64 different pictures | 2 almost equal |
| 223 pictures: false "pixel art" | 6 | 0 |
| Intentionally blurred (90) | not measured on this set | 81 found; the other 9 are shown as blank |
| Sharp pictures marked as blurred (45 originals and 270 versions) | — | 0 |
| Copies in a different size or as WebP (90) | — | 88 found; the other 2 are of an almost smooth picture (shown as blank) |
| Groups that mix different pictures | — | 0 |
| Pixel art (14, and the same enlarged 3 times) | — | 25 of 28 |
| Smooth drawings marked as pixel art (28) | — | 4, small and with straight lines |
| 26 difficult files | — | 3 damaged, with the reason; MD5 of all the same |
| 10 thousand pictures: search for duplicates | — | 7 s |

Limits: a picture that was only enlarged 4 times is marked as blurred in 1 of 3 cases. A transparent
logo and its JPEG copy with a white background are not found as duplicates.

## Step 7: enlarge pictures (2027-01-01)

The real program (upscayl-bin 20240601 and the fixed models), with software Vulkan: the pictures are
the same as from a GPU, but the time of the network is not. Art of box3d made smaller, enlarged 2
times, and compared with the real one (RMSE: a lower value is nearer).

| What was proved | Before | Now |
|---|---|---|
| Cover, `realesrgan-x4plus` (only the enlargement, without the compression of the final file) | 0.090 (with sharpening) | 0.065 |
| Cover, `realesrgan-x4plus-anime` | 0.101 | 0.073 |
| Cover, `realesr-animevideov3-x4` | 0.074 | 0.057 |
| Fine detail compared with the real one (default model) | 137% (too much) | 88% |
| Folder of models without "models" in its path | all fail | it operates |
| 1920x960 with scale 4, work outside the network | 31 s | 11 s |
| 4500x5800 with scale 4 as WebP | an error after the enlargement | skipped in 0.03 s |
| Ctrl+C with 4 pictures | one more picture of the queue started | it stops in 0.1 s, 4 originals not changed |
| 26 difficult files | 4 errors | 3 skipped with the reason; the one of 1 pixel uses the simple method |

Also proved: rotation, CMYK, gray, 16 bits, transparency, and names with `%` or not in UTF-8. The
kept originals are identical (MD5). Model x2 with scale 3 and 4. A kill in the middle keeps the
originals, and the next run completes the work. Pixel art is enlarged pixel by pixel.

Limits: the comparison of each pixel (RMSE) is better for a usual enlargement (0.052 on the same
cover), which is blurred. The gain of the network is a sharp edge, not fidelity. Very small text can
be drawn incorrectly. The time on a real GPU was not measured: `emupipeline upscale-bench` measures
it on your computer.

## Step 13: image presets (2027-01-01)

Art of box3d: 13 prepared pictures (cover, color logo, white logo, with a white background, as JPEG,
pixel art, one color only), the 223 pictures, and 26 difficult files.

| What was proved | Before | Now |
|---|---|---|
| `transparent_logo` on a transparent white logo | it goes away: only a thin line of the edge stays | the same |
| `transparent_logo` on a sign with white in it | a hole in the middle | only the background is removed |
| `transparent_logo` on a JPEG | white background, no warning | transparent PNG |
| Picture of one color only (`transparent_logo`, `old_scan`) | 1 empty pixel | no change, with the reason |
| Pixel art as lossless WebP, `transparent_logo`: colors | 31 become 3,721 | 31 |
| Damaged files | the simulation counts them as good; the run has 3 errors | skipped with the reason in the two modes |
| 223 pictures, `transparent_logo` | — | 87 s; again, 0.6 s; kept originals identical (MD5) |

Restoration, on three pictures with intentional damage (RMSE against the good picture; lower is
better):

| Damage | No preset | Before (median) | Now (despeckle) |
|---|---|---|---|
| JPEG quality 15 | 0.045 / 0.058 / 0.045 | 0.045 / 0.057 / 0.047 | 0.042 / 0.054 / 0.043 |
| JPEG quality 40 | 0.029 / 0.040 / 0.032 | 0.034 / 0.044 / 0.040 (worse) | 0.028 / 0.038 / 0.031 |
| Noise | 0.029 / 0.029 / 0.030 | 0.028 / 0.030 / 0.032 | 0.019 / 0.019 / 0.016 |

Yellow cover (35% yellow tone): the error of structure (DSSIM) goes from 0.106–0.123 to 0.002–0.012;
with the old recipe, to 0.007–0.026. On a good cover the new recipe changes less (RMSE 0.002–0.046
against 0.008–0.082).

Limits: the restoration presets are for a damaged picture; a good one can lose a small quantity of
detail. White that is closed in the letters of a logo stays (`inside: true` removes it). On a dark
background, a light edge of 1 pixel can stay around a logo that had a white background.

## Step 16: normalize (2027-01-01)

A library in the format of ES-DE, made with the art of box3d: 246 pictures (covers, 3D boxes,
physical media, logos, screens), and versions as JPEG, WebP, CMYK, gray, 256 colors, GIF, BMP, and 4K.

| What was proved | Before | Now |
|---|---|---|
| Written again | 242 | 129; 113 had the correct size already |
| Error (RMSE) on a WebP that had the correct size | 0.0085 each time | 0 (same file) |
| Error on a JPEG of quality 70 that had the correct size | 0.0022 | 0 (same file) |
| WebP logo of 18 KB that was transparent | PNG of 116 KB | the same WebP |
| Folder of kept files | 76.5 MB | 62.7 MB |

A cover of 1900x2450 made smaller is the same as the reference (error 0). Second run: nothing to do.
All the kept originals are identical to the files before (MD5). Program stopped with `kill -9` in the
middle: no contents lost. The next run completed the work and removed the hidden remains (older than
1 h). Time: 38 s in the first run (4 at a time), 0.5 s in the second.

Limits: a photo in the folder `marquees` is made as small as a logo (800x320). The black background
of a logo is not removed. The data of the file (EXIF) stay in a picture that was not written again.

## Step 8: videos (2027-01-01)

Parts of the 4 videos of box3d, in 27 files. Video: H.264, Xvid, MPEG-2, VP8, VP9, AV1, FFV1, and
without compression. Audio: AAC, MP3, Opus, Vorbis, FLAC, PCM, ADPCM. Special cases: two tracks with
subtitles, rotated, interlaced, 10 bits, 4:4:4, variable rate, odd size, cover in the file, difficult
names, and 5 damaged files. ffmpeg 6.1.1.

| What was proved | Before | Now |
|---|---|---|
| Batch with damaged files | it stopped at the 3rd error; the 2nd run stopped at the same place | 19 encoded again, 5 skipped with the reason, 0 errors |
| Cover in the file, odd size, ADPCM audio | error | they operate |
| `smart_skip: false`, three runs | 105 → 100 → 98 KB, compressed each time | the 2nd run changes nothing |
| AV1 | encoded again (loss) | it stays |

Originals: the 27 contents are still on the disk (MD5). `kill -9` in the middle: the videos are not
changed; the next run removes the hidden remains.

| 1080p, 4 cores, 2 at a time | Result |
|---|---|
| 4 parts of 30 s in heavy H.264 (50.5 MB) | 4.8 MB (−90%), SSIM 0.994 to 0.998, 92 s |
| 4 parts of 1 min as they are in box3d (8 MB) | H.265 would be 23% to 32% larger: they stay; 175 s the first time, recorded after that |

Limits: only an encode tells that the new file is not smaller. The panel shows the progress for each
file, not in a long video. The color formats 4:4:4 and RGB are kept, and some players cannot play
them. A video that is cut before its end is found only in the real run (the simulation reads only the
header).

## Step 9: gamelist.xml (2027-01-01)

The DAT of FBNeo (9,355 games) and the real ES-DE, compiled from its source code, which reads the
file. The ROMs are zips with the correct name and no game in them: the step uses only the name.

| What was proved | Before | Now |
|---|---|---|
| Game screen in ES-DE | year, manufacturer, and genre empty | `sf2`: 1991, Capcom, Fighter / Versus |
| BIOS (33 in FBNeo) | they were games in the list | left out, named in the log |
| Simulation with an unreadable gamelist | it told that it would write | an error, the same as the run |
| Folder with a name in latin-1 | the step stopped, no gamelist | only that game is left out, with the reason |
| Favorite set in ES-DE | kept | kept |

With 9,322 games: 3.1 s and 164 MB; the 2nd run writes nothing. `kill -9` at 21 moments, also around
the write: the file is always the full old one or the full new one, with the 601 favorites and texts
of the user.

Step run while ES-DE is open: ES-DE does not delete the new list. It writes again only the game that
you change, with its old data, and shows the others when it opens again.

Limits: it reads only `.zip`. A BIOS that an older version wrote stays in the file (ES-DE ignores
it). The year becomes 1 January, because the DAT has only the year.

## Step 11: launchers of Ports (2027-01-01)

18 folders with real compiled programs (Linux and Windows), and each launcher **opened**, as ES-DE
does and as the specification tells. Real ES-DE and real Wine 9.0.

| What was proved | Before | Now |
|---|---|---|
| Launchers that open | 5 of the 12 started the game; the step stopped at a latin-1 folder | 16 of 16; 2 folders left out, with the reason (empty, latin-1) |
| Folder `` Game $HOME `x` `` | ES-DE tried to run `x` | it opens the game |
| `.exe` in Wine, with `ESYNC=1` | it selected the crash reporter | it opens `Zelda.exe`, with the variable |
| Ports in ES-DE after a Windows game | 220 items | 16 |
| 2nd run | – | nothing written |

100 games with 100 thousand files: 0.3 s.

Limits: the Wine of this test has only 64-bit programs. GameMode, MangoHud, and umu-run were not
really opened. ES-DE shows the name of the launcher file, with `_` in the place of `$`, quotation
marks, backquote, and backslash.

## Step 12: compress ROMs (2027-01-01)

A library of 36 files in 7 systems, with the real `chdman` 0.289, `dolphin-tool` 0.2512.1, and
`maxcso` 1.13. The discs were made for the test (correct sectors and headers, invented contents):
they are not commercial games.

| What was proved | Before | Now |
|---|---|---|
| The full library | 9 of 14 games; it stopped with 3 errors | 14 of 14; 7 bad files skipped, with the reason |
| `.bin` without a `.cue` | `chdman` runs until the 60 min limit | compressed |
| Contents of each compressed file, extracted | – | 14 of 14 the same as the originals |
| Restore the originals | – | the 36 files are the same (SHA-256) |
| `kill -9` at 10 moments | – | nothing lost, no bad CHD; a new run completes the work and removes the partial file |
| 2nd run | – | 0.3 s, nothing done again |

Speed and size, with 532 MB of mixed data (programs, texts, videos, zeros), 4 cores:

| Format | Compress | Size | Extract (1 core) |
|---|---|---|---|
| CHD of a DVD, default of `chdman` (before) | 150 s | 276 MB | 10.9 s |
| CHD of a DVD, zstd (now; EmuDeck) | 40 s | 281 MB | 2.5 s |
| PSP as CSO (default) | 107 s | 298 MB | 4.8 s |
| PSP as CHD, zstd, block of 2048 | 42 s | 294 MB | 2.9 s |

On the same library, the commands of EmuDeck fail on the two CUEs made in Windows, and stop without
an end on the CUE without a track. Its script deletes the original with `rm` after code 0, without a
check of the contents; this was not copied.

Limits: no game was opened in an emulator. The support of zstd was found in the code of PCSX2 2.0.0
and PPSSPP 1.17.1. In a large game, the panel does not show the percentage. A `.bin` without a `.cue`
with an audio first track is not recognized.
