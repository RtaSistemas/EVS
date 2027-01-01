"""
Prévia de preset para o painel (EVS-WO-003 T11). Sem FastAPI aqui: só a lógica.

- Só pastas conhecidas do config (FOLDER_KEYS) e caminhos relativos dentro dela
  (core.paths.ensure_within): nada de "..", caminho absoluto ou link para fora.
- "Antes" e "depois" vão para `<base_dir>/.cache/previews/`, com nome gerado; o
  painel só pede por esse nome. Nada é escrito fora do cache.
- O cache guarda no máximo CACHE_FILES arquivos (os pares mais velhos saem inteiros).
"""

from __future__ import annotations

import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any

from emupipeline.core import imaging, presets
from emupipeline.core.hashing import text_sha256
from emupipeline.core.paths import UnsafePathError, ensure_within, walk_files

FOLDER_KEYS = ("images", "images_inbox")
EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
CACHE_FILES = 40
LIST_LIMIT = 500
_NAME = re.compile(r"^[0-9a-f]{16}-(before|after)\.(png|jpe?g|webp|gif|bmp)$")


class PreviewError(ValueError):
    """Pedido recusado; `status` é o código HTTP sugerido."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def cache_dir(cfg: Any) -> Path:
    """Pasta do cache de prévias."""
    return Path(cfg.base_dir) / ".cache" / "previews"


def folder_for(cfg: Any, key: str) -> Path:
    """A pasta `paths.<key>` do config, se a chave for conhecida e a pasta existir."""
    if key not in FOLDER_KEYS:
        raise PreviewError(f"Unknown folder: {key}. Use {', '.join(FOLDER_KEYS)}.")
    raw = cfg.get("paths", key)
    folder = Path(str(raw)).expanduser() if raw else None
    if folder is None or not folder.is_dir():
        raise PreviewError(f"paths.{key} does not exist.", 404)
    return folder.resolve()


def list_images(cfg: Any, key: str, text: str = "") -> tuple[list[str], int]:
    """Até LIST_LIMIT imagens da pasta com `text` no caminho (relativo), e o total delas."""
    wanted = text.strip().casefold()
    folder = folder_for(cfg, key)
    found = sorted(
        p.relative_to(folder).as_posix() for p in walk_files(folder) if p.suffix.lower() in EXTS
    )
    found = [rel for rel in found if wanted in rel.casefold()]
    return found[:LIST_LIMIT], len(found)


def make_preview(cfg: Any, key: str, image: str, preset: str) -> dict[str, str]:
    """Gera antes/depois no cache e devolve os nomes."""
    folder = folder_for(cfg, key)
    if "\x00" in image:
        raise PreviewError("The path is not valid.")
    src = folder / image  # absoluto ou com ".." que saia da pasta: ensure_within recusa
    try:
        ensure_within(folder, src.resolve(), key=f"paths.{key}")
    except UnsafePathError as exc:
        raise PreviewError(str(exc)) from None
    if not src.is_file() or src.suffix.lower() not in EXTS:
        raise PreviewError("Cannot find the picture.", 404)
    try:
        chain = presets.resolve(preset)
    except ValueError as exc:
        raise PreviewError(str(exc)) from None

    cache = cache_dir(cfg)
    cache.mkdir(parents=True, exist_ok=True)
    stat = src.stat()
    # A receita entra na chave: mudar um preset do usuário muda a prévia.
    key_text = f"{src}|{stat.st_mtime_ns}|{stat.st_size}|{preset}|{' '.join(chain.args())}"
    ident = text_sha256(key_text)[:16]
    ext = src.suffix.lower().lstrip(".")
    before, after = cache / f"{ident}-before.{ext}", cache / f"{ident}-after.png"
    # Só serve do cache um par inteiro: um lado que falta faz gerar os dois de novo.
    if not (before.is_file() and after.is_file()):
        shutil.copyfile(src, before)
        try:
            render_into_cache(src, after, chain, fmt="png")
        except PreviewError:
            before.unlink(missing_ok=True)  # sem "depois", o "antes" não serve para nada
            raise
    _prune(cache)
    return {"before": before.name, "after": after.name}


def render_into_cache(src: Path, dest: Path, chain: Any, *, fmt: str) -> None:
    """
    Gera `dest` com o magick sem nunca deixar um arquivo pela metade com o nome final.

    Grava num temporário ao lado e troca de uma vez: dois pedidos ao mesmo tempo ou um
    magick morto no meio não deixam no cache algo que depois seria servido.
    """
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        imaging.apply(src, tmp, chain, fmt=fmt)
        tmp.replace(dest)
    except imaging.NothingLeftError as exc:
        raise PreviewError(
            f"Nothing to show: {exc}. “Apply a preset” skips this picture."
        ) from None
    except imaging.ImagingError as exc:
        raise PreviewError(f"ImageMagick failed: {exc}", 500) from None
    finally:
        tmp.unlink(missing_ok=True)


def _prune(cache: Path) -> None:
    """
    Deixa no cache só os pares mais novos, até CACHE_FILES arquivos (só nomes de prévia).

    Sai o par inteiro: o "antes" é gravado primeiro e é sempre o mais velho; cortar
    arquivo por arquivo deixaria um "depois" cujo "antes" já não existe.
    """
    pairs: dict[str, list[Path]] = {}
    for p in cache.iterdir():
        if _NAME.match(p.name):
            pairs.setdefault(p.name[:16], []).append(p)
    newest_first = sorted(
        pairs.values(), key=lambda files: max(f.stat().st_mtime_ns for f in files), reverse=True
    )
    for old in newest_first[CACHE_FILES // 2 :]:
        for f in old:
            f.unlink(missing_ok=True)


def cached_file(cfg: Any, name: str) -> Path | None:
    """Arquivo do cache pelo nome gerado; qualquer outro nome: None."""
    if not _NAME.match(name):
        return None
    path = cache_dir(cfg) / name
    return path if path.is_file() else None
