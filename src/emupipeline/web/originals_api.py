"""
Kept files, in the panel (EVS-WO-007 T0): list, restore, and delete.

No FastAPI here; each function returns `(HTTP status, body)`. `core.trash` does the work (the same
as `emupipeline trash`): the panel has no logic of its own to delete or restore.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from emupipeline.core import runlock, trash
from emupipeline.core.state import StateError

if TYPE_CHECKING:
    from pathlib import Path


def _run(info: trash.RunInfo) -> dict[str, Any]:
    return {
        "run_id": info.run_id,
        "created": info.created,
        "files": info.files,
        "bytes": info.bytes,
        "permanent": info.permanent,
        "folders": [str(d) for d in info.trash_dirs],
        "missing": [str(d) for d in info.missing_dirs],
        "damaged_lines": info.damaged_lines,
    }


def listing(base_dir: Path) -> dict[str, Any]:
    """Runs that still keep something (files, permanently deleted ones, or missing disk) and the
    totals."""
    runs = [
        r
        for r in trash.list_runs(base_dir)
        if r.files or r.permanent or r.missing_dirs  # already restored: nothing uses space
    ]
    return {
        "runs": [_run(r) for r in runs],
        "total_files": sum(r.files for r in runs),
        "total_bytes": sum(r.bytes for r in runs),
    }


def restore(
    base_dir: Path, run_id: str, *, dry_run: bool, replace_existing: bool
) -> tuple[int, dict[str, Any]]:
    """Put the files of a run back in their source places.

    What did not come back because of an error is in `failed` (`source`, `reason`), with the status
    200: the other files came back. A disk error that is not of a file (example: the state database
    without permission) becomes 500 with the message, not a general error.
    """
    try:
        result = trash.restore(base_dir, run_id, dry_run=dry_run, replace_existing=replace_existing)
    except trash.TrashError as exc:
        missing = "Cannot find the run" in str(exc)
        return (404 if missing else 400), {"detail": str(exc)}
    except runlock.RunInProgress as exc:
        return 409, {"detail": str(exc)}
    except StateError as exc:
        return 500, {"detail": str(exc)}
    except OSError as exc:
        return 500, {"detail": f"Disk error in the restore: {exc}"}
    return 200, {**asdict(result), "dry_run": dry_run}


def purge(
    base_dir: Path, older_than_days: float, *, dry_run: bool, everything: bool
) -> tuple[int, dict[str, Any]]:
    """Delete permanently the runs older than N days. Zero days needs `everything`."""
    if older_than_days <= 0 and not everything:
        return 422, {"detail": "To delete all of them, confirm (everything)."}
    try:
        runs = trash.purge(base_dir, older_than_days=older_than_days, dry_run=dry_run)
    except trash.TrashError as exc:
        return 400, {"detail": str(exc)}
    except runlock.RunInProgress as exc:
        return 409, {"detail": str(exc)}
    except StateError as exc:
        return 500, {"detail": str(exc)}
    return 200, {
        "dry_run": dry_run,
        "runs": [_run(r) for r in runs],
        "freed_bytes": sum(r.bytes for r in runs),
    }
