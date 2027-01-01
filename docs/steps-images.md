# Steps for pictures

[← All guides](../README.md#guides) · [All steps](steps.md)

All these steps work in `paths.images`, in place. The previous picture goes to the [kept files](recover-files.md). The image triage only reads.

**In each step:**

- The step does not change an animation (GIF, animated WebP, APNG). The result would have only the first frame.
- It turns a photo that has a rotation mark (EXIF), and keeps the color profile. A CMYK picture becomes sRGB.
- It skips a file that is empty, cut, or not a picture. The log and the report tell you the reason.

**Which step do I need?**

| Problem | Step |
|---|---|
| The pictures are loose and have random names. | [Organize pictures](#organize-pictures) |
| I do not know which pictures are bad. | [Image triage](#image-triage) |
| The pictures are too small. | [Enlarge pictures](#enlarge-pictures) |
| The colors are faded, or the picture has noise. | [Apply a preset](#apply-a-preset) |
| A logo has a white background. | [Normalize pictures](#normalize-pictures) or [Apply a preset](#apply-a-preset) |
| The pictures have different sizes. | [Normalize pictures](#normalize-pictures) |
| The files use too much space. | [Convert to WebP](#convert-to-webp) (do it last) |

## Organize pictures

This step takes loose pictures from `paths.images_inbox`, finds the game of each picture, and puts it where ES-DE looks.

```mermaid
flowchart TD
    A["Take one picture"] --> C{"Is the name a<br/>ROM name in the DAT?"}
    C -- Yes --> OK["Game found"]
    C -- No --> D{"Is the name a<br/>game title in the DAT?"}
    D -- Yes --> OK
    D -- No --> E{"Is a title almost<br/>the same?"}
    E -- Yes --> OK
    E -- No --> NO["No game. Write the name<br/>in unmatched_images.txt"]
    OK --> F["Put the picture<br/>in the library"]
```

It knows the names that scrapers give:

| Name | Source | Result |
|---|---|---|
| `Arkanoid (World, older).png` | libretro | It finds the exact version, also a clone. |
| `Metal Slug 2-01.png` | LaunchBox | It ignores the number at the end. |
| `sf2-image.png`, `sf2-thumb.png` | Skraper | It ignores the ending. |
| `sf2-marquee.png`, `sf2-screenshot.png` | Skraper | It uses the picture only if `images.media_folder` has the same type. |

**Rules for titles.** A wrong picture is worse than no picture.

- A title also counts without its subtitle, and by each of its names. "Samurai Spirits" finds *Samurai Shodown / Samurai Spirits*.
- `2` and `II` are the same. "The Simpsons" and "Simpsons, The" are the same.
- A close match forgives a typing error. It never forgives a different number or an extra word: "KOF 98" is never KOF 97.
- If some games have the same title, the original game wins against a hack or a bootleg.

**If two pictures want the same game,** the ROM name wins, then the title, then the close match. Each game gets one picture. Later, a better match replaces the picture, but an equal match does not.

| Setting | Values |
|---|---|
| `images.media_folder` | The system and the type of picture: `arcade/covers` (default), `arcade/marquees`, … |
| `images.organization_mode` | `es-de` (default): where ES-DE looks. `subfolders`: one folder for each driver. `flat`: all in one folder. |
| `images.mode` | `symlink` (default): a link, without more disk space. `copy`: use it for external disks. |
| `images.fuzzy_threshold` | How close a title must be. `0.80` is the default. `1.0` uses only exact titles. Do not use `0.0`: each picture gets a wrong game. |
| `images.fuzzy_action` | `place` (default). `report_only`: write the close matches only in the report. |

## Convert to WebP

This step changes PNG, JPG, and BMP pictures to WebP. In our test with 223 pictures, the files became 87% smaller and looked the same.

- `webp.quality` is a number from 1 to 100. The default is 85. The other picture steps also use it when they write a WebP.
- Transparency stays.
- A simple logo or a mask is saved without loss, if that file is smaller.
- If a good WebP of the same picture exists, the step does not convert again. If the WebP is a different picture, the two files stay and the log tells you.
- It skips a picture with a side of more than 16383 pixels. This is the limit of WebP.

Run this step after the other picture steps. Each change to a WebP compresses the picture again.

## Enlarge pictures

This step makes small pictures 2, 3, or 4 times larger with a neural network. It uses `upscayl-bin` with the Real-ESRGAN models.

Install the program first: `emupipeline tools install upscayl`. This also installs the models.

| Setting | Default | Meaning |
|---|---|---|
| `upscale.model` | `realesrgan-x4plus` | For scanned covers, photos, and 3D. For 2D art, use `realesrgan-x4plus-anime`. For simple art, `realesr-animevideov3-x2` is fast. |
| `upscale.scale` | `2` | `2`, `3`, or `4`. |
| `upscale.max_long_side` | `3840` | The step does not enlarge a picture whose long side is more than this (4K). `0`: no limit. |
| `upscale.route` | `true` | Enlarge pixel art without the network. The pixels stay sharp, with no new colors. |
| `upscale.tile` | `0` (automatic) | A smaller number, for example `128`, uses less video memory. |
| `upscale.gpu_id` | `auto` | The number of the GPU. |
| `upscale.parallel` | `1` | Pictures at the same time. With one GPU, use `1`. |
| `upscale.post_preset` | none | A preset to apply to the result. More sharpening usually adds halos. |
| `upscale.models_dir` | none | A folder with your own models. |

The step compares each result with the original. The size must be exact, and it must be the same picture. If the GPU writes a black picture, it is an error and the original stays.

The network can change very small text. Look at the result. If you do not like it, [put back the original](recover-files.md).

The step never enlarges the same picture two times. To use another model, put back the originals first.

### Compare the models

To find the best model for your GPU, use **Medir…** in the **Imagens** area, or this command:

```bash
emupipeline upscale-bench --images 5 --tiles 0,128,256
```

It makes some of your pictures smaller, enlarges them again, and compares the result with the original. Your pictures do not change.

| Column | Meaning |
|---|---|
| `s/imagem` | Seconds for one picture |
| `RMSE` | Difference from the original. A smaller number is better. |

### Add your own model

`upscayl-bin` runs the NCNN models of the ESRGAN family.

1. Get the two files of the model: `<name>.param` and `<name>.bin`. A PyTorch file (`.pth`) does not work.
2. Put the two files in one folder.
3. Set `upscale.models_dir` to the folder and `upscale.model` to the name.
4. Compare it with the other models.

## Apply a preset

A preset is a list of operations. This step applies one preset to your pictures.

First, use the preview in the **Imagens** area of the Control Center. It changes nothing.

![A faded cover, before and after the preset capa_desbotada](images/images.webp)

| Setting | Meaning |
|---|---|
| `imaging.apply.preset` | The name of the preset. |
| `imaging.apply.folders` | Only these media folders, for example `marquees`. Empty: all the pictures. |

> **Use a repair preset only on damaged pictures.** A good picture can lose quality. Set `imaging.apply.folders` for the logo and scan presets.

| Preset | Use it for |
|---|---|
| `capa_desbotada` | A faded or yellow cover |
| `jpeg_ruim` | Noise and JPEG blocks |
| `scan_antigo` | An old scan: cut the margin, remove noise, and correct the colors |
| `logo_transparente` | A logo with a white background. White inside the logo stays. |
| `nitidez_suave`, `nitidez_forte` | Light or strong sharpening |
| `nitidez_upscale` | Sharpening after you enlarge a picture |
| `pixel_art` | Enlarge pixel art 2 times |
| `normalizar_capa`, `normalizar_logo`, `normalizar_tela` | Normalize pictures uses them |

The step does not apply the same preset two times to a picture.

### Make your own preset

Add it in `imaging.presets`. Each item is an operation, with or without settings:

```yaml
imaging:
  presets:
    minha_capa:
      - {contrast_stretch: {per_channel: true}}
      - {unsharp: {sigma: 0.8, amount: 0.8}}
      - strip
```

These are the operations:

- **Sharpness and noise:** `unsharp`, `adaptive_sharpen`, `despeckle`, `median`, `denoise`.
- **Color:** `auto_level`, `auto_gamma`, `white_balance`, `contrast_stretch`, `modulate`, `srgb`.
- **Shape and size:** `deskew`, `trim`, `resize`, `extent`, `nearest_scale`.
- **Other:** `transparent`, `strip`.

To clear the background also inside a logo (for example in the holes of the letters), use `{transparent: {inside: true}}`.

## Image triage

This step finds the pictures that have a problem. **It only reads.** You decide what to do with each picture.

![The result of the triage, with duplicates and small pictures](images/triage.webp)

| Class | Meaning | Setting (`imaging.triage`) |
|---|---|---|
| `small` | The long side is less than the limit. | `min_long_side` (640) |
| `broken` | The file is empty, cut, or not a picture. | — |
| `blank` | The picture has almost one color. | `blank_stddev` (0.02) |
| `blurry` | The picture has little fine detail. | `blur_detail` (0.45) |
| `pixel_art` | The picture has few colors and hard edges. | `pixel_art_max_colors` (256) |
| duplicate | The same picture, also in another size, format, or quality. | `dhash_distance` (6) |

It writes `triagem-<date>.csv` and `triagem-<date>.html` in the reports folder. The next run measures only the new pictures.

The classes are not perfect. A small drawing with straight edges can be `pixel_art`. A picture that was enlarged only a little can pass as sharp.

## Normalize pictures

This step gives your pictures the correct size for a 1920×1080 screen.

| Folder | Result |
|---|---|
| `covers`, `backcovers`, `3dboxes`, `physicalmedia` | Fit in 1024×1024 |
| `marquees` | Cut the margin, make the white background transparent, and fit in 800×320 |
| `screenshots`, `titlescreens` | Fit in 1280×960 |

- The pictures must be in folders with these names, for example `snes/covers`. The step does not change the other folders.
- A smaller picture keeps its size. To make it larger, use [Enlarge pictures](#enlarge-pictures).
- The step does not save a picture that is already correct. Thus the picture does not lose quality.
- A logo in JPEG, BMP, or GIF becomes a PNG, because it needs transparency.
- `miximages` is not in the list, because ES-DE makes these pictures.

To use another preset for a folder, set `imaging.normalize.profiles`.
