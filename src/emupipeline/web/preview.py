"""
Preview of a preset for the panel (EVS-WO-003 T11). No FastAPI here: only the logic.

- Only known folders of the config (FOLDER_KEYS) and relative paths in them
  (core.paths.ensure_within): no "..", absolute path, or link to outside.
- "Before" and "after" go to `<base_dir>/.cache/previews/`, with a generated name; the panel asks
  only for this name. Nothing is written outside the cache.
- The cache keeps CACHE_FILES files at most (the oldest pairs go out complete).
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
    """Refused request; `status` is the recommended HTTP code."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def cache_dir(cfg: Any) -> Path:
    """Folder of the cache of previews."""
    return Path(cfg.base_dir) / ".cache" / "previews"


def folder_for(cfg: Any, key: str) -> Path:
    """The folder `paths.<key>` of the config, if the key is known and the folder exists."""
    if key not in FOLDER_KEYS:
        raise PreviewError(f"Unknown folder: {key}. Use {', '.join(FOLDER_KEYS)}.")
    raw = cfg.get("paths", key)
    folder = Path(str(raw)).expanduser() if raw else None
    if folder is None or not folder.is_dir():
        raise PreviewError(f"paths.{key} does not exist.", 404)
    return folder.resolve()


def list_images(cfg: Any, key: str, text: str = "") -> tuple[list[str], int]:
    """Up to LIST_LIMIT pictures of the folder with `text` in the (relative) path, and their total."""
    wanted = text.strip().casefold()
    folder = folder_for(cfg, key)
    found = sorted(
        p.relative_to(folder).as_posix() for p in walk_files(folder) if p.suffix.lower() in EXTS
    )
    found = [rel for rel in found if wanted in rel.casefold()]
    return found[:LIST_LIMIT], len(found)


def make_preview(cfg: Any, key: str, image: str, preset: str) -> dict[str, str]:
    """Make before/after in the cache and return the names."""
    folder = folder_for(cfg, key)
    if "\x00" in image:
        raise PreviewError("The path is not valid.")
    src = (
        folder / image
    )  # absolute, or with ".." that goes out of the folder: ensure_within refuses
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
    # The recipe goes into the key: a change of a preset of the user changes the preview.
    key_text = f"{src}|{stat.st_mtime_ns}|{stat.st_size}|{preset}|{' '.join(chain.args())}"
    ident = text_sha256(key_text)[:16]
    ext = src.suffix.lower().lstrip(".")
    before, after = cache / f"{ident}-before.{ext}", cache / f"{ident}-after.png"
    # Only a complete pair comes from the cache: if one side is missing, the two are made again.
    if not (before.is_file() and after.is_file()):
        shutil.copyfile(src, before)
        try:
            render_into_cache(src, after, chain, fmt="png")
        except PreviewError:
            before.unlink(missing_ok=True)  # without the "after", the "before" has no use
            raise
    _prune(cache)
    return {"before": before.name, "after": after.name}


def render_into_cache(src: Path, dest: Path, chain: Any, *, fmt: str) -> None:
    """
    Make `dest` with magick, and never leave a partial file with the final name.

    Write to a temporary file next to it and replace at once. Thus two requests at the same time, or
    a magick killed in the middle, leave nothing in the cache that would later be served.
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
    Keep in the cache only the newest pairs, up to CACHE_FILES files (only names of previews).

    The complete pair goes out. The "before" is written first and is always the oldest; a cut file
    by file would leave an "after" without its "before".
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
    """File of the cache by the generated name; any other name: None."""
    if not _NAME.match(name):
        return None
    path = cache_dir(cfg) / name
    return path if path.is_file() else None
