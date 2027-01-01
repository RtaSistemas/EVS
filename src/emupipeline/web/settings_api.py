"""
Configurações no painel (EVS-WO-006): ler, gravar, histórico e escolher pasta.

Sem FastAPI aqui: cada função devolve `(status HTTP, corpo)` ou só o corpo, e o
`server.py` só faz a rota. A validação é a do carregamento (`core.config.parse`):
o que o terminal recusa, o painel recusa igual, campo a campo.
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
    """A versão atual: gravado (`values`), o que vale (`effective`) e o `schema` da tela."""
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
        schema, *_ = parse(rev.data, "configuration")  # pragma: no mutate — só na mensagem do SystemExit  # fmt: skip
        body["effective"] = schema.model_dump(mode="json", by_alias=True)  # pragma: no mutate — o mode ignora maiúsculas e valor desconhecido  # fmt: skip
    except ConfigError as exc:  # gravada por uma versão do programa que aceitava outra coisa
        body["error"] = [e.as_dict() for e in exc.errors]
    return body


def save(values: dict[str, Any], expected: int | None) -> tuple[int, dict[str, Any]]:
    """Grava uma versão nova (200), recusa campo a campo (422) ou avisa conflito (409)."""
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
    """Versões gravadas (sem os valores)."""
    return {"revisions": [_revision_body(r) for r in settings.history()]}


def revision(revision_id: int) -> tuple[int, dict[str, Any]]:
    """Os valores de uma versão."""
    try:
        rev = settings.get(revision_id)
    except KeyError as exc:
        return 404, {"detail": exc.args[0]}
    return 200, {**_revision_body(rev), "values": rev.data}


def restore(revision_id: int) -> tuple[int, dict[str, Any]]:
    """Volta a uma versão antiga (vira a mais nova)."""
    try:
        rev = settings.restore(revision_id)
    except KeyError as exc:
        return 404, {"detail": exc.args[0]}
    except ConfigError as exc:
        return 422, {"errors": [e.as_dict() for e in exc.errors]}
    return 200, _revision_body(rev)


# Onde ficam cartões SD e discos externos (SteamOS/Linux), para atalhos no seletor.
MOUNT_ROOTS = (Path("/run/media"), Path("/mnt"), Path("/media"))
_NAME_MAX = 200


def _folder(raw: str) -> tuple[Path | None, tuple[int, dict[str, Any]] | None]:
    """A pasta absoluta e existente de `raw` (vazio = a home), ou a recusa."""
    if "\x00" in raw:
        return None, (400, {"detail": "the path is not valid"})
    try:
        # `~ninguem` (RuntimeError) e nome longo demais (ENAMETOOLONG) são pedido ruim.
        path = Path(raw).expanduser() if raw else Path.home()
        if not path.is_absolute():
            return None, (400, {"detail": "use an absolute path"})
        path = path.resolve()
        # stat() e não is_dir(): no Python 3.14 is_dir() engole o ENAMETOOLONG.
        try:
            found = stat.S_ISDIR(path.stat().st_mode)
        except (FileNotFoundError, NotADirectoryError):
            found = False  # pragma: no mutate — só lido como booleano
    except (OSError, RuntimeError) as exc:
        return None, (400, {"detail": f"the path is not valid: {exc}"})
    if not found:
        return None, (404, {"detail": f"cannot find the folder: {path}"})
    return path, None


def list_dirs(raw: str, *, files: bool = False, hidden: bool = False) -> tuple[int, dict[str, Any]]:
    """
    Subpastas de uma pasta (absoluta; vazio = a home). Com `files`, também os arquivos
    (seletor de DAT, catver.ini…). Ocultos (nome começa com ponto) só com `hidden`.
    """
    path, refused = _folder(raw)
    if path is None:
        return refused  # type: ignore[return-value]  # — refused existe quando path é None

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
    """Cria uma pasta nova dentro de `parent` (só criar; nunca apaga nem renomeia)."""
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
        return refused  # type: ignore[return-value]  # — refused existe quando base é None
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
    """Atalhos do seletor: a home e cada disco ou cartão montado (um nível)."""
    found = [{"label": "Home", "path": str(home or Path.home())}]
    for root in MOUNT_ROOTS if mounts is None else mounts:
        try:
            volumes = sorted(
                (e for e in root.iterdir() if e.is_dir()), key=lambda e: e.name.casefold()
            )
        except OSError:
            continue  # não existe ou sem acesso
        found += [{"label": v.name, "path": str(v)} for v in volumes]
    return found
