"""
Validação do config.yaml com Pydantic v2 (dependência obrigatória; EVS-WO-003 D13).

Mensagem de erro sempre amigável — sem tracebacks técnicos expostos.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from pydantic.functional_validators import AfterValidator, BeforeValidator


def _refuse_blank(v: Any) -> Any:
    # Path("") é a pasta atual: um campo "vazio" apontaria para onde o comando rodou.
    if isinstance(v, str) and not v.strip():
        raise ValueError("caminho vazio: apague a chave (ou use null) para o valor padrão")
    return v


def _expand_path(v: Any) -> Path:
    return Path(os.path.expandvars(str(v))).expanduser().resolve()


# Chaves de caminho de programa que foram para tools.<id>.path (schema 2).
MOVED_BINARY_KEYS: dict[tuple[str, str], str] = {
    ("compress", "chdman_bin"): "chdman",
    ("compress", "dolphin_bin"): "dolphin-tool",
    ("compress", "maxcso_bin"): "maxcso",
    ("paths", "bin_waifu2x"): "waifu2x",
    ("paths", "bin_realesrgan"): "realesrgan",
}


# Schema 5 (EVS-WO-005): uma pasta por mídia, trabalho no lugar.
RENAMED_V5: dict[tuple[str, ...], str] = {
    ("paths", "output_imgs"): "paths.images",
    ("paths", "input_imgs"): "paths.images_inbox",
    ("paths", "videos_dir"): "paths.videos",
}
REMOVED_V5: dict[tuple[str, ...], str] = {
    ("paths", "upscale_input"): "o upscale trabalha em paths.images",
    ("paths", "upscale_output"): "o upscale grava no lugar (original em .emupipeline-original)",
    ("imaging", "apply", "folder"): "os presets trabalham em paths.images",
    ("imaging", "apply", "output_dir"): "os presets gravam no lugar",
    ("imaging", "apply", "replace_source"): "os presets sempre gravam no lugar",
    ("imaging", "normalize", "folder"): "normalizar trabalha em paths.images",
    ("imaging", "normalize", "output_dir"): "normalizar grava no lugar",
    ("imaging", "triage", "folder"): "a triagem lê paths.images",
    ("webp", "delete_original"): "o original sempre fica em .emupipeline-original",
    ("videos", "delete_original"): "o original sempre fica em .emupipeline-original",
}


def _dig(data: Any, keys: tuple[str, ...]) -> Any:
    """O dicionário que guarda a última chave de `keys`, ou None."""
    for key in keys[:-1]:
        data = data.get(key) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else None


def _refuse_v4_keys(data: Any) -> Any:
    for keys, new in RENAMED_V5.items():
        holder = _dig(data, keys)
        if holder is not None and keys[-1] in holder:
            raise ValueError(f"{'.'.join(keys)} não existe mais; use {new} (EVS-WO-005)")
    for keys, why in REMOVED_V5.items():
        holder = _dig(data, keys)
        if holder is not None and keys[-1] in holder:
            raise ValueError(f"{'.'.join(keys)} não existe mais: {why} (EVS-WO-005)")
    return data


def _refuse_moved(data: Any, section: str) -> Any:
    if isinstance(data, dict):
        for (sec, key), tool in MOVED_BINARY_KEYS.items():
            if sec == section and key in data:
                raise ValueError(
                    f"{section}.{key} não existe mais; use tools.{tool}.path (EVS-WO-003)"
                )
    return data


# ===========================================================================
# SCHEMAS PYDANTIC
# ===========================================================================
ExpandedPath = Annotated[Path, BeforeValidator(_refuse_blank), AfterValidator(_expand_path)]
CrfValue = Annotated[int, Field(ge=0, le=51)]
FuzzyThresh = Annotated[float, Field(ge=0.0, le=1.0)]
Quality = Annotated[int, Field(ge=1, le=100)]
ThreadCount = Annotated[int, Field(ge=1, le=64)]


class GlobalConfig(BaseModel):
    base_dir: ExpandedPath = Field(default=Path("~/emupipeline"))
    logging_level: str = Field(default="INFO", pattern="^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$")
    threads: ThreadCount = 4
    structured_logging: bool = False


class PathsConfig(BaseModel):
    dat_file: ExpandedPath
    catver_ini: ExpandedPath | None = None
    input_roms: ExpandedPath
    output_roms: ExpandedPath
    # Uma pasta por mídia (EVS-WO-005): os steps de imagem e vídeo trabalham no lugar.
    images: ExpandedPath  # a biblioteca de imagens (ex.: downloaded_media do ES-DE)
    images_inbox: ExpandedPath | None = None  # imagens soltas para o step 5 organizar
    videos: ExpandedPath | None = None
    output_xml: ExpandedPath
    output_dats: ExpandedPath
    output_reports: ExpandedPath
    output_logs: ExpandedPath
    catalog_db: ExpandedPath | None = None

    @model_validator(mode="before")
    @classmethod
    def _moved_binary_keys(cls, data: Any) -> Any:
        return _refuse_moved(data, "paths")


class RomsConfig(BaseModel):
    enable_igir: bool = True
    split_by_driver: bool = True
    combined_filename: str = "FBNeo_Optimized.dat"
    organize_subfolders: bool = True
    merge_mode: str = Field(default="nonmerged", pattern="^(nonmerged|split|merged)$")
    filter_regions: str = "WORLD,USA"
    threads_io: int = Field(default=4, ge=1, le=16)
    generate_bios_file: bool = False
    bios_filename: str = "00_BIOS_Global.dat"
    exclude_clones: bool = True
    blacklist: list[str] = Field(default_factory=list)


class ImagesConfig(BaseModel):
    organization_mode: str = Field(default="subfolders", pattern="^(subfolders|flat)$")
    mode: str = Field(default="symlink", pattern="^(symlink|copy)$")
    overwrite: bool = False
    fuzzy_threshold: FuzzyThresh = 0.80
    valid_extensions: list[str] = Field(default=[".png", ".jpg", ".jpeg", ".gif", ".webp"])
    # place: coloca também os matches aproximados; report_only: só relata (auditoria/CSV).
    fuzzy_action: str = Field(default="place", pattern="^(place|report_only)$")

    @field_validator("valid_extensions")
    @classmethod
    def normalize_extensions(cls, v: list[str]) -> list[str]:
        return [e if e.startswith(".") else f".{e}" for e in v]


class WebpConfig(BaseModel):
    quality: Quality = 85
    source_extensions: list[str] = Field(default=[".png", ".jpg", ".jpeg", ".bmp"])


class VideosConfig(BaseModel):
    codec: str = Field(default="libx265", pattern="^(libx265|libx264)$")
    crf: CrfValue = 28
    preset: str = Field(
        default="fast",
        pattern="^(ultrafast|superfast|veryfast|faster|fast|medium|slow|slower|veryslow)$",
    )
    smart_skip: bool = True
    extensions: list[str] = Field(default=[".mp4", ".avi", ".mkv", ".mov", ".webm"])


_OLD_UPSCALE_KEYS = ("engine", "workers", "noise", "recursive", "post_process", "unsharp")


class UpscaleConfig(BaseModel):
    """Upscale com o upscayl-bin (um upscaler só; EVS-WO-003 T6)."""

    @model_validator(mode="before")
    @classmethod
    def _old_keys(cls, data: Any) -> Any:
        if isinstance(data, dict):
            old = [k for k in _OLD_UPSCALE_KEYS if k in data]
            if old:
                raise ValueError(
                    f"upscale.{', upscale.'.join(old)} não existe mais: o upscaler é um só "
                    "(upscayl-bin; modelo em upscale.model) e a nitidez é um preset "
                    "(upscale.post_preset) (EVS-WO-003)"
                )
        return data

    # Nome do modelo (arquivos <model>.param e <model>.bin). Do pacote instalado:
    # realesrgan-x4plus (fotos/scans), realesrgan-x4plus-anime (arte 2D),
    # realesr-animevideov3-x2/-x3/-x4 (rápido, arte simples).
    model: str = Field(default="realesrgan-x4plus", pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    # Pasta com modelos NCNN próprios. Vazio: os modelos instalados com o upscayl.
    models_dir: ExpandedPath | None = None
    scale: int = Field(default=2, ge=2, le=4)  # escala da saída (2, 3 ou 4)
    output_format: str = Field(default="webp", pattern="^(png|jpg|webp)$")
    tile: int = 0  # 0 = automático; senão >= 32 (menor usa menos memória de vídeo)
    gpu_id: str = Field(default="auto", pattern=r"^(auto|\d+(,\d+)*)$")
    threads: str = Field(default="1:2:2", pattern=r"^\d+:\d+(,\d+)*:\d+$")  # carga:proc:grava
    parallel: int = Field(default=1, ge=1, le=4)  # imagens ao mesmo tempo (uma GPU: 1)
    # Preset aplicado depois da ampliação (imaging.presets ou embutido). Vazio: nenhum.
    post_preset: str | None = "nitidez_upscale"
    # true: mede cada imagem (triagem) antes: pula vazias e as já grandes
    # (imaging.triage.min_long_side) e amplia pixel art por vizinho mais próximo.
    route: bool = True

    @field_validator("tile")
    @classmethod
    def _tile(cls, v: int) -> int:
        if v != 0 and v < 32:
            raise ValueError("tile deve ser 0 (automático) ou pelo menos 32")
        return v


class CompareConfig(BaseModel):
    source_a: str = ""
    source_b: str = ""
    output_dir: str = "output/common_files"
    copy_common: bool = True


class CompressConfig(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _moved_binary_keys(cls, data: Any) -> Any:
        return _refuse_moved(data, "compress")

    delete_original: bool = False
    output_dir: str = ""
    rvz_compression: str = Field(
        default="zstd",
        pattern="^(zstd|bzip2|lzma|lzma2|none)$",
    )
    rvz_level: int = Field(default=5, ge=1, le=9)
    psp_format: str = Field(default="cso", pattern="^(cso|zso)$")
    # basic: cabeçalho do CSO/ZSO; full: descomprime e compara com a origem (lento).
    # CHD e RVZ são sempre conferidos pela própria ferramenta (verify).
    verify_level: str = Field(default="basic", pattern="^(basic|full)$")


class CatalogConfig(BaseModel):
    full_hash_max_mb: int = Field(default=1024, ge=0)
    system_aliases: dict[str, str] = Field(default_factory=dict)
    ignore_dirs: list[str] = Field(default_factory=list)
    ignore_extensions: list[str] = Field(default_factory=list)

    @field_validator("ignore_extensions")
    @classmethod
    def normalize_extensions(cls, v: list[str]) -> list[str]:
        return [(e if e.startswith(".") else f".{e}").lower() for e in v]


class BreakerConfig(BaseModel):
    # Para o lote quando tudo está falhando (codec ausente, binário errado…).
    enabled: bool = True
    max_consecutive_errors: int = Field(default=10, ge=1)
    max_error_ratio: float = Field(default=0.20, gt=0.0, le=1.0)
    min_errors: int = Field(default=3, ge=1)
    # Ajuste por step, pelo id: {optimize_videos: {max_consecutive_errors: 5}}
    steps: dict[str, dict[str, Any]] = Field(default_factory=dict)


class SafetyConfig(BaseModel):
    # trash: arquivos descartados vão para a pasta de originais (restauráveis).
    # permanent: apaga de vez (o manifesto ainda registra o que foi apagado).
    delete_mode: str = Field(default="trash", pattern="^(trash|permanent)$")
    breaker: BreakerConfig = Field(default_factory=BreakerConfig)


class PortsConfig(BaseModel):
    source_dir: ExpandedPath = Field(default=Path("~/Emulation/ports"))
    output_dir: ExpandedPath = Field(default=Path("~/Emulation/tools/ports_launchers"))
    rename_plus_folders: bool = False
    windows_runner: str = "wine"
    enable_gamemode: bool = False
    enable_mangohud: bool = False
    windows_extensions: list[str] = Field(default=[".exe"])
    windows_environment: dict[str, str] = Field(default_factory=dict)


_SIZE = r"^\d+(\.\d+)?(B|KiB|MiB|GiB|TiB|KP|MP|GP)?$"


class ScanConfig(BaseModel):
    """Como os steps leem as pastas (EVS-WO-005 T0)."""

    model_config = {"extra": "forbid"}
    recursive: bool = True  # false: só a pasta configurada
    max_depth: int | None = Field(default=None, ge=0)  # 0 = só a pasta; vazio = sem limite


class ImagingLimits(BaseModel):
    """Limites de cada chamada do ImageMagick (vão por variável de ambiente)."""

    memory: str = Field(default="1GiB", pattern=_SIZE)
    map: str = Field(default="2GiB", pattern=_SIZE)
    disk: str = Field(default="4GiB", pattern=_SIZE)
    time: int = Field(default=300, ge=1)  # segundos por chamada
    width: int = Field(default=32000, ge=1)  # pixels
    height: int = Field(default=32000, ge=1)
    area: str = Field(default="256MP", pattern=_SIZE)


class TriageConfig(BaseModel):
    """Triagem (step image_triage). Padrões medidos num conjunto sintético (D12)."""

    min_long_side: int = Field(default=640, ge=1)  # "small" abaixo disto
    blank_stddev: float = Field(default=0.02, ge=0)  # "blank" abaixo disto
    blur_sharpness: float = Field(default=0.005, ge=0)  # "blurry" abaixo disto
    pixel_art_max_colors: int = Field(default=256, ge=2)
    pixel_art_min_sharpness: float = Field(default=0.05, ge=0)
    dhash_distance: int = Field(default=6, ge=0, le=64)  # duplicatas até esta distância


class ApplyConfig(BaseModel):
    """Step image_presets: qual preset aplicar e onde."""

    preset: str = "nitidez_suave"


class NormalizeConfig(BaseModel):
    """Step image_normalize: um preset por pasta de mídia, no tamanho do aparelho."""

    model_config = {"extra": "forbid"}
    device: Literal["deck", "tv"] = "deck"
    # nome da pasta de mídia → preset (usa <preset>_<device> quando existe).
    # Pasta fora do mapa: a imagem não é tocada.
    profiles: dict[str, str] = Field(
        default_factory=lambda: {
            # Pastas de imagem do ES-DE (docs/DECISIONS.md D16). miximages fica de
            # fora: o próprio ES-DE gera (Offline generator).
            "covers": "normalizar_capa",
            "backcovers": "normalizar_capa",
            "3dboxes": "normalizar_capa",
            "physicalmedia": "normalizar_capa",
            "marquees": "normalizar_logo",
            "screenshots": "normalizar_tela",
            "titlescreens": "normalizar_tela",
        }
    )


class ImagingConfig(BaseModel):
    """ImageMagick (core/imaging.py)."""

    limits: ImagingLimits = Field(default_factory=ImagingLimits)
    triage: TriageConfig = Field(default_factory=TriageConfig)
    # Presets próprios (além dos embutidos em core/presets.py), validados ao carregar.
    presets: dict[str, list[str | dict[str, dict[str, Any]]]] = Field(default_factory=dict)
    apply: ApplyConfig = Field(default_factory=ApplyConfig)
    normalize: NormalizeConfig = Field(default_factory=NormalizeConfig)

    @field_validator("presets")
    @classmethod
    def _valid_presets(cls, v: dict[str, Any]) -> dict[str, Any]:
        from emupipeline.core.presets import parse

        for name, spec in v.items():
            if not re.fullmatch(r"[a-z0-9_]+", name):
                raise ValueError(f"nome de preset {name!r}: use letras minúsculas, números e _")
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
            raise ValueError(f"imaging.apply.preset {self.apply.preset!r} não existe ({known})")
        from emupipeline.core.presets import for_device

        names = {*BUILTIN, *self.presets}
        for folder, preset in self.normalize.profiles.items():
            if for_device(preset, self.normalize.device, names) is None:
                raise ValueError(
                    f"imaging.normalize.profiles.{folder}: preset {preset!r} não existe"
                )
        return self


class ToolOverride(BaseModel):
    """tools.<id>: onde está o programa, quando não é o instalado pelo EmuPipeline."""

    model_config = {"extra": "forbid"}
    # Caminho completo (/opt/x/chdman, ~/bin/chdman) ou outro nome no PATH (chdman-mame).
    path: str


class ConfigSchema(BaseModel):
    global_: GlobalConfig = Field(alias="global", default_factory=GlobalConfig)
    paths: PathsConfig
    roms: RomsConfig = Field(default_factory=RomsConfig)
    images: ImagesConfig = Field(default_factory=ImagesConfig)
    webp: WebpConfig = Field(default_factory=WebpConfig)
    videos: VideosConfig = Field(default_factory=VideosConfig)
    upscale: UpscaleConfig = Field(default_factory=UpscaleConfig)
    compare: CompareConfig = Field(default_factory=CompareConfig)
    scan: ScanConfig = Field(default_factory=ScanConfig)
    ports: PortsConfig = Field(default_factory=PortsConfig)
    compress: CompressConfig = Field(default_factory=CompressConfig)
    catalog: CatalogConfig = Field(default_factory=CatalogConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    tools: dict[str, ToolOverride] = Field(default_factory=dict)
    imaging: ImagingConfig = Field(default_factory=ImagingConfig)
    model_config = {"populate_by_name": True}

    @model_validator(mode="before")
    @classmethod
    def _v4_keys(cls, data: Any) -> Any:
        return _refuse_v4_keys(data)

    @model_validator(mode="after")
    def _known_post_preset(self) -> ConfigSchema:
        from emupipeline.core.presets import BUILTIN

        name = self.upscale.post_preset
        if name is not None and name not in {*BUILTIN, *self.imaging.presets}:
            raise ValueError(f"upscale.post_preset {name!r} não existe")
        return self

    @field_validator("tools")
    @classmethod
    def _known_tools(cls, v: dict[str, ToolOverride]) -> dict[str, ToolOverride]:
        from emupipeline.tools.manifest import TOOLS

        known = sorted(t.id for t in TOOLS)
        unknown = sorted(set(v) - set(known))
        if unknown:
            raise ValueError(
                f"ferramenta desconhecida: {', '.join(unknown)}. Conhecidas: {', '.join(known)}"
            )
        return v


def load_and_validate(path: Path, raw: dict[str, Any]) -> ConfigSchema:
    try:
        return ConfigSchema.model_validate(raw)
    except ValidationError as exc:
        lines = [f"\n❌  ERRO DE CONFIGURAÇÃO em {path.name}\n"]
        for err in exc.errors():
            loc = " → ".join(str(x) for x in err["loc"])
            lines.append(f"  Campo : {loc}")
            lines.append(f"  Valor : {err.get('input', '(não fornecido)')!r}")
            lines.append(f"  Erro  : {err['msg']}\n")
        raise SystemExit("\n".join(lines)) from None
