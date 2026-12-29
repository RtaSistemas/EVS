"""
Comparação de dois dispositivos: o que falta em cada um.

Um "jogo" aqui é um arquivo do catálogo com o que ele usa: um CUE/GDI vale com as
faixas dele, um zip vale pelo que tem dentro. Listas .m3u não são jogos (os discos
são comparados um a um).

Dois jogos são iguais quando o conteúdo é igual, seja qual for o nome ou a pasta. O
mesmo nome no mesmo sistema com conteúdo diferente (ISO num lado e CHD no outro, ou
outra versão) é mostrado à parte: não está faltando, mas também não é o mesmo arquivo.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from emupipeline.catalog.db import CatalogError, path_from_db
from emupipeline.catalog.systems import system_for_folder

if TYPE_CHECKING:
    import sqlite3

    Content = frozenset[tuple[str, str, int]]

_ROOT = "(raiz)"  # arquivo solto na raiz do volume, sem pasta de sistema


@dataclass(frozen=True, slots=True)
class Game:
    """Um jogo num dispositivo."""

    system: str
    relpath: str
    bytes: int  # com as faixas do CUE/GDI: o que é preciso copiar
    content: Content  # vazio: não deu para ler (só o nome compara)

    @property
    def key(self) -> tuple[str, str]:
        """Sistema e nome sem extensão nem maiúsculas."""
        return self.system, PurePosixPath(self.relpath).stem.casefold()


@dataclass(slots=True)
class DeviceDiff:
    """Resultado da comparação de `left` com `right`."""

    left: str
    right: str
    same: dict[str, int] = field(default_factory=dict)  # sistema → jogos iguais
    only_left: list[Game] = field(default_factory=list)
    only_right: list[Game] = field(default_factory=list)
    moved: list[tuple[Game, Game]] = field(default_factory=list)  # igual, outro nome ou pasta
    versions: list[tuple[Game, Game]] = field(default_factory=list)  # mesmo nome, outro conteúdo
    incomplete: list[str] = field(default_factory=list)  # a última varredura não terminou


def compare(
    conn: sqlite3.Connection,
    left: str,
    right: str,
    system: str | None = None,
    aliases: dict[str, str] | None = None,
) -> DeviceDiff:
    """
    Compara dois dispositivos já varridos.

    Args:
        conn: catálogo aberto.
        left: nome do primeiro dispositivo.
        right: nome do segundo.
        system: só este sistema (aceita os nomes de pasta conhecidos: "sfc" → snes).
        aliases: apelidos de pasta da configuração (`catalog.system_aliases`).

    Raises:
        CatalogError: os dois são o mesmo, ou um deles nunca foi varrido.
    """
    if left == right:
        raise CatalogError("Informe dois dispositivos diferentes.")
    known = [r["name"] for r in conn.execute("SELECT name FROM device ORDER BY name")]
    for device in (left, right):
        if device not in known:
            raise CatalogError(
                f"Dispositivo não varrido: {device}. Varridos: {', '.join(known) or 'nenhum'}"
            )
    wanted = system_for_folder(system, aliases) if system else None
    ours = _games(conn, left, wanted)
    theirs = _games(conn, right, wanted)
    diff = DeviceDiff(left, right)
    diff.incomplete = [d for d in (left, right) if _unfinished(conn, d)]

    contents, names = _index(theirs)
    same: Counter[str] = Counter()
    for game in ours:
        twins = contents.get(game.content, []) if game.content else []
        homonyms = names.get(game.key, [])
        if any(t.key == game.key for t in twins):
            same[game.system] += 1
        elif twins:
            diff.moved.append((game, twins[0]))
        elif homonyms:
            diff.versions.append((game, homonyms[0]))
        else:
            diff.only_left.append(game)
    diff.same = dict(sorted(same.items()))

    contents, names = _index(ours)
    diff.only_right = [
        g for g in theirs if not (g.content and g.content in contents) and g.key not in names
    ]
    return diff


def _index(
    games: list[Game],
) -> tuple[dict[Content, list[Game]], dict[tuple[str, str], list[Game]]]:
    """Os jogos por conteúdo e por (sistema, nome)."""
    contents: dict[Content, list[Game]] = {}
    names: dict[tuple[str, str], list[Game]] = {}
    for game in games:
        contents.setdefault(game.content, []).append(game)
        names.setdefault(game.key, []).append(game)
    return contents, names


def _unfinished(conn: sqlite3.Connection, device: str) -> bool:
    """A última varredura de algum volume do dispositivo não terminou?"""
    row = conn.execute(
        """
        SELECT count(*) FROM volume v JOIN device d ON d.id = v.device_id
         WHERE d.name = ?
           AND (SELECT status FROM scan s WHERE s.volume_id = v.id ORDER BY s.id DESC LIMIT 1)
               IS NOT 'done'
        """,
        (device,),
    ).fetchone()
    return bool(row[0])


def _games(conn: sqlite3.Connection, device: str, system: str | None) -> list[Game]:
    """Os jogos de um dispositivo (todos os volumes), por sistema e caminho."""
    rows = conn.execute(
        """
        SELECT f.id, f.volume_id, f.relpath, f.system, f.size, f.kind, f.crc32, f.sha1,
               f.fingerprint, owner.id AS owner_id
          FROM file f
          JOIN volume v ON v.id = f.volume_id
          JOIN device d ON d.id = v.device_id
          LEFT JOIN file owner ON owner.volume_id = f.volume_id
               AND owner.relpath = f.group_relpath AND owner.kind = 'index'
         WHERE d.name = ? AND f.kind <> 'playlist'
        """,
        (device,),
    ).fetchall()
    members: dict[int, set[tuple[str, str, int]]] = {}
    for m in conn.execute(
        """
        SELECT m.file_id, m.crc32, m.size
          FROM member m
          JOIN file f ON f.id = m.file_id
          JOIN volume v ON v.id = f.volume_id
          JOIN device d ON d.id = v.device_id
         WHERE d.name = ? AND m.crc32 IS NOT NULL AND m.size > 0
        """,
        (device,),
    ):
        members.setdefault(m["file_id"], set()).add(("crc32", m["crc32"], m["size"]))

    tracks: dict[int, list[sqlite3.Row]] = {}
    for r in rows:
        if r["owner_id"] is not None:
            tracks.setdefault(r["owner_id"], []).append(r)

    games = []
    for r in rows:
        if r["owner_id"] is not None:
            continue  # faixa: vai com o CUE/GDI dela
        name = r["system"] or _ROOT
        if system is not None and name != system:
            continue
        # Um CUE vale pelas faixas: o texto dele muda com o nome dos arquivos.
        parts = tracks.get(r["id"], [])
        content = {u for p in (parts or [r]) for u in members.get(p["id"]) or _unit(p)}
        size = r["size"] + sum(p["size"] for p in parts)
        games.append(Game(name, path_from_db(r["relpath"]), size, frozenset(content)))
    return sorted(games, key=lambda g: (g.system, g.relpath))


def _unit(row: sqlite3.Row) -> set[tuple[str, str, int]]:
    """A identidade do conteúdo de um arquivo solto (vazia se não foi lido ou tem 0 bytes)."""
    if not row["size"]:
        return set()
    if row["crc32"]:
        return {("crc32", row["crc32"], row["size"])}
    if row["sha1"]:  # CHD: o SHA1 do cabeçalho é o dos dados, sem o tamanho do arquivo
        return {("sha1", row["sha1"], 0)}
    if row["fingerprint"]:
        return {("quick", row["fingerprint"], row["size"])}
    return set()
