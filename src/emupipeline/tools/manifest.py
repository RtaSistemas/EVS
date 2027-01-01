"""
Manifest of the external tools of EmuPipeline.

Each tool tells:
  - which executables it gives, and their possible names in the PATH;
  - how to read the version;
  - which steps use it (and if the step does not run without it);
  - where to download the newest version (if there is a portable program);
  - the name of the package in each family of distributions, for a person who prefers the system;
  - folders of known manual installations (example: scripts that install in /opt/<tool>).

Only HTTPS and the sources declared here. Nothing comes from an input of the user.
"""

from __future__ import annotations

import platform
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Binary:
    """An executable that a tool gives."""

    name: str  # name of the link in bin/ and name to search in the PATH
    aliases: tuple[str, ...] = ()  # other accepted names in the PATH (example: DolphinTool)


@dataclass(frozen=True, slots=True)
class Source:
    """
    Where to download the tool.

    kind:
      github     — releases of a repository; `asset` is a regex of the name of the file
      npm        — package of the npm registry (ready program in the .tgz)
    format:
      tar | zip | appimage | npm
    """

    kind: str
    location: str  # "owner/repo", name of the npm package, or URL of the page
    asset: str = ""  # regex; the named group "version" (if there is one) gives the version
    format: str = "tar"
    checksums_asset: str | None = None  # file "sha256  name" published in the release
    fallback_url: str | None = None  # fixed URL, used if the API does not answer
    fallback_version: str = "latest"


@dataclass(frozen=True, slots=True)
class Pin:
    """
    Tested version of a tool, with the SHA-256 of the file (WO-001 T9, D4).

    `emupipeline tools install` uses this version by default; `--latest` gets the newest one. The
    hashes were calculated from the downloaded files (see PINNED_AT).
    """

    version: str
    url: str
    filename: str
    sha256: str


@dataclass(frozen=True)
class DataPack:
    """
    Data that the tool needs (example: models of the upscaler), always pinned.

    Downloaded with a checked SHA-256. From the archive, only the folder `member` (at any depth)
    goes to `<version>/<dest>`. There is no package without a checksum.
    """

    url: str
    filename: str
    sha256: str
    member: str  # name of the folder in the archive
    dest: str  # folder in the installed version


# When the hashes below were checked (download + sha256sum).
PINNED_AT = "2026-12-04"


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """An external tool."""

    id: str
    label: str
    description: str
    binaries: tuple[Binary, ...]
    used_by: tuple[str, ...] = ()  # IDs of steps (or "catalog")
    needed_by: tuple[str, ...] = ()  # steps that do not operate without it
    version_args: tuple[str, ...] = ("--version",)
    version_regex: str = r"(\d+(?:\.\d+)+)"
    min_version: str | None = None
    source: Source | None = None
    packages: dict[str, str] = field(default_factory=dict)  # family → command
    legacy_paths: tuple[str, ...] = ()  # known manual installations
    slim: bool = False  # installs only the executables (and the license), not the full package
    pinned: Pin | None = None  # tested version (only x86_64; for a different architecture: None)
    data: tuple[DataPack, ...] = ()  # pinned data installed with it (example: models)
    notes: str = ""

    @property
    def installable(self) -> bool:
        """True if EmuPipeline can download this tool."""
        return self.source is not None

    @property
    def primary(self) -> Binary:
        """Main executable (used to read the version)."""
        return self.binaries[0]


def machine_arch() -> str:
    """'x86_64' or 'aarch64' (other values come back as the system tells them)."""
    m = platform.machine().lower()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(m, m)


def _arch_words() -> tuple[str, str, str]:
    """(btbn, npm, 7zip) — how each project names the architecture."""
    if machine_arch() == "aarch64":
        return "linuxarm64", "arm64", "arm64"
    return "linux64", "x64", "x64"


_NPM = "https://registry.npmjs.org/@emmercm"
_GH = "https://github.com"

