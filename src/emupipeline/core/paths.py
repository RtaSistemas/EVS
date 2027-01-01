"""
Guard for the paths of the configuration (EVS-WO-001, T1).

Each path that the user writes goes through these functions:

- `resolve_user_path(base, raw)`: expands `~` and `$VAR`, joins relative paths with `base`, and
  resolves symbolic links. A path has only one meaning.
- `ensure_not_root(target)`: refuses `/` and the home folder. For each input or output folder: it
  can be outside the `base_dir` (example: videos or ROMs on an external disk), but never the root of
  the system or the full home folder.
- `ensure_within(base, target)`: refuses a destination outside `base` or equal to `base`. For
  folders that a step deletes, empties, or makes again.
- `walk_files(root)`: the only way to walk a folder of the user (skips hidden names below the root,
  such as the folder of kept files).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


class UnsafePathError(ValueError):
    """A path of the config points to a place that the program must not change."""

    def __init__(self, key: str, value: object, reason: str) -> None:
        self.key = key
        self.value = value
        self.reason = reason
        super().__init__(f"{key} = {value!r}: {reason}")


def resolve_user_path(base: Path, raw: str | Path) -> Path:
    """`~` and `$VAR` expanded; a relative path becomes `base/raw`; links resolved."""
    p = Path(os.path.expandvars(str(raw))).expanduser()
    if not p.is_absolute():
        p = Path(base).expanduser() / p
    return p.resolve()


def ensure_not_root(target: Path, *, key: str = "path") -> Path:
    """Refuse `/` and the home folder (after the links are resolved)."""
    resolved = Path(target).expanduser().resolve()
    if resolved == Path(resolved.anchor):
        raise UnsafePathError(key, str(target), "is the root of the file system")
    if resolved == Path.home().resolve():
        raise UnsafePathError(key, str(target), "is your full home folder")
    return resolved


def ensure_within(base: Path, target: Path, *, key: str = "path") -> Path:
    """Refuse `target` outside `base` or equal to `base` (after the links are resolved)."""
    resolved = ensure_not_root(target, key=key)
    base_resolved = Path(base).expanduser().resolve()
    if resolved == base_resolved:
        raise UnsafePathError(key, str(target), f"is the base folder ({base_resolved})")
    if base_resolved not in resolved.parents:
        raise UnsafePathError(
            key,
            str(target),
            (f"is not in the base folder ({base_resolved}); the step deletes this folder"),
        )
    return resolved


def walk_files(
    root: Path,
    *,
    recursive: bool = True,
    max_depth: int | None = None,
    include_hidden: bool = False,
    include_links: bool = False,
    on_skip: Callable[[Path], None] | None = None,
) -> Iterator[Path]:
    """
    Files of a folder of the user, sorted (the only scanner, EVS-WO-004 T0).

    Skip each name that starts with `.` **below** `root` (folder of kept files, `.git`, hidden
    files). The path of `root` itself does not count (example: `~/.var/app/…`). It does not go into
    a folder that is a symbolic link.

    `max_depth`: how many levels of subfolders below `root` (0 = only the folder; None = no limit).
    `recursive=False` is the same as 0.

    To check a full folder (example: a pack), `include_hidden=True` does not skip the names with
    `.`. `include_links=True` also gives each symbolic link (to a file, to a folder, or broken), and
    does not follow it, for a caller that refuses links.

    `on_skip` gets each folder that the scan does not go into (hidden, link, below `max_depth`, or
    not readable), to tell the user what was left out.
    """
    limit = 0 if not recursive else max_depth
    base_depth = len(Path(root).parts)

    def unreadable(exc: OSError) -> None:
        if on_skip is not None:
            on_skip(Path(exc.filename))

    for dirpath, dirnames, filenames in os.walk(root, onerror=unreadable):
        here = Path(dirpath)
        depth = len(here.parts) - base_depth
        keep = limit is None or depth < limit
        names = sorted([*filenames, *dirnames])  # a link to a folder comes in dirnames
        shown = [d for d in dirnames if include_hidden or not d.startswith(".")]
        entered = sorted(shown) if keep else []
        if on_skip is not None:
            for name in sorted(dirnames):
                if name not in entered or (here / name).is_symlink():
                    on_skip(here / name)
        dirnames[:] = entered
        for name in names:
            path = here / name
            visible = include_hidden or not name.startswith(".")
            if visible and (path.is_file() or (include_links and path.is_symlink())):
                yield path
