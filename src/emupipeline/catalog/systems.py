"""
Name of a folder → system.

Each device has a different name for the same platform: `psx`, `ps1`, `PS1`, `sony-playstation`. To
compare devices, the catalog keeps one name for each system (the short name of ES-DE/EmuDeck). The
folder names of Batocera and RetroBat (checked in their es_systems) are also recognized.

Rules:
  - The comparison ignores uppercase, spaces, hyphens, periods, and underscores.
  - Folders that are not in the table keep their own normalized name.
  - `catalog.system_aliases` in the configuration adds to the table or replaces its entries.

Arcade sets of different versions (`mame`, `mame2003plus`, `fbneo`) are not joined: a zip of one
version does not operate with the other.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

# system → known folder names (already normalized)
_SYSTEMS: dict[str, tuple[str, ...]] = {
    "nes": ("nes", "famicom", "fc", "nintendoentertainmentsystem"),
    "fds": ("fds", "famicomdisksystem"),
    "snes": ("snes", "sfc", "superfamicom", "supernintendo", "supernes"),
    "n64": ("n64", "nintendo64"),
    "gb": ("gb", "gameboy"),
    "gbc": ("gbc", "gameboycolor"),
    "gba": ("gba", "gameboyadvance"),
    "nds": ("nds", "ds", "nintendods"),
    "n3ds": ("n3ds", "3ds", "nintendo3ds"),
    "gc": ("gc", "gamecube", "ngc", "nintendogamecube"),
    "wii": ("wii", "nintendowii"),
    "wiiu": ("wiiu",),
    "switch": ("switch", "nintendoswitch"),
    "virtualboy": ("virtualboy", "vb"),
    "psx": ("psx", "ps1", "playstation", "playstation1", "sonyplaystation"),
    "ps2": ("ps2", "playstation2", "sonyplaystation2"),
    "ps3": ("ps3", "playstation3"),
    "psp": ("psp", "playstationportable"),
    "psvita": ("psvita", "vita"),
    "megadrive": ("megadrive", "genesis", "md", "segagenesis", "segamegadrive"),
    "mastersystem": ("mastersystem", "sms", "segamastersystem"),
    "gamegear": ("gamegear", "gg", "segagamegear"),
    "sega32x": ("sega32x", "32x"),
    "segacd": ("segacd", "megacd", "segamegacd", "megacdjp"),
    "saturn": ("saturn", "segasaturn", "saturnjp"),
    "dreamcast": ("dreamcast", "dc", "segadreamcast"),
    "sg1000": ("sg1000",),
    "pcengine": ("pcengine", "pce", "tg16", "turbografx16", "turbografx"),
    "pcenginecd": ("pcenginecd", "pcecd", "tgcd", "tg16cd", "turbografxcd", "turbografx16cd"),
    "pcfx": ("pcfx",),
    "neogeo": ("neogeo",),
    "neogeocd": ("neogeocd", "neocd", "neogeocdjp"),
    "ngp": ("ngp", "neogeopocket"),
    "ngpc": ("ngpc", "neogeopocketcolor"),
    "fbneo": ("fbneo", "fba", "finalburn", "finalburnneo", "finalburnalpha"),
    "mame": ("mame",),
    "arcade": ("arcade",),
    "naomi": ("naomi",),
    "atomiswave": ("atomiswave",),
    "3do": ("3do", "panasonic3do"),
    "amigacd32": ("amigacd32", "cd32"),
    "cdi": ("cdi", "philipscdi"),
    "atari2600": ("atari2600", "a2600", "2600"),
    "atari5200": ("atari5200", "a5200"),
    "atari7800": ("atari7800", "a7800"),
    "atarilynx": ("atarilynx", "lynx"),
    "atarijaguar": ("atarijaguar", "jaguar"),
    "wonderswan": ("wonderswan", "ws", "wswan"),  # wswan: Batocera, RetroBat
    "wonderswancolor": ("wonderswancolor", "wsc", "wswanc"),
    "colecovision": ("colecovision", "coleco"),
    "intellivision": ("intellivision", "intv"),
    "msx": ("msx", "msx1"),
    "msx2": ("msx2",),
    "c64": ("c64", "commodore64"),
    "amiga": ("amiga", "amiga500", "amiga1200", "amiga4000"),  # 500/1200/4000: Batocera, RetroBat
    "dos": ("dos", "pc", "msdos"),
    "xbox": ("xbox",),
    "ports": ("ports",),
    "scummvm": ("scummvm",),
    "bios": ("bios",),
}

_ALIASES: dict[str, str] = {alias: sys for sys, names in _SYSTEMS.items() for alias in names}

_STRIP = re.compile(r"[\s\-_.]+")


def readable(name: str) -> str:
    """
    Name of a folder with bytes that are not UTF-8 (surrogateescape, as os.listdir gives) → text:
    cp1252, or latin-1 if a byte does not exist in cp1252. UTF-8 does not change.
    """
    try:
        raw = name.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        return name  # a surrogate that did not come from a byte: it stays as it is
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp1252")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def normalize_key(name: str) -> str:
    """'Sony - PlayStation' → 'sonyplaystation'; 'Pok\\xe9mon Games' (latin-1) → 'pokémongames'."""
    return _STRIP.sub("", readable(name).strip().lower())


def system_for_folder(folder: str, extra_aliases: dict[str, str] | None = None) -> str:
    """
    The one name of the system for a folder.

    Args:
        folder: name of the folder (example: "PS1", "sony-playstation").
        extra_aliases: aliases of the config, with priority over the internal table.
    """
    key = normalize_key(folder)
    if extra_aliases:
        for alias, system in extra_aliases.items():
            if normalize_key(alias) == key:
                return normalize_key(system)
    return _ALIASES.get(key, key)


def known_systems() -> list[str]:
    """All the names of systems of the internal table."""
    return sorted(_SYSTEMS)


def detect_roms_root(path: Path) -> Path:
    """
    Find the folder of ROMs in `path`.

    If `path` is the root of a card or a disk with the structure of EmuDeck/ES-DE, return
    `Emulation/roms` or `roms`. If `path` has folders of known systems, return `path` without a
    change. `bios` does not count: in EmuDeck it is next to `roms`, and the full `Emulation` folder
    became one system.
    """
    if _has_system_folders(path):
        return path
    return roms_folder_inside(path) or path


def roms_folder_inside(path: Path) -> Path | None:
    """`Emulation/roms` or `roms` with system folders in `path`, if it exists."""
    for candidate in (path / "Emulation" / "roms", path / "roms", path / "ROMs"):
        if candidate.is_dir() and _has_system_folders(candidate):
            return candidate
    return None


def _has_system_folders(path: Path) -> bool:
    try:
        return any(
            child.is_dir() and _ALIASES.get(normalize_key(child.name), "bios") != "bios"
            for child in path.iterdir()
        )
    except OSError:
        return False
