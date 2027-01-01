"""
Originais guardados, no painel (EVS-WO-007 T0): listar, restaurar e apagar.

Sem FastAPI aqui; cada função devolve `(status HTTP, corpo)`. O trabalho é do
`core.trash` (o mesmo de `emupipeline trash`): o painel não tem lógica própria
de apagar ou restaurar.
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
    """Execuções que ainda guardam algo (arquivos, apagados de vez ou disco ausente) e os totais."""
    runs = [
        r
        for r in trash.list_runs(base_dir)
        if r.files or r.permanent or r.missing_dirs  # já restaurada: nada ocupa espaço
    ]
    return {
        "runs": [_run(r) for r in runs],
        "total_files": sum(r.files for r in runs),
        "total_bytes": sum(r.bytes for r in runs),
    }


def restore(
    base_dir: Path, run_id: str, *, dry_run: bool, replace_existing: bool
) -> tuple[int, dict[str, Any]]:
    """Devolve os arquivos de uma execução aos lugares de origem.

    O que não voltou por erro vem em `failed` (`source`, `reason`), com status 200: os
    outros arquivos voltaram. Erro de disco fora de um arquivo (ex.: o banco de estado
    sem permissão) vira 500 com a mensagem, não um erro genérico.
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
    """Apaga de vez as execuções com mais de N dias. Zero dia exige `everything`."""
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
