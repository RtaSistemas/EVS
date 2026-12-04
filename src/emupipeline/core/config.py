"""
Configuração: `load_config()` lê e valida o config.yaml (EVS-WO-001, T13b).

O arquivo continua YAML (decisão D5): é o que o usuário escreve e comenta.

- `load_config(path)`: função pura. Lê, migra versões antigas em memória,
  resolve caminhos, valida e devolve um `AppConfig` imutável.
- `get_config()`: o config do processo, carregado na primeira chamada (nunca na
  importação). Quem carrega são os pontos de entrada (cli, painel, catálogo,
  ferramentas); o `Pipeline` congela o config de cada execução no `RunContext`.
- `reload_config()`: carrega de novo para as próximas execuções. Uma execução em
  andamento continua com o config com que começou.
- `cfg`: nome antigo, mantido por uma versão. Emite DeprecationWarning.

Onde procurar o arquivo: `EMUPIPELINE_CONFIG`, depois `./config.yaml`.
Caminhos relativos em `paths` são resolvidos contra `global.base_dir`.
"""

from __future__ import annotations

import os
import threading
import warnings
from pathlib import Path
from typing import Any

import yaml

from emupipeline.core.config_schema import ConfigSchema, load_and_validate

# Versão do formato do config.yaml. Um arquivo mais novo que o código é recusado.
SCHEMA_VERSION = 5


def _migrate_0_to_1(raw: dict[str, Any]) -> str:
    raw["schema_version"] = 1
    return "config sem schema_version: tratado como versão 0 e lido como versão 1"


# Valor padrão antigo de cada chave: igual a ele, não há nada a mover.
_OLD_BINARY_DEFAULTS = {
    "chdman_bin": "chdman",
    "dolphin_bin": "DolphinTool",
    "maxcso_bin": "maxcso",
}


def _migrate_1_to_2(raw: dict[str, Any]) -> str:
    """Caminhos de programa espalhados → tools.<id>.path (EVS-WO-003 T3)."""
    from emupipeline.core.config_schema import MOVED_BINARY_KEYS

    raw["schema_version"] = 2
    tools = raw.get("tools") or {}
    moved: list[str] = []
    for (section, key), tool in MOVED_BINARY_KEYS.items():
        block = raw.get(section)
        if not isinstance(block, dict) or key not in block:
            continue
        value = block.pop(key)
        if not value or value == _OLD_BINARY_DEFAULTS.get(key):
            continue
        if tool in tools:
            raise SystemExit(
                f"\n❌  {section}.{key} e tools.{tool}.path estão os dois no config. "
                f"Deixe só tools.{tool}.path.\n"
            )
        tools[tool] = {"path": str(value)}
        moved.append(f"{section}.{key} → tools.{tool}.path")
    if tools:
        raw["tools"] = tools
    if not moved:
        return "config na versão 1: nenhum caminho de programa para mover; lido como versão 2"
    return "config na versão 1, lido como versão 2: " + "; ".join(moved)


def _engine_to_model(up: dict[str, Any]) -> list[str]:
    engine = up.pop("engine", None)
    scale = up.get("scale", 2)
    if engine == "waifu2x":
        up["model"] = "realesrgan-x4plus-anime"
        return ["upscale.engine waifu2x → upscale.model realesrgan-x4plus-anime"]
    if engine == "realesrgan":
        # O realesrgan-ncnn-vulkan sem -n usava o realesr-animevideov3 da escala pedida.
        up["model"] = f"realesr-animevideov3-x{scale}"
        return [
            f"upscale.engine realesrgan → upscale.model realesr-animevideov3-x{scale} "
            "(o mesmo de antes; para capas e scans, realesrgan-x4plus é melhor)"
        ]
    return []


