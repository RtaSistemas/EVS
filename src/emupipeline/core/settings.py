"""
Banco de configurações: cada gravação é uma versão (EVS-WO-006, D23).

Mora em `$XDG_CONFIG_HOME/emupipeline/settings.db` (`~/.config/...`), ou onde
`EMUPIPELINE_SETTINGS` mandar. O painel e `emupipeline config` gravam aqui;
`core.config.load_config()` lê a versão mais nova.

- Nada inválido é gravado: `save()` passa por `core.config.parse` (o mesmo schema
  e as mesmas guardas de caminho) e recusa com `InvalidSettings`, campo a campo.
- Restaurar é gravar de novo os dados de uma versão antiga (o histórico só cresce).
- `expected=`: o painel diz qual versão leu; se outra gravação veio antes, `Conflict`.
- Perguntar não cria o banco: sem arquivo, não há configuração.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.config_schema import ConfigError

if TYPE_CHECKING:
    from collections.abc import Iterator

# Formato do banco (PRAGMA user_version). Um banco mais novo que o código é recusado.
DB_VERSION = 1

InvalidSettings = ConfigError  # o mesmo erro do carregamento, com `errors` por campo


class SettingsError(Exception):
    """O banco de configurações não pode ser usado (versão mais nova, sem dados…)."""


class Conflict(SettingsError):
    """Outra gravação veio antes da versão que quem grava tinha lido."""


@dataclass(frozen=True)
class Revision:
    """Uma versão gravada."""

    id: int
    saved_at: str
    source: str
    data: dict[str, Any]
    notes: tuple[str, ...] = ()


def settings_path() -> Path:
    """`EMUPIPELINE_SETTINGS`, ou `$XDG_CONFIG_HOME/emupipeline/settings.db`."""
    env = os.environ.get("EMUPIPELINE_SETTINGS")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg).expanduser() / "emupipeline" / "settings.db"


def schema_version() -> int:
    """Versão do formato dos dados que `save()` grava."""
    from emupipeline.core.config import SCHEMA_VERSION

    return SCHEMA_VERSION


def _check_version(conn: sqlite3.Connection, path: Path) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > DB_VERSION:
        raise SettingsError(
            f"{path} is from a newer version of EmuPipeline (database {version}; this program "
            f"reads up to {DB_VERSION}). Update the program."
        )


@contextmanager
def reading() -> Iterator[sqlite3.Connection | None]:
    """Conexão só de leitura, ou None se o banco não existe (também usada pelos favoritos)."""
    path = settings_path()
    if not path.exists():
        yield None
        return
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        _check_version(conn, path)
        yield conn
    finally:
        conn.close()


@contextmanager
def writing() -> Iterator[sqlite3.Connection]:
    """Conexão numa transação: grava tudo ou nada, um de cada vez."""
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")  # uma gravação por vez
        _check_version(conn, path)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS revision ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " saved_at TEXT NOT NULL,"
            " source TEXT NOT NULL,"
            " data TEXT NOT NULL,"
            " notes TEXT NOT NULL)"
        )
        conn.execute(f"PRAGMA user_version = {DB_VERSION}")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        # Se o próprio BEGIN falhou não há transação: ROLLBACK esconderia a causa.
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _row(row: tuple[Any, ...]) -> Revision:
    return Revision(row[0], row[1], row[2], json.loads(row[3]), tuple(json.loads(row[4])))


_COLUMNS = "SELECT id, saved_at, source, data, notes FROM revision"


def _has_table(conn: sqlite3.Connection) -> bool:
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'revision'"
    ).fetchone()
    return found is not None


def current() -> Revision | None:
    """A versão mais nova, ou None se nada foi gravado."""
    with reading() as conn:
        if conn is None or not _has_table(conn):
            return None
        row = conn.execute(f"{_COLUMNS} ORDER BY id DESC LIMIT 1").fetchone()
        return _row(row) if row else None


def get(revision_id: int) -> Revision:
    """Uma versão pelo número; KeyError se não existe."""
    with reading() as conn:
        row = None
        if conn is not None and _has_table(conn):
            row = conn.execute(f"{_COLUMNS} WHERE id = ?", (revision_id,)).fetchone()
    if row is None:
        raise KeyError(f"version {revision_id} does not exist")
    return _row(row)


def history(limit: int = 50) -> list[Revision]:
    """As versões, da mais nova para a mais antiga."""
    with reading() as conn:
        if conn is None or not _has_table(conn):
            return []
        rows = conn.execute(f"{_COLUMNS} ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_row(r) for r in rows]


def save(data: dict[str, Any], *, source: str, expected: int | None = None) -> Revision:
    """
    Valida e grava uma versão nova.

    Dados sem `schema_version` são da versão atual. `expected`: a versão que quem
    grava leu (0 = nenhuma); se a mais nova for outra, `Conflict`.

    Raises:
        InvalidSettings: algum campo recusado (nada é gravado).
        Conflict: outra gravação veio antes.
    """
    from emupipeline.core.config import parse

    raw = dict(data)
    raw.setdefault("schema_version", schema_version())
    _schema, migrated, notes = parse(raw, "configuration")
    return _store(migrated, source=source, notes=notes, expected=expected)


def _store(
    data: dict[str, Any], *, source: str, notes: list[str], expected: int | None
) -> Revision:
    saved_at = datetime.now(UTC).isoformat(timespec="seconds")
    with writing() as conn:
        if expected is not None:
            row = conn.execute("SELECT MAX(id) FROM revision").fetchone()
            latest = row[0] or 0
            if latest != expected:
                raise Conflict(
                    f"the configuration changed (version {latest}) after you read version "
                    f"{expected}. Load it again and save again."
                )
        cur = conn.execute(
            "INSERT INTO revision (saved_at, source, data, notes) VALUES (?, ?, ?, ?)",
            (saved_at, source, _text(data), _text(notes)),
        )
        new_id = int(cur.lastrowid or 0)  # pragma: no mutate — após um INSERT nunca é None
    return get(new_id)


def _text(value: Any) -> str:
    """JSON legível (acentos como são); Path e afins viram texto."""
    return json.dumps(
        value,
        ensure_ascii=False,  # pragma: no mutate — None é falso como False
        default=str,
    )


def restore(revision_id: int) -> Revision:
    """Grava de novo os dados de uma versão antiga (vira a mais nova)."""
    old = get(revision_id)
    return save(old.data, source=f"restored from version {revision_id}")


def import_file(path: Path) -> Revision:
    """
    Importa um arquivo: JSON exportado ou o config.yaml antigo (que fica intocado).

    Arquivo sem `schema_version` é do formato mais antigo (versão 0), como sempre foi.
    """
    from emupipeline.core.config import parse, read_file

    path = Path(path)
    _schema, migrated, notes = parse(read_file(path), path.name)
    return _store(migrated, source=f"imported from {path}", notes=notes, expected=None)


def export_json(dest: Path) -> Path:
    """Grava a versão mais nova num arquivo JSON (cópia de segurança, outra máquina)."""
    rev = current()
    if rev is None:
        raise SettingsError("nothing to export: there is no saved configuration yet")
    dest = Path(dest)
    dest.write_text(json.dumps(rev.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return dest