# Tested versions for x86_64, with the SHA-256 of the downloaded file. Without a pin here: ffmpeg
# (BtbN publishes only daily "latest" builds) and igir (name of the file of the release not
# checked). ImageMagick: AppImage with a version in the releases of GitHub (its libwebp is the one
# of Ubuntu with the correction of CVE-2023-4863: same .text). For the ones without a pin, the
# newest version is used, and only if the source publishes a checksum (D4).
PINS_X64: dict[str, Pin] = {
    "chdman": Pin(
        "0.289.0",
        f"{_NPM}/chdman-linux-x64/-/chdman-linux-x64-0.289.0.tgz",
        "chdman-linux-x64-0.289.0.tgz",
        "aafad6be5d6fe078de3bcba38d9923273c37e193b83bd5c222974d7900ea41ff",
    ),
    # 0.2603.4 to 0.2606.2 crash (SIGSEGV) in a conversion to RVZ. Before you change the version:
    # tests/integration/test_compress_real.py::test_dolphin_tool_does_not_crash.
    "dolphin-tool": Pin(
        "0.2512.1",
        f"{_NPM}/dolphin-tool-linux-x64/-/dolphin-tool-linux-x64-0.2512.1.tgz",
        "dolphin-tool-linux-x64-0.2512.1.tgz",
        "337b9b57b5f30798c0fd3300da6d03cbeaf834cbb646ecf24a462703f289ac9a",
    ),
    "maxcso": Pin(
        "0.1130.16",
        f"{_NPM}/maxcso-linux-x64/-/maxcso-linux-x64-0.1130.16.tgz",
        "maxcso-linux-x64-0.1130.16.tgz",
        "259510ba508ce2d1f11a3c84b94f350eb41c03d78dc1361f3ee094ac16511c95",
    ),
    "7zip": Pin(
        "2501",
        f"{_GH}/ip7z/7zip/releases/download/25.01/7z2501-linux-x64.tar.xz",
        "7z2501-linux-x64.tar.xz",
        "4ca3b7c6f2f67866b92622818b58233dc70367be2f36b498eb0bdeaaa44b53f4",
    ),
    "imagemagick": Pin(
        "7.1.2-35",
        f"{_GH}/ImageMagick/ImageMagick/releases/download/7.1.2-35/"
        "ImageMagick-7.1.2-35-gcc-x86_64.AppImage",
        "ImageMagick-7.1.2-35-gcc-x86_64.AppImage",
        "f111044ed06b68cfb478df724c5a32d35145afa21073242f888d234a2f8cc002",
    ),
    "upscayl": Pin(
        "20240601-103425",
        f"{_GH}/upscayl/upscayl-ncnn/releases/download/20240601-103425/"
        "upscayl-bin-20240601-103425-linux.zip",
        "upscayl-bin-20240601-103425-linux.zip",
        "6dad58da39547d64753470ef5a24c4094ce1085b9cb81dabf7e44bd3b7a807a4",
    ),
}


# Models of the upscaler: the folder models/ of Real-ESRGAN-ncnn-vulkan 20220424 (realesrgan-x4plus,
# realesrgan-x4plus-anime, realesr-animevideov3-x2/x3/x4). The program that comes with it is not
# used: the upscaler is upscayl-bin (D13).
UPSCALE_MODELS = DataPack(
    url=f"{_GH}/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/"
    "realesrgan-ncnn-vulkan-20220424-ubuntu.zip",
    filename="realesrgan-ncnn-vulkan-20220424-ubuntu.zip",
    sha256="e5aa6eb131234b87c0c51f82b89390f5e3e642b7b70f2b9bbe95b6a285a40c96",
    member="models",
    dest="models",
)


def _tools() -> tuple[ToolSpec, ...]:
    """Tools with the pin of the current architecture (only x86_64 has pins)."""
    from dataclasses import replace

    tools = _base_tools()
    if machine_arch() != "x86_64":
        return tools
    return tuple(replace(t, pinned=PINS_X64.get(t.id)) for t in tools)