def _migrate_2_to_3(raw: dict[str, Any]) -> str:
    """Um upscaler só (upscayl-bin): engine → model (EVS-WO-003 T6)."""
    raw["schema_version"] = 3
    up = raw.get("upscale")
    up = up if isinstance(up, dict) else {}
    notes = _engine_to_model(up)
    workers = up.pop("workers", None)
    if workers is not None:
        up["threads"] = f"1:{workers}:1"
        notes.append(f"upscale.workers {workers} → upscale.threads 1:{workers}:1")
    for dead in ("noise", "recursive"):
        if dead in up:
            up.pop(dead)
            notes.append(f"upscale.{dead} removido (nunca era lido)")
    if up:
        raw["upscale"] = up
    tools = raw.get("tools")
    if isinstance(tools, dict):
        for old in ("waifu2x", "realesrgan"):
            if tools.pop(old, None) is not None:
                notes.append(f"tools.{old} removido (o upscaler agora é o upscayl)")
    if not notes:
        return "config na versão 2, lido como versão 3 (nada a mudar)"
    return "config na versão 2, lido como versão 3: " + "; ".join(notes)


def _migrate_3_to_4(raw: dict[str, Any]) -> str:
    """Nitidez do upscale vira preset: upscale.post_preset (EVS-WO-003 T10)."""
    raw["schema_version"] = 4
    up = raw.get("upscale")
    if not isinstance(up, dict) or not ({"post_process", "unsharp"} & set(up)):
        return "config na versão 3, lido como versão 4 (nada a mudar)"
    enabled = up.pop("post_process", True)
    spec = str(up.pop("unsharp", "0x1.0+1.0+0.02"))
    if not enabled:
        up["post_preset"] = None
        return "upscale.post_process false → upscale.post_preset vazio"
    numbers = [float(x) for x in spec.replace("x", "+").split("+")]
    radius, sigma, amount, threshold = (numbers + [1.0, 0.02][len(numbers) - 2 :])[:4]
    if (radius, sigma, amount, threshold) == (0, 1.0, 1.0, 0.02):
        up["post_preset"] = "nitidez_upscale"
        return "upscale.unsharp (padrão) → upscale.post_preset nitidez_upscale"
    imaging = raw.setdefault("imaging", {})
    imaging.setdefault("presets", {})["upscale_unsharp"] = [
        {"unsharp": {"radius": radius, "sigma": sigma, "amount": amount, "threshold": threshold}}
    ]
    up["post_preset"] = "upscale_unsharp"
    return f"upscale.unsharp {spec} → imaging.presets.upscale_unsharp (upscale.post_preset)"


def _migrate_4_to_5(raw: dict[str, Any]) -> str:
    """Uma pasta por mídia; trabalho no lugar (EVS-WO-005 T1)."""
    raw["schema_version"] = 5
    notes = []
    paths = raw.get("paths")
    if isinstance(paths, dict):
        if "output_imgs" in paths:
            paths["images"] = paths.pop("output_imgs")
            notes.append("paths.output_imgs → paths.images")
        if "input_imgs" in paths:
            inbox = paths.pop("input_imgs")
            if inbox != paths.get("images"):
                paths["images_inbox"] = inbox
                notes.append("paths.input_imgs → paths.images_inbox")
            else:
                notes.append("paths.input_imgs igual a paths.images: sem caixa de entrada")
        if "videos_dir" in paths:
            paths["videos"] = paths.pop("videos_dir")
            notes.append("paths.videos_dir → paths.videos")
    from emupipeline.core.config_schema import REMOVED_V5

    for keys, why in REMOVED_V5.items():
        holder: Any = raw
        for key in keys[:-1]:
            holder = holder.get(key) if isinstance(holder, dict) else None
        if isinstance(holder, dict) and keys[-1] in holder:
            del holder[keys[-1]]
            notes.append(f"{'.'.join(keys)} removido ({why})")
    return "; ".join(notes) or "config na versão 4, lido como versão 5 (nada a mudar)"


