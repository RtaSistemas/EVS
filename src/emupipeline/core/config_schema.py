"""
Validation of the configuration with Pydantic v2 (a necessary dependency; EVS-WO-003 D13).

The error messages are always for the user. They show no technical tracebacks.
"""

from __future__ import annotations

import difflib
import os
import re
from pathlib import Path
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic.functional_validators import AfterValidator, BeforeValidator

_REGION = re.compile(r"[A-Z]{2,5}")


def _refuse_blank(v: Any) -> Any:
    # Path("") is the current folder: an "empty" field would point to the folder of the command.
    if isinstance(v, str) and not v.strip():
        raise ValueError("empty path: delete the key (or use null) for the default value")
    return v


def _expand_path(v: Any) -> Path:
    return Path(os.path.expandvars(str(v))).expanduser().resolve()


# Keys with the path of a program that moved to tools.<id>.path (schema 2).
MOVED_BINARY_KEYS: dict[tuple[str, str], str] = {
    ("compress", "chdman_bin"): "chdman",
    ("compress", "dolphin_bin"): "dolphin-tool",
    ("compress", "maxcso_bin"): "maxcso",
    ("paths", "bin_waifu2x"): "waifu2x",
    ("paths", "bin_realesrgan"): "realesrgan",
}


# Schema 5 (EVS-WO-005): one folder for each type of media, work in place.
RENAMED_V5: dict[tuple[str, ...], str] = {
    ("paths", "output_imgs"): "paths.images",
    ("paths", "input_imgs"): "paths.images_inbox",
    ("paths", "videos_dir"): "paths.videos",
}
REMOVED_V8: dict[tuple[str, ...], str] = {
    ("ports", "rename_plus_folders"): "it never did anything",
}
REMOVED_V7: dict[tuple[str, ...], str] = {
    ("safety", "delete_mode"): (
        "the files that a step replaces always stay in .emupipeline-original"
    ),
    ("compare", "copy_common"): "“Compare folders” only compares",
    ("compare", "output_dir"): "“Compare folders” only compares",
    ("imaging", "normalize", "device"): "there is only one size, 1920x1080",
}

REMOVED_V5: dict[tuple[str, ...], str] = {
    ("paths", "upscale_input"): "the enlargement works in paths.images",
    ("paths", "upscale_output"): (
        "the enlargement writes in place (the original goes to .emupipeline-original)"
    ),
    ("imaging", "apply", "folder"): "the presets work in paths.images",
    ("imaging", "apply", "output_dir"): "the presets write in place",
    ("imaging", "apply", "replace_source"): "the presets always write in place",
    ("imaging", "normalize", "folder"): "the normalization works in paths.images",
    ("imaging", "normalize", "output_dir"): "the normalization writes in place",
    ("imaging", "triage", "folder"): "the triage reads paths.images",
    ("webp", "delete_original"): "the original always stays in .emupipeline-original",
    ("videos", "delete_original"): "the original always stays in .emupipeline-original",
}


def _dig(data: Any, keys: tuple[str, ...]) -> Any:
    """The dictionary that holds the last key of `keys`, or None."""
    for key in keys[:-1]:
        data = data.get(key) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else None


def _refuse_old_keys(data: Any) -> Any:
    for keys, new in RENAMED_V5.items():
        holder = _dig(data, keys)
        if holder is not None and keys[-1] in holder:
            raise ValueError(f"{'.'.join(keys)} does not exist now; use {new}")
    for removed in (REMOVED_V5, REMOVED_V7, REMOVED_V8):
        for keys, why in removed.items():
            holder = _dig(data, keys)
            if holder is not None and keys[-1] in holder:
                raise ValueError(f"{'.'.join(keys)} does not exist now: {why}")
    return data


def _refuse_moved(data: Any, section: str) -> Any:
    if isinstance(data, dict):
        for (sec, key), tool in MOVED_BINARY_KEYS.items():
            if sec == section and key in data:
                raise ValueError(f"{section}.{key} does not exist now; use tools.{tool}.path")
    return data


# ===========================================================================
# SCHEMAS PYDANTIC
# ===========================================================================
ExpandedPath = Annotated[Path, BeforeValidator(_refuse_blank), AfterValidator(_expand_path)]
CrfValue = Annotated[int, Field(ge=0, le=51)]
FuzzyThresh = Annotated[float, Field(ge=0.0, le=1.0)]
Quality = Annotated[int, Field(ge=1, le=100)]
ThreadCount = Annotated[int, Field(ge=1, le=64)]
Minutes = Annotated[int, Field(ge=0)]  # time limit; 0 = no limit (core.limits)


