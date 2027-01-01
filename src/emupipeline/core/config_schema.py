"""
Validação da configuração com Pydantic v2 (dependência obrigatória; EVS-WO-003 D13).

Mensagem de erro sempre amigável — sem tracebacks técnicos expostos.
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
REMOVED_V8: dict[tuple[str, ...], str] = {
    ("ports", "rename_plus_folders"): "nunca fez nada",
}
REMOVED_V7: dict[tuple[str, ...], str] = {
    ("safety", "delete_mode"): "o que um step substitui sempre fica em .emupipeline-original",
    ("compare", "copy_common"): "o step 4 só compara",
    ("compare", "output_dir"): "o step 4 só compara",
    ("imaging", "normalize", "device"): "há um tamanho só, o de 1920x1080",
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


def _refuse_old_keys(data: Any) -> Any:
    for keys, new in RENAMED_V5.items():
        holder = _dig(data, keys)
        if holder is not None and keys[-1] in holder:
            raise ValueError(f"{'.'.join(keys)} não existe mais; use {new}")
    for removed in (REMOVED_V5, REMOVED_V7, REMOVED_V8):
        for keys, why in removed.items():
            holder = _dig(data, keys)
            if holder is not None and keys[-1] in holder:
                raise ValueError(f"{'.'.join(keys)} não existe mais: {why}")
    return data


def _refuse_moved(data: Any, section: str) -> Any:
    if isinstance(data, dict):
        for (sec, key), tool in MOVED_BINARY_KEYS.items():
            if sec == section and key in data:
                raise ValueError(f"{section}.{key} não existe mais; use tools.{tool}.path")
    return data


# ===========================================================================
# SCHEMAS PYDANTIC
# ===========================================================================
ExpandedPath = Annotated[Path, BeforeValidator(_refuse_blank), AfterValidator(_expand_path)]
CrfValue = Annotated[int, Field(ge=0, le=51)]
FuzzyThresh = Annotated[float, Field(ge=0.0, le=1.0)]
Quality = Annotated[int, Field(ge=1, le=100)]
ThreadCount = Annotated[int, Field(ge=1, le=64)]
Minutes = Annotated[int, Field(ge=0)]  # limite de tempo; 0 = sem limite (core.limits)


class Section(BaseModel):
    """Base das seções: o texto embaixo de cada campo vira a descrição na tela (WO-006)."""

    # extra="forbid": uma chave com erro de digitação é recusada, não ignorada em silêncio.
    # Os mapas livres (presets, tools, steps, aliases…) são dict, não seção: aceitam qualquer chave.
    model_config = ConfigDict(use_attribute_docstrings=True, extra="forbid")


def default_threads() -> int:
    """Um arquivo por núcleo, até 8: cada ImageMagick pode usar 1 GB (imaging.limits.memory)."""
    return min(8, os.cpu_count() or 4)


class GlobalConfig(Section):
    """Geral: pasta base, log e quantas tarefas ao mesmo tempo."""

    base_dir: ExpandedPath = Field(default=Path("~/emupipeline"))
    """Pasta raiz. Caminhos relativos da seção Pastas partem daqui."""
    logging_level: str = Field(default="INFO", pattern="^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$")
    """Detalhe do log: DEBUG, INFO, WARNING, ERROR ou CRITICAL."""
    threads: ThreadCount = Field(default_factory=default_threads)
    """Arquivos processados ao mesmo tempo. Vazio: um por núcleo da CPU, até 8."""
    structured_logging: bool = False
    """Log em JSON (para ELK/Grafana) em vez de texto."""


class PathsConfig(Section):
    """Pastas e arquivos. Imagens e vídeos mudam no lugar; o anterior fica em
    .emupipeline-original/ na mesma pasta."""

    @model_validator(mode="before")
    @classmethod
    def _moved_binary_keys(cls, data: Any) -> Any:
        return _refuse_moved(data, "paths")

    dat_file: ExpandedPath = Field(
        default=Path("dats/arcade.dat"), json_schema_extra={"kind": "file"}
    )
    """DAT mestre no formato ClrMame Pro XML (FinalBurn Neo, MAME…)."""
    catver_ini: ExpandedPath | None = Field(default=None, json_schema_extra={"kind": "file"})
    """catver.ini com os gêneros (opcional; enriquece o gamelist.xml)."""
    input_roms: ExpandedPath = Path("roms")
    """Seus ROMs como estão (entrada do IGIR)."""
    output_roms: ExpandedPath = Path("output/roms")
    """Onde o IGIR grava os ROMs organizados. No ES-DE: a pasta do sistema (ROMs/arcade)."""
    images: ExpandedPath = Path("media")
    """Biblioteca de imagens: a pasta downloaded_media do ES-DE."""
    images_inbox: ExpandedPath | None = None
    """Caixa de entrada: imagens soltas que o step 5 organiza para dentro da biblioteca.
    Vazio: o step 5 não roda."""
    videos: ExpandedPath | None = None
    """Pasta dos vídeos (pode ficar fora da pasta base)."""
    output_xml: ExpandedPath = Field(
        default=Path("output/gamelist.xml"), json_schema_extra={"kind": "file"}
    )
    """Lista de jogos do step 9. No ES-DE: ~/ES-DE/gamelists/<sistema>/gamelist.xml, com o
    ES-DE fechado (aberto, ele só lê a lista nova ao reabrir). Na pasta das ROMs ele a ignora."""
    output_dats: ExpandedPath = Path("output/dats")
    """Onde ficam os DATs gerados (um por driver)."""
    output_reports: ExpandedPath = Path("output/reports")
    """Relatórios (CSV por arquivo, auditoria, triagem)."""
    output_logs: ExpandedPath = Path("output/logs")
    """Arquivos de log."""
    catalog_db: ExpandedPath | None = Field(default=None, json_schema_extra={"kind": "file"})
    """Banco do catálogo de ROMs (emupipeline catalog). Vazio: <base>/output/catalog.db."""
    dats_dir: ExpandedPath | None = None
    """Onde ficam os DATs baixados (emupipeline dats). Vazio: <base>/dats."""


class RomsConfig(Section):
    """ROMs: dividir o DAT (step 1) e organizar com o IGIR (step 2)."""

    enable_igir: bool = True
    """Roda o IGIR no step 2."""
    split_by_driver: bool = True
    """Um DAT por driver (cps1.dat, neogeo.dat…). Desligado: um DAT só com todos os jogos."""
    combined_filename: str = "FBNeo_Optimized.dat"
    """Nome do DAT único (quando não divide por driver)."""
    organize_subfolders: bool = False
    """Uma subpasta por driver: output/roms/cps1/sf2.zip. Desligado: todos na mesma pasta,
    como o EmuDeck espera."""
    merge_mode: str = Field(default="nonmerged", pattern="^(nonmerged|split|merged)$")
    """nonmerged: cada ZIP completo (recomendado para EmuDeck); split: clones apontam para o
    pai; merged: clones e pai no mesmo ZIP."""
    filter_regions: str = "WORLD,USA"
    """Sem o jogo principal, qual clone fica: ordem das regiões (ex.: WORLD,BRA,USA,EUR,JPN).
    Só vale com exclude_clones ligado. Entre duas capas do mesmo jogo, vale a mesma ordem."""
    threads_io: int = Field(default=4, ge=1, le=16)
    """Leituras e gravações do IGIR ao mesmo tempo (2–4 em HD, até 8 em SSD NVMe)."""
    generate_bios_file: bool = False
    """Grava as BIOS num DAT separado. Desligado: vão no DAT do driver. São sempre copiadas."""
    bios_filename: str = "00_BIOS_Global.dat"
    """Nome do DAT de BIOS."""
    exclude_clones: bool = True
    """Um jogo por família: não copia o clone de um jogo que você tem. Sem o principal, fica o
    melhor clone. Desligado: copia todos."""
    igir_timeout_min: Minutes = 120
    """Minutos que o IGIR pode levar; passou disso, é parado. 0: sem limite."""
    blacklist: list[str] = Field(default_factory=list)
    """Palavras no título que excluem o jogo: mahjong, quiz… Vale o começo da palavra, sem
    diferenciar maiúsculas: hack tira "Hacks", não "Shackled"."""

    @field_validator("filter_regions")
    @classmethod
    def _regions(cls, v: str) -> str:
        # A lista vai para o igir: nada que pareça opção ("--output") passa.
        codes = [c.strip().upper() for c in v.split(",") if c.strip()]
        if not codes or not all(_REGION.fullmatch(c) for c in codes):
            raise ValueError(
                "regiões separadas por vírgula, cada uma com 2 a 5 letras (ex.: WORLD,USA,EUR,JPN)"
            )
        return ",".join(codes)


class ImagesConfig(Section):
    """Organizar imagens (step 5): da caixa de entrada para a biblioteca."""

    organization_mode: str = Field(default="es-de", pattern="^(es-de|subfolders|flat)$")
    """es-de: onde o ES-DE procura (Imagens/arcade/covers), com o mesmo nome e a mesma
    subpasta da ROM; subfolders: uma pasta por driver (cps1/sf2.png); flat: tudo na mesma pasta."""
    media_folder: str = "arcade/covers"
    """Com es-de: a pasta do sistema e o tipo de imagem, dentro de Imagens. O sistema tem o
    nome da pasta das ROMs (arcade, fbneo, mame, neogeo…); o tipo: covers, screenshots,
    marquees, titlescreens…"""
    mode: str = Field(default="symlink", pattern="^(symlink|copy)$")
    """symlink: link (não ocupa espaço); copy: cópia (para discos externos)."""
    overwrite: bool = False
    """Substitui um arquivo que já existe no destino."""
    fuzzy_threshold: FuzzyThresh = 0.80
    """Semelhança mínima de nome para um acerto aproximado (0 a 1; 0,8 é um bom meio-termo)."""
    valid_extensions: list[str] = Field(default=[".png", ".jpg", ".jpeg", ".gif", ".webp"])
    """Extensões de imagem que o step lê."""
    fuzzy_action: str = Field(default="place", pattern="^(place|report_only)$")
    """place: coloca os acertos aproximados (o exato sempre vence, e o aproximado nunca
    substitui arquivo que não fomos nós que pusemos); report_only: só relata."""

    @field_validator("media_folder")
    @classmethod
    def _relative_folder(cls, v: str) -> str:
        """Só pastas dentro de `paths.images`, e nenhuma oculta (os steps não leem)."""
        if any(not part.strip() or part.startswith(".") for part in v.split("/")):
            raise ValueError("use sistema/tipo, por exemplo arcade/covers (sem / no começo)")
        return v

    @field_validator("valid_extensions")
    @classmethod
    def normalize_extensions(cls, v: list[str]) -> list[str]:
        return [e if e.startswith(".") else f".{e}" for e in v]


class WebpConfig(Section):
    """Converter para WebP (step 6). O PNG/JPG vai para .emupipeline-original."""

    quality: Quality = 85
    """Qualidade (1–100). 85: igual ao PNG a olho, com cerca de 70% menos espaço."""
    source_extensions: list[str] = Field(default=[".png", ".jpg", ".jpeg", ".bmp"])
    """Extensões convertidas."""


class VideosConfig(Section):
    """Otimizar vídeos (step 8). O original vai para .emupipeline-original depois da conferência."""

    codec: str = Field(default="libx265", pattern="^(libx265|libx264)$")
    """libx265: H.265, cerca de metade do tamanho; libx264: H.264, toca em tudo."""
    crf: CrfValue = 28
    """Qualidade × tamanho: 18 excelente, 23 padrão do ffmpeg, 28 bom para vídeos retrô,
    51 a pior."""
    preset: str = Field(
        default="fast",
        pattern="^(ultrafast|superfast|veryfast|faster|fast|medium|slow|slower|veryslow)$",
    )
    """Velocidade × eficiência: mais lento dá arquivo menor."""
    smart_skip: bool = True
    """Pula vídeos que já estão no codec escolhido (e, para H.265, os em AV1, que é melhor)."""
    extensions: list[str] = Field(default=[".mp4", ".avi", ".mkv", ".mov", ".webm"])
    """Extensões de vídeo lidas."""
    timeout_min: Minutes = 60
    """Minutos por vídeo; passou disso, o ffmpeg é parado e o original fica. 0: sem limite."""


_OLD_UPSCALE_KEYS = ("engine", "workers", "noise", "recursive", "post_process", "unsharp")


class UpscaleConfig(Section):
    """Ampliar imagens (step 7) com o upscayl-bin (Real-ESRGAN na GPU, via Vulkan)."""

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

    model: str = Field(default="realesrgan-x4plus", pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    """Modelo: realesrgan-x4plus (capas, fotos), realesrgan-x4plus-anime (arte 2D),
    realesr-animevideov3-x2/-x3/-x4 (rápido, arte simples)."""
    models_dir: ExpandedPath | None = None
    """Pasta com modelos NCNN próprios (<modelo>.param e .bin). Vazio: os instalados."""
    scale: int = Field(default=2, ge=2, le=4)
    """Escala da saída: 2, 3 ou 4."""
    output_format: str = Field(default="webp", pattern="^(png|jpg|webp)$")
    """Formato da imagem ampliada."""
    tile: int = 0
    """Tamanho do bloco: 0 automático; menor (ex.: 128) usa menos memória de vídeo."""
    gpu_id: str = Field(default="auto", pattern=r"^(auto|\d+(,\d+)*)$")
    """GPU: auto ou o número (0, 1…)."""
    threads: str = Field(default="1:2:2", pattern=r"^\d+:\d+(,\d+)*:\d+$")
    """Threads de carga:processamento:gravação (emupipeline upscale-bench mede)."""
    parallel: int = Field(default=1, ge=1, le=4)
    """Imagens ao mesmo tempo (uma GPU trabalha melhor com 1)."""
    post_preset: str | None = None
    """Preset aplicado depois da ampliação. Vazio: nenhum (a rede já entrega contorno nítido;
    nitidez a mais cria halos)."""
    max_long_side: int = Field(default=3840, ge=0)
    """Não amplia imagem com o lado maior acima disto, em pixels (3840 = 4K). 0: sem limite."""
    route: bool = True
    """Mede cada imagem antes: pixel art é ampliada por vizinho mais próximo (a rede neural
    borra sprites). Desligado: tudo pela rede neural."""
    timeout_min: Minutes = 30
    """Minutos por imagem; passou disso, o upscayl-bin é parado. 0: sem limite."""

    @field_validator("tile")
    @classmethod
    def _tile(cls, v: int) -> int:
        if v != 0 and v < 32:
            raise ValueError("tile deve ser 0 (automático) ou pelo menos 32")
        return v


class CompareConfig(Section):
    """Comparar duas pastas de ROMs (step 4)."""

    source_a: str = Field(default="", json_schema_extra={"format": "path"})
    """Primeira pasta."""
    source_b: str = Field(default="", json_schema_extra={"format": "path"})
    """Segunda pasta."""


class CompressConfig(Section):
    """Comprimir jogos de disco (step 12): CHD, RVZ, CSO/ZSO."""

    @model_validator(mode="before")
    @classmethod
    def _moved_binary_keys(cls, data: Any) -> Any:
        return _refuse_moved(data, "compress")

    delete_original: bool = False
    """Descarta o original depois da compressão conferida."""
    output_dir: str = Field(default="", json_schema_extra={"format": "path"})
    """Vazio: grava ao lado do original. Senão, esta pasta."""
    rvz_compression: str = Field(
        default="zstd",
        pattern="^(zstd|bzip2|lzma|lzma2|none)$",
    )
    """Compressão do RVZ (GameCube/Wii)."""
    rvz_level: int = Field(default=5, ge=1, le=9)
    """Nível da compressão do RVZ (1–9)."""
    psp_format: str = Field(default="cso", pattern="^(cso|zso|chd)$")
    """Formato dos jogos de PSP. O ES-DE lista .cso e .chd na pasta psp; .zso não. chd: mais
    rápido de fazer e de ler que o cso, no mesmo tamanho; pede um PPSSPP recente (1.17)."""
    dvd_codec: str = Field(default="zstd", pattern="^(zstd|chdman)$")
    """Compressão do CHD de DVD (ISO de PS2, e de PSP em chd). zstd: umas 4 vezes mais rápido
    para fazer e para ler, cerca de 2% maior; pede PCSX2 2.0. chdman: o padrão dele, para
    emuladores antigos."""
    verify_level: str = Field(default="basic", pattern="^(basic|full)$")
    """basic: CHD/RVZ pela própria ferramenta, CSO/ZSO pelo cabeçalho; full: CSO/ZSO também
    descomprimidos e comparados com a origem (lento). Com delete_original, CSO/ZSO é
    sempre conferido por inteiro: a ISO só sai depois disso."""
    timeout_min: Minutes = 60
    """Minutos por jogo, para comprimir e para conferir; passou disso, é parado e o original
    fica. 0: sem limite."""


class CatalogConfig(Section):
    """Catálogo de ROMs entre dispositivos (emupipeline catalog)."""

    full_hash_max_mb: int = Field(default=1024, ge=0)
    """Acima deste tamanho (MB), só a impressão digital rápida (acha cópias, não casa com DAT).
    0: todos só com a rápida."""
    system_aliases: dict[str, str] = Field(default_factory=dict)
    """Nome da sua pasta → sistema (ex.: "Jogos PS1": psx). Os nomes do ES-DE já são
    conhecidos."""
    ignore_dirs: list[str] = Field(default_factory=list)
    """Pastas a pular, além das padrão (media, saves…). Aceita * e ? (ex.: "Hacks*").
    "!titles" faz o contrário: lê uma pasta da lista padrão."""
    ignore_extensions: list[str] = Field(default_factory=list)
    """Extensões a pular, além das padrão. "!ogg" faz o contrário: lê uma da lista padrão."""
    ignore_files: list[str] = Field(default_factory=list)
    """Nomes de arquivo a pular, com * e ? (ex.: "*(Beta)*", "*[BIOS]*"). Colchetes são
    texto, não curinga. Maiúsculas não importam."""

    @field_validator("ignore_extensions")
    @classmethod
    def normalize_extensions(cls, v: list[str]) -> list[str]:
        """ ".bak" e "bak" valem o mesmo; "!ogg" vira "!.ogg"."""
        out = []
        for ext in v:
            sign, name = ("!", ext[1:]) if ext.startswith("!") else ("", ext)
            out.append(f"{sign}{name if name.startswith('.') else f'.{name}'}".lower())
        return out


class BreakerOverride(Section):
    """safety.breaker.steps.<id>: o disjuntor de um step; vazio = o valor geral."""

    enabled: bool | None = None
    """Liga o disjuntor deste step."""
    max_consecutive_errors: int | None = Field(default=None, ge=1)
    """Erros seguidos que param o lote."""
    max_error_ratio: float | None = Field(default=None, gt=0.0, le=1.0)
    """Fração de erros que para o lote."""
    min_errors: int | None = Field(default=None, ge=1)
    """Mínimo de erros para a fração valer."""


class BreakerConfig(Section):
    """Disjuntor: para o lote quando tudo está falhando (codec ausente, programa errado…)."""

    enabled: bool = True
    """Liga o disjuntor."""
    max_consecutive_errors: int = Field(default=10, ge=1)
    """Erros seguidos que param o lote."""
    max_error_ratio: float = Field(default=0.20, gt=0.0, le=1.0)
    """Fração de erros entre os arquivos tentados que para o lote…"""
    min_errors: int = Field(default=3, ge=1)
    """…desde que haja pelo menos estes erros."""
    steps: dict[str, BreakerOverride] = Field(default_factory=dict)
    """Ajuste por step, pelo id: {"optimize_videos": {"max_consecutive_errors": 5}}. Só as
    chaves acima; o que ficar de fora vem do disjuntor geral."""

    @field_validator("steps")
    @classmethod
    def _known_steps(cls, v: dict[str, BreakerOverride]) -> dict[str, BreakerOverride]:
        if not v:
            return v
        # Importado aqui: o registro importa os steps, que importam o config.
        from emupipeline.core.registry import get_all_steps

        known = sorted(get_all_steps())
        unknown = sorted(set(v) - set(known))
        if unknown:
            raise ValueError(
                f"step desconhecido: {', '.join(unknown)}. Conhecidos: {', '.join(known)}"
            )
        return v


class SafetyConfig(Section):
    """Quando um step para sozinho. O que ele substitui fica sempre em .emupipeline-original."""

    breaker: BreakerConfig = Field(default_factory=BreakerConfig)
    """Disjuntor."""


class PortsConfig(Section):
    """Ports (step 11): gera lançadores .desktop."""

    source_dir: ExpandedPath = Field(default=Path("~/Emulation/ports"))
    """Pasta com uma pasta por port."""
    output_dir: ExpandedPath = Field(default=Path("~/Emulation/tools/ports_launchers"))
    """Onde gravar os .desktop (outra pasta que não a dos jogos). Para aparecerem no ES-DE: a
    pasta ports das ROMs."""
    windows_runner: str = "wine"
    """Programa para executáveis Windows (wine, umu-run, ou o caminho de um WineGE).
    O Proton não abre um .exe sozinho: use o umu-run."""
    enable_gamemode: bool = False
    """Roda com gamemoderun, também no Wine (precisa do GameMode)."""
    enable_mangohud: bool = False
    """Roda com mangohud, também no Wine (precisa do MangoHud)."""
    windows_extensions: list[str] = Field(default=[".exe"])
    """Extensões de executável Windows."""
    windows_environment: dict[str, str] = Field(default_factory=dict)
    """Variáveis de ambiente dos jogos Windows (ex.: {"ESYNC": "1"})."""


_SIZE = r"^\d+(\.\d+)?(B|KiB|MiB|GiB|TiB|KP|MP|GP)?$"


class ScanConfig(Section):
    """Como os steps leem as pastas."""

    model_config = {"extra": "forbid"}
    recursive: bool = True
    """Lê as subpastas. Desligado: só os arquivos da própria pasta."""
    max_depth: int | None = Field(default=None, ge=0)
    """Níveis de subpasta (0 = só a pasta). Vazio: sem limite. Para o ES-DE
    (downloaded_media/<sistema>/<tipo>), 2 basta."""


class ImagingLimits(Section):
    """Limites de cada chamada do ImageMagick (uma imagem malformada não trava a máquina)."""

    memory: str = Field(default="1GiB", pattern=_SIZE)
    """Memória."""
    map: str = Field(default="2GiB", pattern=_SIZE)
    """Memória mapeada."""
    disk: str = Field(default="4GiB", pattern=_SIZE)
    """Disco temporário."""
    time: int = Field(default=300, ge=0)
    """Segundos por chamada. 0: sem limite."""
    width: int = Field(default=32000, ge=1)
    """Largura máxima (pixels)."""
    height: int = Field(default=32000, ge=1)
    """Altura máxima (pixels)."""
    area: str = Field(default="256MP", pattern=_SIZE)
    """Área máxima (ex.: 256MP)."""


class TriageConfig(Section):
    """Triagem (step 15): só relata, nunca muda imagem. Padrões medidos."""

    min_long_side: int = Field(default=640, ge=1)
    """Lado maior abaixo disto: "small" (só no relatório; o limite do upscale é outro)."""
    blank_stddev: float = Field(default=0.02, ge=0)
    """Variação abaixo disto: "blank" (vazia)."""
    blur_detail: float = Field(default=0.45, ge=0, le=1)
    """Detalhe fino ÷ detalhe médio abaixo disto: "blurry" (uma capa nítida mede 0,55 ou mais)."""
    pixel_art_max_colors: int = Field(default=256, ge=2, le=4096)
    """Pixel art tem no máximo estas cores (e contornos duros, sem meio-tom)."""
    dhash_distance: int = Field(default=6, ge=0, le=64)
    """Duplicatas: candidatas até esta distância (de 64); depois os pixels são comparados."""


class ApplyConfig(Section):
    """Aplicar preset (step 13) em todas as imagens da biblioteca, no lugar."""

    preset: str = "nitidez_suave"
    """Preset aplicado (embutido ou dos seus presets)."""
    folders: list[str] = Field(default_factory=list)
    """Só nestas pastas de mídia (ex.: marquees, covers). Vazio: todas as imagens."""


class NormalizeConfig(Section):
    """Normalizar para o ES-DE (step 16): capas, logos e telas no tamanho da tela (1920x1080)."""

    model_config = {"extra": "forbid"}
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
    """Pasta de mídia → preset. Pasta fora do mapa não é tocada; miximages fica de fora (o ES-DE gera)."""


class ImagingConfig(Section):
    """ImageMagick, o único motor de imagem."""

    limits: ImagingLimits = Field(default_factory=ImagingLimits)
    """Limites de cada chamada."""
    triage: TriageConfig = Field(default_factory=TriageConfig)
    """Triagem."""
    presets: dict[str, list[str | dict[str, dict[str, Any]]]] = Field(default_factory=dict)
    """Seus presets, além dos embutidos (docs/steps-images.md). Ex.: {"minha_capa":
    [{"unsharp": {"sigma": 0.8}}, "strip"]}."""
    apply: ApplyConfig = Field(default_factory=ApplyConfig)
    """Aplicar preset (step 13)."""
    normalize: NormalizeConfig = Field(default_factory=NormalizeConfig)
    """Normalizar (step 16)."""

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
        names = {*BUILTIN, *self.presets}
        for folder, preset in self.normalize.profiles.items():
            if preset not in names:
                raise ValueError(
                    f"imaging.normalize.profiles.{folder}: preset {preset!r} não existe"
                )
        return self


class ToolOverride(Section):
    """tools.<id>: onde está o programa, quando não é o instalado pelo EmuPipeline."""

    model_config = {"extra": "forbid"}
    path: str
    """Caminho completo (/opt/x/chdman, ~/bin/chdman) ou outro nome no PATH (chdman-mame).
    Se não existir, o step para (não procura outro)."""


class ConfigSchema(Section):
    """A configuração inteira (mora no banco; a tela é gerada daqui)."""

    global_: GlobalConfig = Field(alias="global", default_factory=GlobalConfig)
    """Geral."""
    paths: PathsConfig = Field(default_factory=PathsConfig)
    """Pastas."""
    scan: ScanConfig = Field(default_factory=ScanConfig)
    """Leitura das pastas."""
    roms: RomsConfig = Field(default_factory=RomsConfig)
    """ROMs: dividir o DAT (step 1) e IGIR (step 2)."""
    images: ImagesConfig = Field(default_factory=ImagesConfig)
    """Organizar imagens (step 5)."""
    webp: WebpConfig = Field(default_factory=WebpConfig)
    """WebP (step 6)."""
    upscale: UpscaleConfig = Field(default_factory=UpscaleConfig)
    """Upscale (step 7)."""
    videos: VideosConfig = Field(default_factory=VideosConfig)
    """Vídeos (step 8)."""
    imaging: ImagingConfig = Field(default_factory=ImagingConfig)
    """Imagem (ImageMagick): presets, triagem, normalizar."""
    compare: CompareConfig = Field(default_factory=CompareConfig)
    """Comparar (step 4)."""
    ports: PortsConfig = Field(default_factory=PortsConfig)
    """Ports (step 11)."""
    compress: CompressConfig = Field(default_factory=CompressConfig)
    """Comprimir (step 12)."""
    catalog: CatalogConfig = Field(default_factory=CatalogConfig)
    """Catálogo."""
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    """Segurança."""
    tools: dict[str, ToolOverride] = Field(default_factory=dict)
    """Programas. Onde está cada um, só se não for o instalado por emupipeline tools install
    (ex.: {"chdman": {"path": "/opt/mame/chdman"}}). Sem nada aqui: instalação do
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