# versão de origem → migração para a seguinte (só em memória; o arquivo não muda)
_MIGRATIONS = {
    0: _migrate_0_to_1,
    1: _migrate_1_to_2,
    2: _migrate_2_to_3,
    3: _migrate_3_to_4,
    4: _migrate_4_to_5,
}


class AppConfig:
    """Config carregado. Imutável: para mudar, carregue outro (load_config)."""

    __slots__ = ("_notes", "_path", "_schema")

    def __init__(self, schema: ConfigSchema, path: Path, notes: tuple[str, ...] = ()) -> None:
        self._schema = schema
        self._path = path
        self._notes = notes

    @property
    def schema(self) -> ConfigSchema:
        """O schema validado (pydantic)."""
        return self._schema

    @property
    def path(self) -> Path:
        """Caminho absoluto do config.yaml carregado."""
        return self._path

    @property
    def notes(self) -> tuple[str, ...]:
        """O que a migração em memória mudou (vazio se nada)."""
        return self._notes

    @property
    def base_dir(self) -> Path:
        """global.base_dir resolvido."""
        base: Path = self._schema.global_.base_dir
        return base

    def get(self, section: str, key: str | None = None, default: Any = None) -> Any:
        """
        Acesso compatível com a v4.

        config.get("global", "threads")  → int
        config.get("paths", "dat_file")  → Path
        config.get("images")             → sub-objeto com atributos
        """
        obj = getattr(self._schema, "global_" if section == "global" else section, None)
        if obj is None:
            return default
        if key is None:
            return obj
        return getattr(obj, key, default)

    def __getstate__(self) -> dict[str, Any]:
        """AppConfig atravessa processos (ExecutorType.PROCESS)."""
        return {"schema": self._schema, "path": self._path, "notes": self._notes}

    def __setstate__(self, state: dict[str, Any]) -> None:
        self._schema = state["schema"]
        self._path = state["path"]
        self._notes = state["notes"]


def find_config_path() -> Path:
    """EMUPIPELINE_CONFIG, ou ./config.yaml."""
    env = os.environ.get("EMUPIPELINE_CONFIG")
    if env:
        p = Path(env)
        if p.exists():
            return p
        raise FileNotFoundError(f"EMUPIPELINE_CONFIG aponta para arquivo inexistente: {p}")
    # Só a pasta atual. Antes havia também a raiz do repositório, o que fazia
    # a suíte de testes ler o config.yaml real do desenvolvedor (WO-001 T6).
    candidate = Path.cwd() / "config.yaml"
    if candidate.exists():
        return candidate
    raise FileNotFoundError(
        "config.yaml não encontrado.\n"
        "Defina EMUPIPELINE_CONFIG=<caminho> ou rode do diretório do projeto."
    )


def load_config(path: Path | None = None) -> AppConfig:
    """
    Lê, migra, resolve e valida o config.yaml. Não guarda nada em lugar nenhum.

    Raises:
        FileNotFoundError: arquivo não encontrado.
        SystemExit: valor inválido, caminho perigoso ou schema_version mais nova.
    """
    path = Path(path) if path is not None else find_config_path()
    with path.open(encoding="utf-8") as fh:
        raw: dict[str, Any] = yaml.safe_load(fh) or {}

    notes = _migrate(raw, path)

    # Resolve caminhos relativos em `paths` contra base_dir
    base_dir_raw = raw.get("global", {}).get("base_dir", "~/emupipeline")
    base = Path(base_dir_raw).expanduser().resolve()
    paths_raw = raw.get("paths", {})
    for key, val in paths_raw.items():
        # Vazio fica como está: o schema recusa (base / "" seria o próprio base_dir).
        if isinstance(val, str) and val.strip() and not val.startswith(("/", "~")):
            paths_raw[key] = str(base / val)

    raw.pop("schema_version", None)
    schema = load_and_validate(path, raw)
    _check_safe_paths(schema, path)
    return AppConfig(schema, path.resolve(), tuple(notes))