class Section(BaseModel):
    """Base of the sections: the text below each field is its description on the screen (WO-006)."""

    # extra="forbid": a key with a typing error is refused, not ignored without a message. The free
    # maps (presets, tools, steps, aliases…) are a dict, not a section: they accept any key.
    model_config = ConfigDict(use_attribute_docstrings=True, extra="forbid")


def default_threads() -> int:
    """One file for each core, up to 8: each ImageMagick can use 1 GB (imaging.limits.memory)."""
    return min(8, os.cpu_count() or 4)


class GlobalConfig(Section):
    """General: base folder, log, and the number of tasks at the same time."""

    base_dir: ExpandedPath = Field(default=Path("~/emupipeline"))
    """Root folder. The relative paths of the section Folders start here."""
    logging_level: str = Field(default="INFO", pattern="^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$")
    """Detail of the log: DEBUG, INFO, WARNING, ERROR, or CRITICAL."""
    threads: ThreadCount = Field(default_factory=default_threads)
    """Files to process at the same time. Empty: one for each CPU core, up to 8."""
    structured_logging: bool = False
    """Log in JSON (for ELK/Grafana), not in text."""


class PathsConfig(Section):
    """Folders and files. Pictures and videos change in place. The old file stays in
    .emupipeline-original/ in the same folder."""

    @model_validator(mode="before")
    @classmethod
    def _moved_binary_keys(cls, data: Any) -> Any:
        return _refuse_moved(data, "paths")

    dat_file: ExpandedPath = Field(
        default=Path("dats/arcade.dat"), json_schema_extra={"kind": "file"}
    )
    """Master DAT in the ClrMame Pro XML format (FinalBurn Neo, MAME…)."""
    catver_ini: ExpandedPath | None = Field(default=None, json_schema_extra={"kind": "file"})
    """catver.ini with the categories (optional; it adds data to gamelist.xml)."""
    input_roms: ExpandedPath = Path("roms")
    """Your ROMs as they are (input of IGIR)."""
    output_roms: ExpandedPath = Path("output/roms")
    """Where IGIR writes the organized ROMs. In ES-DE: the folder of the system (ROMs/arcade)."""
    images: ExpandedPath = Path("media")
    """Library of pictures: the folder downloaded_media of ES-DE."""
    images_inbox: ExpandedPath | None = None
    """Inbox: loose pictures that “Organize pictures” puts into the library.
    Empty: that step does not run."""
    videos: ExpandedPath | None = None
    """Folder of the videos (it can be out of the base folder)."""
    output_xml: ExpandedPath = Field(
        default=Path("output/gamelist.xml"), json_schema_extra={"kind": "file"}
    )
    """List of games (gamelist.xml). In ES-DE: ~/ES-DE/gamelists/<system>/gamelist.xml. Close ES-DE
    first, because it reads the new list only when it starts. It ignores a list in the ROM folder."""
    output_dats: ExpandedPath = Path("output/dats")
    """Where to write the generated DATs (one for each driver)."""
    output_reports: ExpandedPath = Path("output/reports")
    """Reports (CSV for each file, audit, triage)."""
    output_logs: ExpandedPath = Path("output/logs")
    """Log files."""
    catalog_db: ExpandedPath | None = Field(default=None, json_schema_extra={"kind": "file"})
    """Database of the ROM catalog (emupipeline catalog). Empty: <base>/output/catalog.db."""
    dats_dir: ExpandedPath | None = None
    """Where to keep the downloaded DATs (emupipeline dats). Empty: <base>/dats."""


