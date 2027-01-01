"""
Manifesto das ferramentas externas do EmuPipeline.

Cada ferramenta diz:
  - quais executáveis fornece e com que nomes pode estar no PATH;
  - como ler a versão;
  - quais steps a usam (e se o step não roda sem ela);
  - de onde baixar a versão mais nova (se houver binário portátil);
  - o nome do pacote em cada família de distro, para quem prefere o sistema;
  - pastas de instalações manuais conhecidas (ex.: scripts que instalam em /opt/<ferramenta>).

Só HTTPS e fontes declaradas aqui. Nada vem de entrada do usuário.
"""

from __future__ import annotations

import platform
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Binary:
    """Um executável fornecido por uma ferramenta."""

    name: str  # nome do link em bin/ e nome procurado no PATH
    aliases: tuple[str, ...] = ()  # outros nomes aceitos no PATH (ex.: DolphinTool)


@dataclass(frozen=True, slots=True)
class Source:
    """
    De onde baixar a ferramenta.

    kind:
      github     — releases de um repositório; `asset` é regex do nome do arquivo
      npm        — pacote do registro npm (binário pronto dentro do .tgz)
    format:
      tar | zip | appimage | npm
    """

    kind: str
    location: str  # "dono/repo", nome do pacote npm, ou URL da página
    asset: str = ""  # regex; o grupo nomeado "version" (se houver) dá a versão
    format: str = "tar"
    checksums_asset: str | None = None  # arquivo "sha256  nome" publicado na release
    fallback_url: str | None = None  # URL fixa usada se a API não responder
    fallback_version: str = "latest"


@dataclass(frozen=True, slots=True)
class Pin:
    """
    Versão testada de uma ferramenta, com o SHA-256 do arquivo (WO-001 T9, D4).

    `emupipeline tools install` usa esta versão por padrão; `--latest` busca a
    mais nova. Os hashes foram calculados dos arquivos baixados (ver PINNED_AT).
    """

    version: str
    url: str
    filename: str
    sha256: str


@dataclass(frozen=True)
class DataPack:
    """
    Dados que a ferramenta precisa (ex.: modelos do upscaler), sempre fixados.

    Baixado com SHA-256 conferido; do arquivo, só a pasta `member` (em qualquer
    profundidade) vai para `<versão>/<dest>`. Sem checksum não existe pacote.
    """

    url: str
    filename: str
    sha256: str
    member: str  # nome da pasta dentro do arquivo
    dest: str  # pasta dentro da versão instalada


# Quando os hashes abaixo foram conferidos (download + sha256sum).
PINNED_AT = "2026-12-04"


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """Uma ferramenta externa."""

    id: str
    label: str
    description: str
    binaries: tuple[Binary, ...]
    used_by: tuple[str, ...] = ()  # IDs de steps (ou "catalog")
    needed_by: tuple[str, ...] = ()  # steps que não funcionam sem ela
    version_args: tuple[str, ...] = ("--version",)
    version_regex: str = r"(\d+(?:\.\d+)+)"
    min_version: str | None = None
    source: Source | None = None
    packages: dict[str, str] = field(default_factory=dict)  # família → comando
    legacy_paths: tuple[str, ...] = ()  # instalações manuais conhecidas
    slim: bool = False  # instala só os executáveis (e a licença), não o pacote inteiro
    pinned: Pin | None = None  # versão testada (só x86_64; em outra arquitetura: None)
    data: tuple[DataPack, ...] = ()  # dados fixados instalados junto (ex.: modelos)
    notes: str = ""

    @property
    def installable(self) -> bool:
        """True se o EmuPipeline sabe baixar esta ferramenta."""
        return self.source is not None

    @property
    def primary(self) -> Binary:
        """Executável principal (usado para ler a versão)."""
        return self.binaries[0]


def machine_arch() -> str:
    """'x86_64' ou 'aarch64' (outros valores voltam como o sistema informa)."""
    m = platform.machine().lower()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(m, m)


def _arch_words() -> tuple[str, str, str]:
    """(btbn, npm, 7zip) — como cada projeto chama a arquitetura."""
    if machine_arch() == "aarch64":
        return "linuxarm64", "arm64", "arm64"
    return "linux64", "x64", "x64"


_NPM = "https://registry.npmjs.org/@emmercm"
_GH = "https://github.com"

# Versões testadas para x86_64, com o SHA-256 do arquivo baixado. Sem pin aqui:
# ffmpeg (BtbN só publica builds diários "latest") e igir (nome do arquivo da
# release não conferido). ImageMagick: AppImage com versão nos releases do GitHub
# (a libwebp embutida é a do Ubuntu com a correção do CVE-2023-4863: mesmo .text). Para esses
# vale a versão mais nova, e só se a fonte publicar checksum (D4).
PINS_X64: dict[str, Pin] = {
    "chdman": Pin(
        "0.289.0",
        f"{_NPM}/chdman-linux-x64/-/chdman-linux-x64-0.289.0.tgz",
        "chdman-linux-x64-0.289.0.tgz",
        "aafad6be5d6fe078de3bcba38d9923273c37e193b83bd5c222974d7900ea41ff",
    ),
    # 0.2603.4 a 0.2606.2 caem (SIGSEGV) ao converter para RVZ. Antes de subir a versão:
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


# Modelos do upscaler: a pasta models/ do Real-ESRGAN-ncnn-vulkan 20220424
# (realesrgan-x4plus, realesrgan-x4plus-anime, realesr-animevideov3-x2/x3/x4).
# O binário que vem junto não é usado: o upscaler é o upscayl-bin (D13).
UPSCALE_MODELS = DataPack(
    url=f"{_GH}/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/"
    "realesrgan-ncnn-vulkan-20220424-ubuntu.zip",
    filename="realesrgan-ncnn-vulkan-20220424-ubuntu.zip",
    sha256="e5aa6eb131234b87c0c51f82b89390f5e3e642b7b70f2b9bbe95b6a285a40c96",
    member="models",
    dest="models",
)


def _tools() -> tuple[ToolSpec, ...]:
    """Ferramentas com o pin da arquitetura atual (só x86_64 tem pins)."""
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
            slim=True,  # o pacote traz ffplay, docs e manpages (~500 MB); só usamos 2 programas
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
                # Nomes de arquivo mudam entre versões; aceita qualquer asset Linux da arquitetura.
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
    """Ferramenta pelo ID. Levanta KeyError com a lista de IDs válidos."""
    try:
        return _BY_ID[tool_id]
    except KeyError:
        raise KeyError(f"Unknown tool: {tool_id!r}. Use: {', '.join(_BY_ID)}") from None


def tool_for_binary(binary: str) -> ToolSpec | None:
    """Ferramenta que fornece um executável (pelo nome ou apelido)."""
    for tool in TOOLS:
        for b in tool.binaries:
            if binary == b.name or binary in b.aliases:
                return tool
    return None
