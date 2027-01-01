"""
Favoritos: steps, ordem e opções guardados com um nome.

Moram no banco de configurações (`core.settings`), numa tabela própria: salvar um favorito
não cria versão da configuração, e voltar a uma versão antiga não mexe nos favoritos. O
painel, `emupipeline --favorite` e `emupipeline favorites` usam os mesmos.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from emupipeline.core.settings import reading, writing

if TYPE_CHECKING:
    import sqlite3

MAX_NAME = 60
MAX_THREADS = 64

# Nome do modo (o mesmo do painel) → como a tela o chama.
MODE_LABELS = {"dry-run": "Simulate", "audit": "Audit", "normal": "Run"}


class FavoriteError(Exception):
    """Favorito recusado, ou que não existe."""


class FavoriteExists(FavoriteError):
    """Já há um favorito com este nome (grave com `replace=True`)."""


@dataclass(frozen=True)
class Favorite:
    """Uma execução com nome. `threads=None`: o valor da configuração."""

    name: str
    steps: tuple[str, ...]  # ids, na ordem em que rodam
    mode: str = "dry-run"
    threads: int | None = None
    stop_on_error: bool = True
    reverify: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Representação para JSON (painel)."""
        return {
            "name": self.name,
            "steps": list(self.steps),
            "mode": self.mode,
            "threads": self.threads,
            "stop_on_error": self.stop_on_error,
            "reverify": self.reverify,
        }


def _key(name: str) -> str:
    """Nomes que só diferem em maiúsculas ou na forma do acento são o mesmo favorito."""
    return unicodedata.normalize("NFC", name.strip()).casefold()


_COLUMNS = "SELECT name, steps, mode, threads, stop_on_error, reverify FROM favorite"


def _has_table(conn: sqlite3.Connection) -> bool:
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'favorite'"
    ).fetchone()
    return found is not None


def _row(row: tuple[Any, ...]) -> Favorite:
    return Favorite(row[0], tuple(json.loads(row[1])), row[2], row[3], bool(row[4]), bool(row[5]))


def all_favorites() -> list[Favorite]:
    """Todos, por nome. Perguntar não cria o banco."""
    with reading() as conn:
        if conn is None or not _has_table(conn):
            return []
        rows = conn.execute(f"{_COLUMNS} ORDER BY key").fetchall()
    return [_row(r) for r in rows]


def names() -> list[str]:
    """Os nomes, em ordem."""
    return [f.name for f in all_favorites()]


def get(name: str) -> Favorite:
    """
    Um favorito pelo nome.

    Raises:
        FavoriteError: não existe (a mensagem lista os que existem).
    """
    for fav in all_favorites():
        if _key(fav.name) == _key(name):
            return fav
    saved = ", ".join(names())
    hint = f"Saved favorites: {saved}." if saved else "There are no saved favorites."
    raise FavoriteError(f"the favorite '{name}' does not exist. {hint}")


def step_classes(fav: Favorite) -> list[type]:
    """
    As classes dos steps, na ordem do favorito.

    Raises:
        FavoriteError: cita um step que não existe (de outra versão ou de um plugin).
    """
    from emupipeline.core.registry import autodiscover, get_all_steps

    autodiscover()
    registry = get_all_steps()
    unknown = [s for s in fav.steps if s not in registry]
    if unknown:
        raise FavoriteError(f"this step does not exist: {', '.join(unknown)}")
    return [registry[s] for s in fav.steps]


def _checked(fav: Favorite) -> Favorite:
    """O favorito pronto para gravar, ou FavoriteError com o motivo."""
    name = unicodedata.normalize("NFC", fav.name.strip())
    if not name or not name.isprintable():
        raise FavoriteError("write a name for the favorite (without a line break)")
    if len(name) > MAX_NAME:
        raise FavoriteError(f"the name has {len(name)} letters; the limit is {MAX_NAME}")
    if not fav.steps:
        raise FavoriteError("select one step or more")
    if len(set(fav.steps)) != len(fav.steps):
        raise FavoriteError("a step is in the list two times")
    if fav.mode not in MODE_LABELS:
        raise FavoriteError(f"unknown mode: '{fav.mode}'. Use: {', '.join(MODE_LABELS)}")
    if fav.threads is not None and not 1 <= fav.threads <= MAX_THREADS:
        raise FavoriteError(f"files at the same time: from 1 to {MAX_THREADS}")
    step_classes(fav)
    return replace(fav, name=name)


def save(fav: Favorite, *, replace: bool = False) -> Favorite:
    """
    Confere e grava.

    Raises:
        FavoriteError: nome, step ou opção recusada (nada é gravado).
        FavoriteExists: o nome já existe e `replace` é False.
    """
    fav = _checked(fav)
    with writing() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS favorite ("
            " key TEXT PRIMARY KEY,"
            " name TEXT NOT NULL,"
            " steps TEXT NOT NULL,"
            " mode TEXT NOT NULL,"
            " threads INTEGER,"
            " stop_on_error INTEGER NOT NULL,"
            " reverify INTEGER NOT NULL)"
        )
        old = conn.execute("SELECT name FROM favorite WHERE key = ?", (_key(fav.name),)).fetchone()
        if old is not None and not replace:
            raise FavoriteExists(f"a favorite with the name '{old[0]}' exists")
        conn.execute(
            "INSERT OR REPLACE INTO favorite VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                _key(fav.name),
                fav.name,
                json.dumps(list(fav.steps)),
                fav.mode,
                fav.threads,
                fav.stop_on_error,
                fav.reverify,
            ),
        )
    return fav


def delete(name: str) -> None:
    """Apaga pelo nome; FavoriteError se não existe."""
    fav = get(name)
    with writing() as conn:
        conn.execute("DELETE FROM favorite WHERE key = ?", (_key(fav.name),))