class RomsConfig(Section):
    """ROMs: split the DAT and organize with IGIR."""

    enable_igir: bool = True
    """Run IGIR in “Organize ROMs”."""
    split_by_driver: bool = True
    """One DAT for each driver (cps1.dat, neogeo.dat…). Off: one DAT with all the games."""
    combined_filename: str = "FBNeo_Optimized.dat"
    """Name of the single DAT (when there is not one for each driver)."""
    organize_subfolders: bool = False
    """One subfolder for each driver: output/roms/cps1/sf2.zip. Off: all the files in one folder,
    as EmuDeck expects."""
    merge_mode: str = Field(default="nonmerged", pattern="^(nonmerged|split|merged)$")
    """nonmerged: each ZIP is complete (recommended for EmuDeck); split: the clones point to the
    parent; merged: clones and parent in the same ZIP."""
    filter_regions: str = "WORLD,USA"
    """Without the main game, which clone stays: the sequence of the regions (example:
    WORLD,BRA,USA,EUR,JPN). Only with exclude_clones on. Two covers of one game use the same sequence."""
    threads_io: int = Field(default=4, ge=1, le=16)
    """Reads and writes of IGIR at the same time (2–4 on a hard disk, up to 8 on an NVMe SSD)."""
    generate_bios_file: bool = False
    """Write the BIOS files to a separate DAT. Off: they go into the DAT of the driver. They are
    always copied."""
    bios_filename: str = "00_BIOS_Global.dat"
    """Name of the BIOS DAT."""
    exclude_clones: bool = True
    """One game for each family: do not copy the clone of a game that you have. Without the main game,
    the best clone stays. Off: copy all of them."""
    igir_timeout_min: Minutes = 120
    """Maximum minutes for IGIR. After this time, it is stopped. 0: no limit."""
    blacklist: list[str] = Field(default_factory=list)
    """Words in the title that remove a game: mahjong, quiz… The start of a word is sufficient, and
    uppercase is not important: hack removes "Hacks", not "Shackled"."""

    @field_validator("filter_regions")
    @classmethod
    def _regions(cls, v: str) -> str:
        # The list goes to igir: nothing that looks like an option ("--output") passes.
        codes = [c.strip().upper() for c in v.split(",") if c.strip()]
        if not codes or not all(_REGION.fullmatch(c) for c in codes):
            raise ValueError(
                "regions with a comma between them, each with 2 to 5 letters (example: "
                "WORLD,USA,EUR,JPN)"
            )
        return ",".join(codes)


class ImagesConfig(Section):
    """Organize pictures: from the inbox to the library."""

    organization_mode: str = Field(default="es-de", pattern="^(es-de|subfolders|flat)$")
    """es-de: where ES-DE looks (Pictures/arcade/covers), with the same name and subfolder as
    the ROM; subfolders: one folder for each driver (cps1/sf2.png); flat: all in one folder."""
    media_folder: str = "arcade/covers"
    """With es-de: the folder of the system and the type of picture, in Pictures. The system has the
    name of the ROM folder (arcade, fbneo, mame, neogeo…). The type is covers, screenshots,
    marquees, titlescreens…"""
    mode: str = Field(default="symlink", pattern="^(symlink|copy)$")
    """symlink: a link (it uses no disk space); copy: a copy (for external disks)."""
    overwrite: bool = False
    """Replace a file that exists at the destination."""
    fuzzy_threshold: FuzzyThresh = 0.80
    """Minimum similarity of the name for a close match (0 to 1; 0.8 is a good value)."""
    valid_extensions: list[str] = Field(default=[".png", ".jpg", ".jpeg", ".gif", ".webp"])
    """Picture extensions that the step reads."""
    fuzzy_action: str = Field(default="place", pattern="^(place|report_only)$")
    """place: put the close matches in the library (an exact match always wins, and a close match never
    replaces a file that EmuPipeline did not put there); report_only: only report them."""

    @field_validator("media_folder")
    @classmethod
    def _relative_folder(cls, v: str) -> str:
        """Only folders in `paths.images`, and no hidden ones (the steps do not read them)."""
        if any(not part.strip() or part.startswith(".") for part in v.split("/")):
            raise ValueError("use system/type, for example arcade/covers (without / at the start)")
        return v

    @field_validator("valid_extensions")
    @classmethod
    def normalize_extensions(cls, v: list[str]) -> list[str]:
        return [e if e.startswith(".") else f".{e}" for e in v]


class WebpConfig(Section):
    """Convert to WebP. The PNG/JPG goes to .emupipeline-original."""

    quality: Quality = 85
    """Quality (1–100). 85: looks the same as the PNG, with approximately 70% less disk space."""
    source_extensions: list[str] = Field(default=[".png", ".jpg", ".jpeg", ".bmp"])
    """Extensions to convert."""


class VideosConfig(Section):
    """Optimize videos. The original goes to .emupipeline-original after the check."""

    codec: str = Field(default="libx265", pattern="^(libx265|libx264)$")
    """libx265: H.265, approximately half of the size; libx264: H.264, operates on all players."""
    crf: CrfValue = 28
    """Quality and size: 18 is excellent, 23 is the ffmpeg default, 28 is good for retro videos, 51 is
    the worst."""
    preset: str = Field(
        default="fast",
        pattern="^(ultrafast|superfast|veryfast|faster|fast|medium|slow|slower|veryslow)$",
    )
    """Speed and efficiency: a slower preset makes a smaller file."""
    smart_skip: bool = True
    """Skip the videos that are already in the selected codec (for H.265, also AV1, which is better)."""
    extensions: list[str] = Field(default=[".mp4", ".avi", ".mkv", ".mov", ".webm"])
    """Video extensions to read."""
    timeout_min: Minutes = 60
    """Minutes for each video. After this time, ffmpeg is stopped and the original stays. 0: no limit."""


