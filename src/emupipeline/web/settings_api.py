"""
Configurações no painel (EVS-WO-006): ler, gravar, histórico e escolher pasta.

Sem FastAPI aqui: cada função devolve `(status HTTP, corpo)` ou só o corpo, e o
`server.py` só faz a rota. A validação é a do carregamento (`core.config.parse`):
o que o terminal recusa, o painel recusa igual, campo a campo.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from emupipeline.core import settings
from emupipeline.core.config import parse
from emupipeline.core.config_schema import ConfigError, ConfigSchema


def _schema() -> dict[str, Any]:
    return ConfigSchema.model_json_schema(by_alias=True)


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
        schema, *_ = parse(rev.data, "configuração")  # pragma: no mutate — só na mensagem do SystemExit  # fmt: skip
        body["effective"] = schema.model_dump(mode="json", by_alias=True)  # pragma: no mutate — o mode ignora maiúsculas e valor desconhecido  # fmt: skip
    except ConfigError as exc:  # gravada por uma versão do programa que aceitava outra coisa
        body["error"] = [e.as_dict() for e in exc.errors]
    return body


def save(values: dict[str, Any], expected: int | None) -> tuple[int, dict[str, Any]]:
    """Grava uma versão nova (200), recusa campo a campo (422) ou avisa conflito (409)."""
    try:
        rev = settings.save(values, source="painel", expected=expected)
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


def list_dirs(raw: str) -> tuple[int, dict[str, Any]]:
    """Subpastas visíveis de uma pasta (absoluta; vazio = a home)."""
    path = Path(raw).expanduser() if raw else Path.home()
    if not path.is_absolute():
        return 400, {"detail": "use um caminho absoluto"}
    path = path.resolve()
    if not path.is_dir():
        return 404, {"detail": f"pasta não encontrada: {path}"}
    try:
        dirs = sorted(
            (e.name for e in path.iterdir() if e.is_dir() and not e.name.startswith(".")),
            key=str.casefold,
        )
    except OSError as exc:
        return 403, {"detail": f"sem acesso a {path}: {exc.strerror}"}
    return 200, {"path": str(path), "parent": str(path.parent), "dirs": dirs}