def _migrate(raw: dict[str, Any], path: Path) -> list[str]:
    version = raw.get("schema_version", 0)
    if not isinstance(version, int) or version < 0:
        raise SystemExit(f"\n❌  {path.name}: schema_version inválida: {version!r}\n")
    if version > SCHEMA_VERSION:
        raise SystemExit(
            f"\n❌  {path.name} é de uma versão mais nova do EmuPipeline "
            f"(schema_version {version}; este programa lê até {SCHEMA_VERSION}).\n"
            "    Atualize o programa.\n"
        )
    notes = []
    while version < SCHEMA_VERSION:
        notes.append(_MIGRATIONS[version](raw))
        version += 1
    return notes


# ---------------------------------------------------------------------------
# Config do processo (pontos de entrada)
# ---------------------------------------------------------------------------

_current: AppConfig | None = None
_lock = threading.Lock()


def get_config() -> AppConfig:
    """O config do processo; carrega na primeira chamada."""
    global _current
    with _lock:
        if _current is not None:
            return _current
        _current = load_config()
        loaded = _current
    if loaded.notes:
        from emupipeline.core.logger import setup_logger

        # DEBUG: a saída --json das ferramentas não pode ganhar linhas extras, e
        # ler um arquivo antigo não pede ação do usuário.
        for note in loaded.notes:
            setup_logger("Config").debug(note)
    return loaded


def set_config(config: AppConfig | None) -> None:
    """Troca o config do processo (None: carrega de novo no próximo get_config)."""
    global _current
    with _lock:
        _current = config


def reload_config() -> AppConfig:
    """Lê o config.yaml de novo para as próximas execuções."""
    config = load_config()
    set_config(config)
    return config


def reset_config() -> None:
    """Esquece o config carregado (testes)."""
    set_config(None)


def __getattr__(name: str) -> Any:
    """`cfg` ainda funciona por uma versão, com aviso (use get_config)."""
    if name == "cfg":
        warnings.warn(
            "emupipeline.core.config.cfg está obsoleto; use get_config()",
            DeprecationWarning,
            stacklevel=2,
        )
        return get_config()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _check_safe_paths(schema: Any, config_path: Path) -> None:
    """
    Recusa caminhos perigosos ao carregar (EVS-WO-001, T1).

    - Toda pasta pode ficar fora do base_dir, mas nunca ser `/` ou a home inteira.
    - Pastas que um step apaga ou recria (compare.output_dir) ficam dentro do base_dir.
    """
    from emupipeline.core.paths import (
        UnsafePathError,
        ensure_not_root,
        ensure_within,
        resolve_user_path,
    )

    base = Path(schema.global_.base_dir)
    try:
        ensure_not_root(base, key="global.base_dir")
        for key, value in _iter_dirs(schema):
            ensure_not_root(resolve_user_path(base, value), key=key)
        out = str(getattr(schema.compare, "output_dir", "") or "")
        if out:
            ensure_within(base, resolve_user_path(base, out), key="compare.output_dir")
    except UnsafePathError as exc:
        raise SystemExit(
            f"\n❌  ERRO DE CONFIGURAÇÃO em {config_path.name}\n\n"
            f"  Campo : {exc.key}\n  Valor : {exc.value!r}\n  Erro  : {exc.reason}\n"
        ) from None


def _iter_dirs(schema: Any) -> list[tuple[str, Any]]:
    """Caminhos do config que o programa lê ou escreve (exceto os que ele apaga)."""
    items: list[tuple[str, Any]] = []
    for name, value in vars(schema.paths).items():
        if value is not None and not name.startswith("bin_"):
            items.append((f"paths.{name}", value))
    for section, names in (
        ("ports", ("source_dir", "output_dir")),
        ("compare", ("source_a", "source_b")),
        ("compress", ("output_dir",)),
    ):
        obj = getattr(schema, section, None)
        for name in names:
            value = getattr(obj, name, None) if obj is not None else None
            if value:
                items.append((f"{section}.{name}", value))
    return items