_OLD_UPSCALE_KEYS = ("engine", "workers", "noise", "recursive", "post_process", "unsharp")


class UpscaleConfig(Section):
    """Enlarge pictures with upscayl-bin (Real-ESRGAN on the GPU, with Vulkan)."""

    @model_validator(mode="before")
    @classmethod
    def _old_keys(cls, data: Any) -> Any:
        if isinstance(data, dict):
            old = [k for k in _OLD_UPSCALE_KEYS if k in data]
            if old:
                raise ValueError(
                    f"upscale.{', upscale.'.join(old)} does not exist now: there is one "
                    "upscaler (upscayl-bin; the model is in upscale.model) and the sharpness "
                    "is a preset (upscale.post_preset) (EVS-WO-003)"
                )
        return data

    model: str = Field(default="realesrgan-x4plus", pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    """Model: realesrgan-x4plus (covers, photos), realesrgan-x4plus-anime (2D art),
    realesr-animevideov3-x2/-x3/-x4 (fast, simple art)."""
    models_dir: ExpandedPath | None = None
    """Folder with your NCNN models (<model>.param and .bin). Empty: the installed models."""
    scale: int = Field(default=2, ge=2, le=4)
    """Scale of the output: 2, 3, or 4."""
    output_format: str = Field(default="webp", pattern="^(png|jpg|webp)$")
    """Format of the enlarged picture."""
    tile: int = 0
    """Tile size: 0 is automatic; a smaller size (example: 128) uses less GPU memory."""
    gpu_id: str = Field(default="auto", pattern=r"^(auto|\d+(,\d+)*)$")
    """GPU: auto or its number (0, 1…)."""
    threads: str = Field(default="1:2:2", pattern=r"^\d+:\d+(,\d+)*:\d+$")
    """Threads for load:process:write (emupipeline upscale-bench measures them)."""
    parallel: int = Field(default=1, ge=1, le=4)
    """Pictures at the same time (one GPU operates better with 1)."""
    post_preset: str | None = None
    """Preset to apply after the enlargement. Empty: none (the neural network already gives sharp lines;
    more sharpness makes halos)."""
    max_long_side: int = Field(default=3840, ge=0)
    """Do not enlarge a picture with its longest side above this value, in pixels (3840 = 4K).
    0: no limit."""
    route: bool = True
    """Measure each picture first: pixel art uses the nearest neighbor method (the neural network
    blurs sprites). Off: the neural network for all pictures."""
    timeout_min: Minutes = 30
    """Minutes for each picture. After this time, upscayl-bin is stopped. 0: no limit."""

    @field_validator("tile")
    @classmethod
    def _tile(cls, v: int) -> int:
        if v != 0 and v < 32:
            raise ValueError("tile must be 0 (automatic) or 32 or more")
        return v


class CompareConfig(Section):
    """Compare two folders of ROMs."""

    source_a: str = Field(default="", json_schema_extra={"format": "path"})
    """First folder."""
    source_b: str = Field(default="", json_schema_extra={"format": "path"})
    """Second folder."""


class CompressConfig(Section):
    """Compress disc games: CHD, RVZ, CSO/ZSO."""

    @model_validator(mode="before")
    @classmethod
    def _moved_binary_keys(cls, data: Any) -> Any:
        return _refuse_moved(data, "compress")

    delete_original: bool = False
    """Move the original to .emupipeline-original after the compressed file passes the check."""
    output_dir: str = Field(default="", json_schema_extra={"format": "path"})
    """Empty: write next to the original. If not, this folder."""
    rvz_compression: str = Field(
        default="zstd",
        pattern="^(zstd|bzip2|lzma|lzma2|none)$",
    )
    """Compression of the RVZ (GameCube/Wii)."""
    rvz_level: int = Field(default=5, ge=1, le=9)
    """Compression level of the RVZ (1–9)."""
    psp_format: str = Field(default="cso", pattern="^(cso|zso|chd)$")
    """Format of the PSP games. ES-DE lists .cso and .chd in the folder psp, but not .zso. chd: faster
    to make and to read than cso, with the same size; it needs a recent PPSSPP (1.17)."""
    dvd_codec: str = Field(default="zstd", pattern="^(zstd|chdman)$")
    """Compression of the DVD CHD (PS2 ISO, and PSP ISO in chd). zstd: approximately 4 times faster to
    make and to read, approximately 2% larger; it needs PCSX2 2.0. chdman: its default, for old
    emulators."""
    verify_level: str = Field(default="basic", pattern="^(basic|full)$")
    """basic: CHD/RVZ with their tool, CSO/ZSO by the header; full: CSO/ZSO are also decompressed and
    compared with the source (slow). With delete_original, the check of CSO/ZSO is always full:
    the ISO moves only after it."""
    timeout_min: Minutes = 60
    """Minutes for each game, to compress and to check. After this time, the tool is stopped and the
    original stays. 0: no limit."""


class CatalogConfig(Section):
    """Catalog of the ROMs on all the devices (emupipeline catalog)."""

    full_hash_max_mb: int = Field(default=1024, ge=0)
    """Above this size (MB), only the quick fingerprint (it finds copies, but does not agree with a
    DAT). 0: only the quick one for all files."""
    system_aliases: dict[str, str] = Field(default_factory=dict)
    """Name of your folder → system (example: "PS1 games": psx). EmuPipeline knows the ES-DE names
    already."""
    ignore_dirs: list[str] = Field(default_factory=list)
    """Folders to skip, more than the default ones (media, saves…). Accepts * and ? (example:
    "Hacks*"). "!titles" does the opposite: it reads a folder of the default list."""
    ignore_extensions: list[str] = Field(default_factory=list)
    """Extensions to skip, more than the default ones. "!ogg" does the opposite: it reads an extension
    of the default list."""
    ignore_files: list[str] = Field(default_factory=list)
    """File names to skip, with * and ? (example: "*(Beta)*", "*[BIOS]*"). Square brackets are text, not
    wildcards. Uppercase is not important."""

    @field_validator("ignore_extensions")
    @classmethod
    def normalize_extensions(cls, v: list[str]) -> list[str]:
        """ ".bak" and "bak" are the same; "!ogg" becomes "!.ogg"."""
        out = []
        for ext in v:
            sign, name = ("!", ext[1:]) if ext.startswith("!") else ("", ext)
            out.append(f"{sign}{name if name.startswith('.') else f'.{name}'}".lower())
        return out


class BreakerOverride(Section):
    """safety.breaker.steps.<id>: the breaker of one step; empty = the general value."""

    enabled: bool | None = None
    """Set the breaker of this step to on."""
    max_consecutive_errors: int | None = Field(default=None, ge=1)
    """Errors in sequence that stop the batch."""
    max_error_ratio: float | None = Field(default=None, gt=0.0, le=1.0)
    """Ratio of errors that stops the batch."""
    min_errors: int | None = Field(default=None, ge=1)
    """Minimum number of errors before the ratio applies."""


class BreakerConfig(Section):
    """Breaker: stops the batch when all files fail (missing codec, incorrect program…)."""

    enabled: bool = True
    """Set the breaker to on."""
    max_consecutive_errors: int = Field(default=10, ge=1)
    """Errors in sequence that stop the batch."""
    max_error_ratio: float = Field(default=0.20, gt=0.0, le=1.0)
    """Ratio of errors in the tried files that stops the batch…"""
    min_errors: int = Field(default=3, ge=1)
    """…if there are this number of errors or more."""
    steps: dict[str, BreakerOverride] = Field(default_factory=dict)
    """Values for each step, by ID: {"optimize_videos": {"max_consecutive_errors": 5}}. Only the
    keys above; the other values come from the general breaker."""

    @field_validator("steps")
    @classmethod
    def _known_steps(cls, v: dict[str, BreakerOverride]) -> dict[str, BreakerOverride]:
        if not v:
            return v
        # Imported here: the register imports the steps, which import the config.
        from emupipeline.core.registry import get_all_steps

        known = sorted(get_all_steps())
        unknown = sorted(set(v) - set(known))
        if unknown:
            raise ValueError(f"unknown step: {', '.join(unknown)}. Known steps: {', '.join(known)}")
        return v


class SafetyConfig(Section):
    """When a step stops itself. The files that it replaces always stay in .emupipeline-original."""

    breaker: BreakerConfig = Field(default_factory=BreakerConfig)
    """Breaker."""


class PortsConfig(Section):
    """Ports: makes .desktop launchers."""

    source_dir: ExpandedPath = Field(default=Path("~/Emulation/ports"))
    """Folder with one folder for each port."""
    output_dir: ExpandedPath = Field(default=Path("~/Emulation/tools/ports_launchers"))
    """Where to write the .desktop files (not the folder of the games). For ES-DE to show them: the
    folder ports of the ROMs."""
    windows_runner: str = "wine"
    """Program for Windows games (wine, umu-run, or the path of a WineGE).
    Proton alone does not open an .exe: use umu-run."""
    enable_gamemode: bool = False
    """Run with gamemoderun, also in Wine (needs GameMode)."""
    enable_mangohud: bool = False
    """Run with mangohud, also in Wine (needs MangoHud)."""
    windows_extensions: list[str] = Field(default=[".exe"])
    """Extensions of Windows programs."""
    windows_environment: dict[str, str] = Field(default_factory=dict)
    """Environment variables of the Windows games (example: {"ESYNC": "1"})."""


_SIZE = r"^\d+(\.\d+)?(B|KiB|MiB|GiB|TiB|KP|MP|GP)?$"


class ScanConfig(Section):
    """How the steps read the folders."""

    model_config = {"extra": "forbid"}
    recursive: bool = True
    """Read the subfolders. Off: only the files of the folder."""
    max_depth: int | None = Field(default=None, ge=0)
    """Levels of subfolders (0 = only the folder). Empty: no limit. For ES-DE
    (downloaded_media/<system>/<type>), 2 is sufficient."""


class ImagingLimits(Section):
    """Limits for each call of ImageMagick (a defective picture does not block the computer)."""

    memory: str = Field(default="1GiB", pattern=_SIZE)
    """Memory."""
    map: str = Field(default="2GiB", pattern=_SIZE)
    """Mapped memory."""
    disk: str = Field(default="4GiB", pattern=_SIZE)
    """Temporary disk."""
    time: int = Field(default=300, ge=0)
    """Seconds for each call. 0: no limit."""
    width: int = Field(default=32000, ge=1)
    """Maximum width (pixels)."""
    height: int = Field(default=32000, ge=1)
    """Maximum height (pixels)."""
    area: str = Field(default="256MP", pattern=_SIZE)
    """Maximum area (example: 256MP)."""


class TriageConfig(Section):
    """Triage: only reports, it never changes a picture. The defaults are measured."""

    min_long_side: int = Field(default=640, ge=1)
    """Longest side below this value: "small" (only in the report; the upscale limit is different)."""
    blank_stddev: float = Field(default=0.02, ge=0)
    """Variation below this value: "blank"."""
    blur_detail: float = Field(default=0.45, ge=0, le=1)
    """Fine detail ÷ medium detail below this value: "blurry" (a sharp cover has 0.55 or more)."""
    pixel_art_max_colors: int = Field(default=256, ge=2, le=4096)
    """Pixel art has this number of colors or less (and hard lines, without intermediate tones)."""
    dhash_distance: int = Field(default=6, ge=0, le=64)
    """Duplicates: pictures up to this distance (of 64) are examined; then their pixels are compared."""


class ApplyConfig(Section):
    """Apply a preset to all the pictures of the library, in place."""

    preset: str = "sharpen_light"
    """Preset to apply (a built-in preset or one of yours)."""
    folders: list[str] = Field(default_factory=list)
    """Only in these media folders (example: marquees, covers). Empty: all the pictures."""


class NormalizeConfig(Section):
    """Normalize for ES-DE: covers, logos, and screenshots in the size of the screen (1920x1080)."""

    model_config = {"extra": "forbid"}
    profiles: dict[str, str] = Field(
        default_factory=lambda: {
            # Picture folders of ES-DE (docs/DECISIONS.md D16). miximages is not in the list: ES-DE
            # makes them (Offline generator).
            "covers": "normalize_cover",
            "backcovers": "normalize_cover",
            "3dboxes": "normalize_cover",
            "physicalmedia": "normalize_cover",
            "marquees": "normalize_logo",
            "screenshots": "normalize_screen",
            "titlescreens": "normalize_screen",
        }
    )
    """Media folder → preset. Folders that are not in the map do not change. miximages is not in it
    (ES-DE makes them)."""


class ImagingConfig(Section):
    """ImageMagick, the only picture engine."""

    limits: ImagingLimits = Field(default_factory=ImagingLimits)
    """Limits for each call."""
    triage: TriageConfig = Field(default_factory=TriageConfig)
    """Triage."""
    presets: dict[str, list[str | dict[str, dict[str, Any]]]] = Field(default_factory=dict)
    """Your presets, more than the built-in ones (docs/steps-images.md). Example: {"my_cover":
    [{"unsharp": {"sigma": 0.8}}, "strip"]}."""
    apply: ApplyConfig = Field(default_factory=ApplyConfig)
    """Apply a preset."""
    normalize: NormalizeConfig = Field(default_factory=NormalizeConfig)
    """Normalize."""

    @field_validator("presets")
    @classmethod
    def _valid_presets(cls, v: dict[str, Any]) -> dict[str, Any]:
        from emupipeline.core.presets import parse

        for name, spec in v.items():
            if not re.fullmatch(r"[a-z0-9_]+", name):
                raise ValueError(f"preset name {name!r}: use lowercase letters, numbers, and _")
            try:
                parse(spec)
            except ValueError as exc:
                raise ValueError(f"preset {name}: {exc}") from None
        return v

    @model_validator(mode="after")
    def _known_apply_preset(self) -> ImagingConfig:
        from emupipeline.core.presets import BUILTIN

        if self.apply.preset not in {*BUILTIN, *self.presets}:
            known = ", ".join(sorted({*BUILTIN, *self.presets}))
            raise ValueError(f"imaging.apply.preset {self.apply.preset!r} does not exist ({known})")
        names = {*BUILTIN, *self.presets}
        for folder, preset in self.normalize.profiles.items():
            if preset not in names:
                raise ValueError(
                    f"imaging.normalize.profiles.{folder}: the preset {preset!r} does not exist"
                )
        return self


class ToolOverride(Section):
    """tools.<id>: where the program is, when it is not the one that EmuPipeline installed."""

    model_config = {"extra": "forbid"}
    path: str
    """Full path (/opt/x/chdman, ~/bin/chdman) or a different name in the PATH (chdman-mame).
    If it does not exist, the step stops (it does not look for a different one)."""


class ConfigSchema(Section):
    """The full configuration (it is in the database; the screen is made from here)."""

    global_: GlobalConfig = Field(alias="global", default_factory=GlobalConfig)
    """General."""
    paths: PathsConfig = Field(default_factory=PathsConfig)
    """Folders."""
    scan: ScanConfig = Field(default_factory=ScanConfig)
    """How to read the folders."""
    roms: RomsConfig = Field(default_factory=RomsConfig)
    """ROMs: split the DAT and IGIR."""
    images: ImagesConfig = Field(default_factory=ImagesConfig)
    """Organize pictures."""
    webp: WebpConfig = Field(default_factory=WebpConfig)
    """WebP."""
    upscale: UpscaleConfig = Field(default_factory=UpscaleConfig)
    """Upscale."""
    videos: VideosConfig = Field(default_factory=VideosConfig)
    """Videos."""
    imaging: ImagingConfig = Field(default_factory=ImagingConfig)
    """Pictures (ImageMagick): presets, triage, normalize."""
    compare: CompareConfig = Field(default_factory=CompareConfig)
    """Compare."""
    ports: PortsConfig = Field(default_factory=PortsConfig)
    """Ports."""
    compress: CompressConfig = Field(default_factory=CompressConfig)
    """Compress."""
    catalog: CatalogConfig = Field(default_factory=CatalogConfig)
    """Catalog."""
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    """Safety."""
    tools: dict[str, ToolOverride] = Field(default_factory=dict)
    """Programs. Where each one is, only if it is not the one from emupipeline tools install
    (example: {"chdman": {"path": "/opt/mame/chdman"}}). With no value: installed by
    EmuPipeline → /opt → PATH."""
    model_config = {"populate_by_name": True}

    @model_validator(mode="before")
    @classmethod
    def _v4_keys(cls, data: Any) -> Any:
        return _refuse_old_keys(data)

    @model_validator(mode="after")
    def _known_post_preset(self) -> ConfigSchema:
        from emupipeline.core.presets import BUILTIN

        name = self.upscale.post_preset
        if name is not None and name not in {*BUILTIN, *self.imaging.presets}:
            raise ValueError(f"upscale.post_preset {name!r} does not exist")
        return self

    @field_validator("tools")
    @classmethod
    def _known_tools(cls, v: dict[str, ToolOverride]) -> dict[str, ToolOverride]:
        from emupipeline.tools.manifest import TOOLS

        known = sorted(t.id for t in TOOLS)
        unknown = sorted(set(v) - set(known))
        if unknown:
            raise ValueError(f"unknown tool: {', '.join(unknown)}. Known tools: {', '.join(known)}")
        return v


class FieldError:
    """A refused field: its location, its value, and the reason (the panel shows it next to the field)."""

    __slots__ = ("field", "message", "value")

    def __init__(self, field: str, value: Any, message: str) -> None:
        self.field = field
        self.value = value
        self.message = message

    def as_dict(self) -> dict[str, Any]:
        """For JSON (panel, `config set --json`)."""
        return {"field": self.field, "value": _plain(self.value), "message": self.message}


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return str(value)


class ConfigError(SystemExit):
    """
    The configuration was refused. It is a SystemExit (the terminal shows the message and stops)
    and it has the fields (`errors`) for a program that shows them one by one.
    """

    def __init__(self, origin: str, errors: list[FieldError]) -> None:
        self.origin = origin
        self.errors = errors
        lines = [f"\n❌  CONFIGURATION ERROR in {origin}\n"]
        for err in errors:
            lines.append(f"  Field : {err.field}")
            lines.append(f"  Value : {err.value!r}")
            lines.append(f"  Error : {err.message}\n")
        super().__init__("\n".join(lines))


_CHOICES = re.compile(r"^\^\(([\w|-]+)\)\$$")

# Type of a pydantic error → message in plain words (the others keep the one of pydantic).
_PLAIN: dict[str, str] = {
    "missing": "this field is necessary",
    "int_parsing": "must be an integer",
    "int_type": "must be an integer",
    "int_from_float": "must be an integer",
    "float_parsing": "must be a number",
    "float_type": "must be a number",
    "bool_parsing": "must be true or false",
    "bool_type": "must be true or false",
    "string_type": "must be text",
    "list_type": "must be a list",
    "dict_type": "must be a dictionary",
    "model_type": "must be a dictionary",
}
_BOUNDS: dict[str, str] = {
    "less_than_equal": "must be {le} or less",
    "less_than": "must be less than {lt}",
    "greater_than_equal": "must be {ge} or more",
    "greater_than": "must be more than {gt}",
}


def _section_of(loc: tuple[Any, ...]) -> type[BaseModel] | None:
    """The section (class) that contains the key `loc[-1]`, or None if the path has no sections."""
    model: type[BaseModel] = ConfigSchema
    for part in loc[:-1]:
        found = next(
            (f.annotation for name, f in model.model_fields.items() if part in (name, f.alias)),
            None,
        )
        args = [a for a in getattr(found, "__args__", ()) if a is not type(None)]
        found = args[0] if args else found
        if not (isinstance(found, type) and issubclass(found, BaseModel)):
            return None
        model = found
    return model


def _unknown_key(loc: tuple[Any, ...]) -> str:
    """ "unknown key", with "is it …?" when there is a similar name."""
    section = _section_of(loc)
    if section is None:
        return "unknown key"
    names = {f.alias or name: name for name, f in section.model_fields.items()}
    close = difflib.get_close_matches(str(loc[-1]), list(names), n=1, cutoff=0.6)
    if not close:
        return "unknown key"
    return f"unknown key; is it {'.'.join([*map(str, loc[:-1]), close[0]])}?"


def _choice_message(kind: str, ctx: dict[str, Any]) -> str | None:
    """ "use one of these: …" for a closed pattern or a literal; None in the other cases."""
    if kind == "literal_error":
        expected = str(ctx.get("expected", "")).replace("'", "").replace(" or ", ", ")
        return f"use one of these: {expected}"
    if kind == "string_pattern_mismatch":
        found = _CHOICES.match(str(ctx.get("pattern", "")))
        if found:
            return "use one of these: " + ", ".join(found.group(1).split("|"))
        return f"this format is not accepted (the correct format is {ctx.get('pattern')})"
    return None


def _message(err: Any) -> str:
    """The message for a pydantic error, in plain words."""
    kind = err["type"]
    ctx = err.get("ctx") or {}
    if kind == "extra_forbidden":
        return _unknown_key(tuple(err["loc"]))
    if kind in _BOUNDS:
        return _BOUNDS[kind].format(**ctx)
    return (
        _PLAIN.get(kind)
        or _choice_message(kind, ctx)
        or str(err["msg"]).removeprefix("Value error, ")
    )


def load_and_validate(origin: str, raw: dict[str, Any]) -> ConfigSchema:
    """Validate; refuse with `ConfigError` (one `FieldError` for each field)."""
    try:
        return ConfigSchema.model_validate(raw)
    except ValidationError as exc:
        errors = [
            FieldError(
                ".".join(str(x) for x in err["loc"]) or "(config)",
                err.get("input", "(not given)"),
                _message(err),
            )
            for err in exc.errors()
        ]
        raise ConfigError(origin, errors) from None