def _base_tools() -> tuple[ToolSpec, ...]:
    btbn, npm_arch, sz_arch = _arch_words()
    im_arch = machine_arch()
    return (
        ToolSpec(
            id="ffmpeg",
            label="FFmpeg",
            description="Converts and optimizes videos (ffmpeg) and reads the codec (ffprobe).",
            binaries=(Binary("ffmpeg"), Binary("ffprobe")),
            used_by=("optimize_videos",),
            needed_by=("optimize_videos",),
            version_args=("-version",),
            # Release: "version n8.1"; build master: "version N-129473-g979c397ce7".
            version_regex=r"version (?:n)?(\d+(?:\.\d+)+|N-\d+-g[0-9a-f]+)",
            min_version="4.0",
            source=Source(
                kind="github",
                location="BtbN/FFmpeg-Builds",
                asset=rf"^ffmpeg-n(?P<version>\d+\.\d+)-latest-{btbn}-gpl-\d+\.\d+\.tar\.xz$",
                format="tar",
                checksums_asset="checksums.sha256",
                fallback_url=(
                    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
                    f"ffmpeg-master-latest-{btbn}-gpl.tar.xz"
                ),
                fallback_version="master",
            ),
            packages={
                "fedora": "sudo dnf install ffmpeg",
                "debian": "sudo apt install ffmpeg",
                "arch": "sudo pacman -S ffmpeg",
            },
            legacy_paths=("/opt/ffmpeg/ffmpeg", "/opt/ffmpeg/ffprobe"),
            slim=True,  # the package has ffplay, docs, and manpages (~500 MB); we use only 2 programs
        ),
        ToolSpec(
            id="igir",
            label="igir",
            description="Organizes, checks, and renames ROMs from the DATs.",
            binaries=(Binary("igir"),),
            used_by=("rom_manager",),
            needed_by=("rom_manager",),
            min_version="1.8",
            source=Source(
                kind="github",
                location="emmercm/igir",
                # The names of the files change between versions; any Linux asset of the
                # architecture is accepted.
                asset=r"(?i)linux.*("
                + ("arm64|aarch64" if npm_arch == "arm64" else "x64|amd64|x86_64")
                + r").*\.(tar\.gz|zip)$",
                format="tar",
            ),
            packages={"any": "npm install -g igir   (needs Node.js 22.22+ or 24.15+)"},
            legacy_paths=("/opt/igir/igir",),
        ),
        ToolSpec(
            id="chdman",
            label="chdman",
            description="Compresses CD/DVD images to CHD (PS1, PS2, Dreamcast, Saturn…).",
            binaries=(Binary("chdman"),),
            used_by=("compress_roms",),
            version_args=(),
            version_regex=r"manager (\d+\.\d+)",
            source=Source(kind="npm", location=f"@emmercm/chdman-linux-{npm_arch}", format="npm"),
            packages={
                "fedora": "sudo dnf install mame-tools",
                "debian": "sudo apt install mame-tools",
                "arch": "sudo pacman -S mame-tools",
            },
            notes="Static program from the project chdman-js (same author as igir).",
        ),
        ToolSpec(
            id="dolphin-tool",
            label="dolphin-tool",
            description="Converts GameCube and Wii images to RVZ.",
            binaries=(Binary("dolphin-tool", aliases=("DolphinTool",)),),
            used_by=("compress_roms",),
            version_args=(),
            source=Source(
                kind="npm", location=f"@emmercm/dolphin-tool-linux-{npm_arch}", format="npm"
            ),
            packages={"fedora": "sudo dnf install dolphin-emu-tool"},
        ),
        ToolSpec(
            id="maxcso",
            label="maxcso",
            description="Compresses PSP images to CSO/ZSO.",
            binaries=(Binary("maxcso"),),
            used_by=("compress_roms",),
            source=Source(kind="npm", location=f"@emmercm/maxcso-linux-{npm_arch}", format="npm"),
            packages={"arch": "sudo pacman -S maxcso"},
        ),
        ToolSpec(
            id="7zip",
            label="7-Zip",
            description="Reads .7z files (catalog and check of the ROMs).",
            binaries=(Binary("7zz", aliases=("7z", "7za")),),
            used_by=("catalog",),
            version_args=(),
            version_regex=r"7-Zip (?:\(z\) )?(\d+\.\d+)",
            source=Source(
                kind="github",
                location="ip7z/7zip",
                asset=rf"^7z(?P<version>\d+)-linux-{sz_arch}\.tar\.xz$",
                format="tar",
            ),
            packages={
                "fedora": "sudo dnf install 7zip",
                "debian": "sudo apt install 7zip",
                "arch": "sudo pacman -S 7zip",
            },
        ),
        ToolSpec(
            id="imagemagick",
            label="ImageMagick 7",
            description="The only picture engine: WebP conversion, check, sharpness.",
            binaries=(Binary("magick"),),
            used_by=(
                "convert_webp",
                "upscale_images",
                "image_presets",
                "image_normalize",
                "image_triage",
            ),
            needed_by=(
                "convert_webp",
                "upscale_images",
                "image_presets",
                "image_normalize",
                "image_triage",
            ),
            version_args=("-version",),
            version_regex=r"ImageMagick (\d+\.\d+\.\d+(?:-\d+)?)",
            min_version="7.0",
            source=Source(
                kind="github",
                location="ImageMagick/ImageMagick",
                asset=rf"^ImageMagick-(?P<version>7\.[0-9.\-]+)-gcc-{im_arch}\.AppImage$",
                format="appimage",
            ),
            packages={
                "fedora": "sudo dnf install ImageMagick",
                "arch": "sudo pacman -S imagemagick",
            },
            legacy_paths=("/opt/imagemagick/magick",),
            notes="The installation extracts the AppImage, thus FUSE is not necessary.",
        ),
        ToolSpec(
            id="upscayl",
            label="upscayl-bin (Real-ESRGAN NCNN)",
            description=(
                "The only upscaler (Vulkan: AMD, Intel, NVIDIA). The models are in the package."
            ),
            binaries=(Binary("upscayl-bin"),),
            used_by=("upscale_images",),
            needed_by=("upscale_images",),
            version_args=(),
            source=Source(
                kind="github",
                location="upscayl/upscayl-ncnn",
                asset=r"^upscayl-bin-(?P<version>[0-9-]+)-linux\.zip$",
                format="zip",
            ),
            data=(UPSCALE_MODELS,),
            notes="Needs a GPU with Vulkan (Mesa RADV on AMD, also BC-250).",
        ),
        ToolSpec(
            id="wine",
            label="Wine",
            description="Runs Windows ports. Install it with the system.",
            binaries=(Binary("wine"),),
            used_by=("ports_launchers",),
            packages={
                "fedora": "sudo dnf install wine",
                "debian": "sudo apt install wine",
                "arch": "sudo pacman -S wine",
            },
        ),
        ToolSpec(
            id="findmnt",
            label="findmnt (util-linux)",
            description=(
                "Identifies cards and disks by UUID in the catalog. Most distributions have it."
            ),
            binaries=(Binary("findmnt"),),
            used_by=("catalog",),
            packages={"any": "package util-linux"},
        ),
    )


TOOLS: tuple[ToolSpec, ...] = _tools()
_BY_ID: dict[str, ToolSpec] = {t.id: t for t in TOOLS}


def get_tool(tool_id: str) -> ToolSpec:
    """Tool by its ID. Raises KeyError with the list of valid IDs."""
    try:
        return _BY_ID[tool_id]
    except KeyError:
        raise KeyError(f"Unknown tool: {tool_id!r}. Use: {', '.join(_BY_ID)}") from None


def tool_for_binary(binary: str) -> ToolSpec | None:
    """Tool that gives an executable (by its name or other name)."""
    for tool in TOOLS:
        for b in tool.binaries:
            if binary == b.name or binary in b.aliases:
                return tool
    return None