class FieldError:
    """Um campo recusado: onde, o valor e o porquê (o painel mostra ao lado do campo)."""

    __slots__ = ("field", "message", "value")

    def __init__(self, field: str, value: Any, message: str) -> None:
        self.field = field
        self.value = value
        self.message = message

    def as_dict(self) -> dict[str, Any]:
        """Para JSON (painel, `config set --json`)."""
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
    Configuração recusada. É SystemExit (o terminal mostra a mensagem e sai) e
    carrega os campos (`errors`) para quem quiser mostrar campo a campo.
    """

    def __init__(self, origin: str, errors: list[FieldError]) -> None:
        self.origin = origin
        self.errors = errors
        lines = [f"\n❌  ERRO DE CONFIGURAÇÃO em {origin}\n"]
        for err in errors:
            lines.append(f"  Campo : {err.field}")
            lines.append(f"  Valor : {err.value!r}")
            lines.append(f"  Erro  : {err.message}\n")
        super().__init__("\n".join(lines))


_CHOICES = re.compile(r"^\^\(([\w|-]+)\)\$$")

# Tipo de erro do pydantic → mensagem em português (o resto mantém a do pydantic).
_PLAIN: dict[str, str] = {
    "missing": "obrigatório",
    "int_parsing": "deve ser um número inteiro",
    "int_type": "deve ser um número inteiro",
    "int_from_float": "deve ser um número inteiro",
    "float_parsing": "deve ser um número",
    "float_type": "deve ser um número",
    "bool_parsing": "deve ser verdadeiro ou falso",
    "bool_type": "deve ser verdadeiro ou falso",
    "string_type": "deve ser texto",
    "list_type": "deve ser uma lista",
    "dict_type": "deve ser um dicionário",
    "model_type": "deve ser um dicionário",
}
_BOUNDS: dict[str, str] = {
    "less_than_equal": "deve ser no máximo {le}",
    "less_than": "deve ser menor que {lt}",
    "greater_than_equal": "deve ser no mínimo {ge}",
    "greater_than": "deve ser maior que {gt}",
}


def _section_of(loc: tuple[Any, ...]) -> type[BaseModel] | None:
    """A seção (classe) que contém a chave `loc[-1]`, ou None se o caminho não é de seções."""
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
    """ "chave desconhecida", com "você quis dizer …?" quando há um nome parecido."""
    section = _section_of(loc)
    if section is None:
        return "chave desconhecida"
    names = {f.alias or name: name for name, f in section.model_fields.items()}
    close = difflib.get_close_matches(str(loc[-1]), list(names), n=1, cutoff=0.6)
    if not close:
        return "chave desconhecida"
    return f"chave desconhecida; você quis dizer {'.'.join([*map(str, loc[:-1]), close[0]])}?"


def _choice_message(kind: str, ctx: dict[str, Any]) -> str | None:
    """ "use um destes: …" para padrão fechado ou literal; None se não for esse caso."""
    if kind == "literal_error":
        expected = str(ctx.get("expected", "")).replace("'", "").replace(" or ", ", ")
        return f"use um destes: {expected}"
    if kind == "string_pattern_mismatch":
        found = _CHOICES.match(str(ctx.get("pattern", "")))
        if found:
            return "use um destes: " + ", ".join(found.group(1).split("|"))
        return f"formato não aceito (esperado: {ctx.get('pattern')})"
    return None


def _message(err: Any) -> str:
    """A mensagem de um erro do pydantic, em português."""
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
    """Valida; recusa com `ConfigError` (um `FieldError` por campo)."""
    try:
        return ConfigSchema.model_validate(raw)
    except ValidationError as exc:
        errors = [
            FieldError(
                ".".join(str(x) for x in err["loc"]) or "(config)",
                err.get("input", "(não fornecido)"),
                _message(err),
            )
            for err in exc.errors()
        ]
        raise ConfigError(origin, errors) from None
