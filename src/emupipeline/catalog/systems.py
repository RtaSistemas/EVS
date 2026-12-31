"""
Nome de pasta → sistema.

Cada dispositivo chama a mesma plataforma de um jeito: `psx`, `ps1`, `PS1`,
`sony-playstation`. Para comparar dispositivos, o catálogo guarda um nome
único por sistema (o nome curto do ES-DE/EmuDeck). Os nomes de pasta do Batocera e do RetroBat
(conferidos nos es_systems deles) também são reconhecidos.

Regras:
  - A comparação ignora maiúsculas, espaços, hífens, pontos e sublinhados.
  - Pastas que não estão na tabela ficam com o próprio nome normalizado.
  - `catalog.system_aliases` na configuração completa ou troca a tabela.

Sets de arcade de versões diferentes (`mame`, `mame2003plus`, `fbneo`) não
são juntados: um zip de uma versão não serve para a outra.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

# sistema → nomes de pasta conhecidos (já na forma normalizada)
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


def _readable(name: str) -> str:
    """
    Nome de pasta com bytes que não são UTF-8 (surrogateescape, como o os.listdir dá) →
    texto: cp1252, ou Latin-1 se algum byte não existe no cp1252. UTF-8 não muda.
    """
    try:
        raw = name.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        return name  # surrogate que não veio de um byte: fica como está
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp1252")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def normalize_key(name: str) -> str:
    """'Sony - PlayStation' → 'sonyplaystation'; 'Jogos Pok\\xe9mon' (Latin-1) → 'jogospokémon'."""
    return _STRIP.sub("", _readable(name).strip().lower())


def system_for_folder(folder: str, extra_aliases: dict[str, str] | None = None) -> str:
    """
    Nome único do sistema para uma pasta.

    Args:
        folder: nome da pasta (ex.: "PS1", "sony-playstation").
        extra_aliases: apelidos do config, com prioridade sobre a tabela interna.
    """
    key = normalize_key(folder)
    if extra_aliases:
        for alias, system in extra_aliases.items():
            if normalize_key(alias) == key:
                return normalize_key(system)
    return _ALIASES.get(key, key)


def known_systems() -> list[str]:
    """Todos os nomes de sistema da tabela interna."""
    return sorted(_SYSTEMS)


def detect_roms_root(path: Path) -> Path:
    """
    Acha a pasta de ROMs dentro de `path`.

    Se `path` for a raiz de um cartão ou HD com a estrutura do EmuDeck/ES-DE,
    devolve `Emulation/roms` ou `roms`. Se `path` já tiver pastas de sistemas
    conhecidos, devolve `path` sem mudança. `bios` não conta: no EmuDeck ela fica ao
    lado de `roms`, e a pasta `Emulation` inteira virava um sistema só.
    """
    if _has_system_folders(path):
        return path
    return roms_folder_inside(path) or path


def roms_folder_inside(path: Path) -> Path | None:
    """`Emulation/roms` ou `roms` com pastas de sistemas dentro de `path`, se houver."""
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
