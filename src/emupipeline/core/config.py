"""
ConfigLoader — singleton que carrega e valida config.yaml.

Ordem de busca:
  1. Variável de ambiente EMUPIPELINE_CONFIG
  2. Diretório de trabalho atual (CWD/config.yaml)
  3. Diretório raiz do pacote instalado

Paths relativos na seção `paths` são resolvidos contra `global.base_dir`.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

from emupipeline.core.config_schema import ConfigSchema, load_and_validate


class ConfigLoader:
    """Singleton. Importe como: `from emupipeline.core.config import cfg`"""

    _instance: ConfigLoader | None = None
    _schema: ConfigSchema | None
    _path: Path

    def __new__(cls) -> ConfigLoader:
        if cls._instance is None:
            inst = object.__new__(cls)
            inst._schema = None
            inst._load()
            cls._instance = inst
        return cls._instance

    # ------------------------------------------------------------------
    # Carregamento
    # ------------------------------------------------------------------

    def _find_config(self) -> Path:
        env = os.environ.get("EMUPIPELINE_CONFIG")
        if env:
            p = Path(env)
            if p.exists():
                return p
            raise FileNotFoundError(f"EMUPIPELINE_CONFIG aponta para arquivo inexistente: {p}")

        # Só a pasta atual. Antes havia também a raiz do repositório, o que fazia
        # a suíte de testes ler o config.yaml real do desenvolvedor (WO-001 T6).
        candidates = [Path.cwd() / "config.yaml"]
        for c in candidates:
            if c.exists():
                return c

        raise FileNotFoundError(
            "config.yaml não encontrado.\n"
            "Defina EMUPIPELINE_CONFIG=<caminho> ou rode do diretório do projeto."
        )

    def _load(self) -> None:
        path = self._find_config()
        self._path = path.resolve()
        with path.open(encoding="utf-8") as fh:
            raw: dict[str, Any] = yaml.safe_load(fh) or {}

        # Resolve caminhos relativos em `paths` contra base_dir
        base_dir_raw = raw.get("global", {}).get("base_dir", "~/emupipeline")
        base = Path(base_dir_raw).expanduser().resolve()
        paths_raw = raw.get("paths", {})
        for key, val in paths_raw.items():
            if isinstance(val, str) and not val.startswith("/") and not val.startswith("~"):
                paths_raw[key] = str(base / val)

        self._schema = load_and_validate(path, raw)
        _check_safe_paths(self._schema, path)

    # ------------------------------------------------------------------
    # Acesso
    # ------------------------------------------------------------------

    @property
    def schema(self) -> ConfigSchema:
        if self._schema is None:
            raise RuntimeError("estado interno inválido: self._schema é None")
        return self._schema

    def get(self, section: str, key: str | None = None, default: Any = None) -> Any:
        """
        Acesso compatível com a v4.

        cfg.get("global", "threads")  → int
        cfg.get("videos", "crf")      → int
        cfg.get("paths", "dat_file")  → Path
        cfg.get("images")             → sub-objeto com atributos
        """
        schema = self.schema
        section_map: dict[str, Any] = {
            "global": schema.global_,
            "paths": schema.paths,
            "roms": schema.roms,
            "images": schema.images,
            "webp": schema.webp,
            "videos": schema.videos,
            "upscale": schema.upscale,
            "compare": schema.compare,
            "ports": schema.ports,
            "compress": schema.compress,
            "catalog": schema.catalog,
            "safety": schema.safety,
        }
        if section not in section_map:
            return default
        obj = section_map[section]
        if key is None:
            return obj
        # Seção global é mapeada como global_ no schema
        attr = "base_dir" if (section == "global" and key == "base_dir") else key
        return getattr(obj, attr, default)

    @property
    def path(self) -> Path:
        """Caminho absoluto do config.yaml carregado."""
        return self._path

    @property
    def base_dir(self) -> Path:
        base: Path = self.schema.global_.base_dir
        return base

    def reload(self) -> None:
        """Força recarga (útil em testes)."""
        ConfigLoader._instance = None
        self._schema = None
        self._load()
        ConfigLoader._instance = self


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


# Instância global
cfg = ConfigLoader()
