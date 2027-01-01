# Steps for videos, game list, and ports

[← All guides](../README.md#guides) · [All steps](steps.md)

## 8. Optimize videos

This step makes the videos in `paths.videos` smaller. It uses `ffmpeg` and works in place.

```mermaid
flowchart TD
    A["Take one video"] --> C{"Is it H.265<br/>or AV1 already?"}
    C -- Yes --> SK["Skip it"]
    C -- No --> D["Write the new video"]
    D --> V{"Same tracks and<br/>same duration?"}
    V -- No --> ER["Error.<br/>Keep the old video."]
    V -- Yes --> T{"Is it smaller?"}
    T -- No --> K["Keep the old video"]
    T -- Yes --> E["Use the new video.<br/>Move the old video to the kept files."]
```

| Setting | Default | Meaning |
|---|---|---|
| `videos.codec` | `libx265` | `libx265` (H.265) or `libx264` (H.264) |
| `videos.crf` | `28` | The quality, from 0 to 51. A lower number is better and larger. |
| `videos.smart_skip` | `true` | Skip the videos that have the correct codec already. |

**What goes into the new file (MP4):**

- All the video, audio, and text subtitle tracks, and the cover.
- The audio without changes. Only audio that MP4 cannot hold (PCM, ADPCM, WMA) becomes AAC.
- Not the attachments (for example fonts in an MKV). The log names them.

A video with picture subtitles (PGS, VobSub) does not change, because MP4 cannot hold them. The summary shows it as an error.

The step skips a file that is empty, cut, or has only audio, and tells you the reason. It does not try again a video that did not become smaller.

ffmpeg uses many CPU cores. Therefore this step uses only half of `global.threads`.

## 9. Make gamelist.xml

This step writes the game list that EmulationStation reads: path, name, driver, year, maker, category, and picture. Videos are not in the list.

**Reads** `paths.output_roms` and the DAT · **Writes** `paths.output_xml`

> **Close ES-DE before you run this step.** While it is open, ES-DE keeps the old list and can write it again.

- **Your data stays.** Favorites, play counts, and the emulator of each game stay in the file.
- **Your text stays.** The step fills only the empty fields. To use the text of the DAT, delete the field.
- A picture that does not exist any more changes to the picture that exists now.
- The categories come from `paths.catver_ini`. A clone without a category uses the category of its parent.
- A BIOS is not a game, so it is not in the list.
- If the step cannot read the file, it does not change the file. It stops with an error.
- If nothing changed, it does not write the file.

## 11. Make port launchers

A port is a game that runs on Linux directly, or a Windows game that runs with Wine. This step makes a launcher for each port, so that ES-DE can show it.

**Reads** `ports.source_dir` (one subfolder for each game) · **Writes** `ports.output_dir`

Use two different folders. For each game, the step writes `autorun.sh` and a `.desktop` file.

| Type | What the step looks for | What runs |
|---|---|---|
| Linux | A Linux program, `.AppImage`, `.x86_64`, or `.sh` | The file directly |
| Windows | A file with an extension of `ports.windows_extensions` (default `.exe`) | The file with `ports.windows_runner` (default `wine`) |

**How it selects the program.** It looks in the game folder, then in the subfolders (4 levels). The program with the name of the folder wins. Installers and crash reporters are last. If there are many programs, the log tells you which one it used.

**Good to know:**

- The Windows games share one Wine folder: `.wine_ports`, in `ports.output_dir`.
- Proton does not open an `.exe` file alone. Use `umu-run` as the runner.
- `ports.enable_gamemode` and `ports.enable_mangohud` add these programs to the command.
- `ports.windows_environment` sets variables for Wine, for example `ESYNC`.
- If you changed a launcher, the step makes it again and keeps your file in the [kept files](recover-files.md).
- The step does not delete a launcher whose game is gone. The log names it.
- The step skips a folder whose name has a control character or is not UTF-8.
