"""
Settings in the panel (EVS-WO-006): read, save, history, and folder selector.

No FastAPI here: each function returns `(HTTP status, body)` or only the body, and `server.py` only
makes the route. The validation is the one of the load (`core.config.parse`): what the terminal
refuses, the panel also refuses, field by field.
"""

from __future__ import annotations

import stat
from pathlib import Path
from typing import Any

from emupipeline.core import settings
from emupipeline.core.config import parse
from emupipeline.core.config_labels import labelled_schema
from emupipeline.core.config_schema import ConfigError


def _schema() -> dict[str, Any]:
    return labelled_schema()


def _revision_body(rev: settings.Revision) -> dict[str, Any]:
    return {
        "revision": rev.id,
        "saved_at": rev.saved_at,
        "source": rev.source,
        "notes": list(rev.notes),
    }


def read() -> dict[str, Any]:
    """The current version: saved (`values`), valid (`effective`), and the `schema` of the screen."""
    rev = settings.current()
    body: dict[str, Any] = {
        "settings_path": str(settings.settings_path()),
        "schema": _schema(),
        "revision": None,
        "values": {},
        "effective": None,
        "error": None,
    }
    if rev is None:
        return body
    body.update(_revision_body(rev))
    body["values"] = rev.data
    try:
        schema, *_ = parse(rev.data, "configuration")  # pragma: no mutate — only in the message of the SystemExit  # fmt: skip
        body["effective"] = schema.model_dump(mode="json", by_alias=True)  # pragma: no mutate — mode ignores uppercase and an unknown value  # fmt: skip
    except ConfigError as exc:  # saved by a version of the program that accepted different values
        body["error"] = [e.as_dict() for e in exc.errors]
    return body


def save(values: dict[str, Any], expected: int | None) -> tuple[int, dict[str, Any]]:
    """Save a new version (200), refuse field by field (422), or tell a conflict (409)."""
    try:
        rev = settings.save(values, source="panel", expected=expected)
    except ConfigError as exc:
        return 422, {"errors": [e.as_dict() for e in exc.errors]}
    except settings.Conflict as exc:
        return 409, {"detail": str(exc)}
    except settings.SettingsError as exc:
        return 500, {"detail": str(exc)}
    return 200, _revision_body(rev)


def history() -> dict[str, Any]:
    """Saved versions (without the values)."""
    return {"revisions": [_revision_body(r) for r in settings.history()]}


def revision(revision_id: int) -> tuple[int, dict[str, Any]]:
    """The values of a version."""
    try:
        rev = settings.get(revision_id)
    except KeyError as exc:
        return 404, {"detail": exc.args[0]}
    return 200, {**_revision_body(rev), "values": rev.data}


def restore(revision_id: int) -> tuple[int, dict[str, Any]]:
    """Go back to an old version (it becomes the newest)."""
    try:
        rev = settings.restore(revision_id)
    except KeyError as exc:
        return 404, {"detail": exc.args[0]}
    except ConfigError as exc:
        return 422, {"errors": [e.as_dict() for e in exc.errors]}
    return 200, _revision_body(rev)


# Where SD cards and external disks are (SteamOS/Linux), for shortcuts in the selector.
MOUNT_ROOTS = (Path("/run/media"), Path("/mnt"), Path("/media"))
_NAME_MAX = 200


def _folder(raw: str) -> tuple[Path | None, tuple[int, dict[str, Any]] | None]:
    """The absolute and existing folder of `raw` (empty = the home), or the refusal."""
    if "\x00" in raw:
        return None, (400, {"detail": "the path is not valid"})
    try:
        # `~nobody` (RuntimeError) and a name that is too long (ENAMETOOLONG) are an incorrect
        # request.
        path = Path(raw).expanduser() if raw else Path.home()
        if not path.is_absolute():
            return None, (400, {"detail": "use an absolute path"})
        path = path.resolve()
        # stat() and not is_dir(): on Python 3.14 is_dir() hides the ENAMETOOLONG.
        try:
            found = stat.S_ISDIR(path.stat().st_mode)
        except (FileNotFoundError, NotADirectoryError):
            found = False  # pragma: no mutate — only read as a boolean
    except (OSError, RuntimeError) as exc:
        return None, (400, {"detail": f"the path is not valid: {exc}"})
    if not found:
        return None, (404, {"detail": f"cannot find the folder: {path}"})
    return path, None


def list_dirs(raw: str, *, files: bool = False, hidden: bool = False) -> tuple[int, dict[str, Any]]:
    """
    Subfolders of a folder (absolute; empty = the home). With `files`, also the files (selector of a
    DAT, catver.ini…). Hidden ones (name that starts with a period) only with `hidden`.
    """
    path, refused = _folder(raw)
    if path is None:
        return refused  # type: ignore[return-value]  # — refused exists when path is None

    def shown(entry: Path) -> bool:
        return hidden or not entry.name.startswith(".")

    try:
        entries = [e for e in path.iterdir() if shown(e)]
    except OSError as exc:
        return 403, {"detail": f"no access to {path}: {exc.strerror}"}
    body: dict[str, Any] = {
        "path": str(path),
        "parent": str(path.parent),
        "dirs": sorted((e.name for e in entries if e.is_dir()), key=str.casefold),
    }
    if files:
        body["files"] = sorted((e.name for e in entries if e.is_file()), key=str.casefold)
    return 200, body


def make_dir(parent: str, name: str) -> tuple[int, dict[str, Any]]:
    """Make a new folder in `parent` (only make; it never deletes or renames)."""
    name = name.strip()
    if (
        not name
        or name in {".", ".."}
        or any(c in name for c in "/\\\x00")
        or len(name) > _NAME_MAX
    ):
        return 400, {"detail": "this name is not valid: use a simple name, without slashes"}
    base, refused = _folder(parent)
    if base is None:
        return refused  # type: ignore[return-value]  # — refused exists when base is None
    target = base / name
    try:
        target.mkdir()
    except FileExistsError:
        return 409, {"detail": f"{target} exists"}
    except OSError as exc:
        return 403, {"detail": f"no permission in {base}: {exc.strerror}"}
    return 200, {"path": str(target)}


def shortcuts(
    home: Path | None = None, mounts: tuple[Path, ...] | None = None
) -> list[dict[str, str]]:
    """Shortcuts of the selector: the home and each mounted disk or card (one level)."""
    found = [{"label": "Home", "path": str(home or Path.home())}]
    for root in MOUNT_ROOTS if mounts is None else mounts:
        try:
            volumes = sorted(
                (e for e in root.iterdir() if e.is_dir()), key=lambda e: e.name.casefold()
            )
        except OSError:
            continue  # does not exist, or no access
        found += [{"label": v.name, "path": str(v)} for v in volumes]
    return found
