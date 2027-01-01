# Install

[← All guides](../README.md#guides)

## Install the program

The recommended method is the binary. It is one file with Python, all the steps, and the Control Center inside. The commands are in the [README](../README.md#install).

To update the program, replace the file with the file of the new release.

### Install from the source code

You need Python 3.11 or newer. The program is not on PyPI, so install it from the repository:

```bash
git clone https://github.com/rtasistemas/evs.git
cd evs
pip install -e ".[full]"
```

| Extra | What it adds | Use it for |
|---|---|---|
| *(none)* | `pyyaml`, `pydantic` | All the steps and the command line |
| `[web]` | FastAPI, uvicorn | The Control Center |
| `[full]` | All of the above | Normal use (recommended) |
| `[dev]` | Test and lint tools | Development |

Each release also has a wheel file. Install it with `pip install "emupipeline-5.1.0-py3-none-any.whl[full]"`.

## Install the external programs

Some steps use other programs. EmuPipeline finds them, checks their version, and installs them.

**In the Control Center:** open **Ferramentas e pastas** and click **Instalar ou atualizar…**.

![The area with the programs, the folders, and the settings](images/tools-and-folders.webp)

**In the terminal:**

```bash
emupipeline tools check              # what is installed, its version, and where
emupipeline tools install --missing  # install the missing programs
emupipeline tools install ffmpeg chdman
emupipeline tools update             # update the programs that EmuPipeline installed
emupipeline tools remove ffmpeg
emupipeline tools doctor             # check FUSE, Vulkan, PATH, permissions, free space
```

| Program | Steps that use it | Source |
|---|---|---|
| `ffmpeg`, `ffprobe` | Optimize videos | BtbN FFmpeg-Builds on GitHub |
| `igir` | Organize ROMs | igir releases on GitHub |
| `chdman` | Compress ROMs (CHD) | npm package `@emmercm/chdman-linux-*` |
| `dolphin-tool` | Compress ROMs (RVZ) | npm package `@emmercm/dolphin-tool-linux-*` |
| `maxcso` | Compress ROMs (CSO) | npm package `@emmercm/maxcso-linux-*` |
| `7zz` (7-Zip) | Organize ROMs and the catalog (`.7z` files) | 7-Zip releases on GitHub |
| `magick` (ImageMagick 7) | All the picture steps (but not Organize pictures), and the preview | ImageMagick releases on GitHub |
| `upscayl-bin` and its models | Enlarge pictures | Upscayl NCNN and Real-ESRGAN releases on GitHub |
| `wine`, `findmnt` | Make port launchers, and the catalog | Your package manager |

`upscayl-bin` needs Vulkan. Use a GPU (AMD, Intel, or NVIDIA). Mesa lavapipe also works without a GPU, but it is slow.

### Versions and checksums

`install` uses the version that we tested with this release. It compares the SHA-256 of the download with the value in the program. If the values are different, it stops.

| Option | Meaning |
|---|---|
| *(none)* | Install the tested version. |
| `--latest` | Install the newest version. We did not test it. In the Control Center, this is the box **Versão mais nova, não testada**. |
| `--allow-unverified` | Install a file that has no checksum. Terminal only. Use it only if you trust the source. |

`ffmpeg` and `igir` do not have a tested version. Use `--latest` for them. If the source has no checksum, add `--allow-unverified`. For `igir`, you can also use `npm install -g igir`.

If you installed a newer version with `--latest`, `update` keeps it. To go back to the tested version, use `--force`.

### Destination

| Destination | Programs | Links | Password |
|---|---|---|---|
| `system` | `/opt/emupipeline/tools/<program>/<version>/` | `/usr/local/bin/` | Yes |
| `user` | `~/.local/opt/emupipeline/tools/<program>/<version>/` | `~/.local/bin/` | No |

The default is `system`. On SteamOS the default is `user`, because an update of SteamOS can delete files outside your home folder. To select the destination, use `--prefix system` or `--prefix user`.

For `system`, run the command with `sudo`, or use the Control Center. The Control Center shows the password window of your desktop.

### What the installation does

1. It shows the plan: version, address, size, destination, and links.
2. It downloads the file to `~/.cache/emupipeline/downloads` and checks the checksum.
3. It runs the new program one time to read its version. If the program does not work, the previous version stays in use.
4. It puts the files in a new version folder. The previous version also stays on the disk.
5. It makes the links. It never replaces a file that it did not make.

### Where a step looks for a program

1. The path in the settings (for example `tools.chdman.path`). If this file does not exist, the step stops with an error.
2. The programs that EmuPipeline installed: `user` first, then `system`.
3. Manual installations in `/opt` (for example `/opt/ffmpeg/ffmpeg`).
4. The `PATH`.
