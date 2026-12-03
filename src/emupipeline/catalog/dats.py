"""
Importação de DATs para o catálogo.

Regras:
  - Um DAT por nome (o nome do cabeçalho, ex.: "Nintendo - Game Boy").
  - Importar outra versão do mesmo DAT substitui a anterior.
  - Importar o mesmo arquivo de novo (mesmo SHA-256) não faz nada.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from emupipeline.core.dat_parser import iter_dat, read_header

if TYPE_CHECKING:
    import sqlite3
    from pathlib import Path


@dataclass(frozen=True, slots=True)
class DatImport:
    """Resultado de uma importação."""

    name: str
    version: str
    games: int
    roms: int
    status: str  # imported | replaced | unchanged


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def import_dat(conn: sqlite3.Connection, path: Path, *, system: str | None = None) -> DatImport:
    """
    Importa um DAT XML.

    Raises:
        DatParseError: o arquivo não é um DAT XML válido.
        FileNotFoundError: o arquivo não existe.
    """
    header = read_header(path)
    digest = _sha256(path)
    old = conn.execute(
        "SELECT id, sha256, games, roms FROM dat WHERE name = ?", (header.name,)
    ).fetchone()
    if old is not None and old["sha256"] == digest:
        if system is not None:
            with conn:
                conn.execute("UPDATE dat SET system = ? WHERE id = ?", (system, old["id"]))
        return DatImport(header.name, header.version, old["games"], old["roms"], "unchanged")

    games = roms = 0
    with conn:  # uma transação: ou importa tudo, ou nada
        if old is not None:
            conn.execute("DELETE FROM dat WHERE id = ?", (old["id"],))
        dat_id = conn.execute(
            "INSERT INTO dat (name, version, description, system, source_path, sha256,"
            " imported_at, games, roms) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0)",
            (
                header.name,
                header.version,
                header.description,
                system,
                str(path.resolve()),
                digest,
                time.time(),
            ),
        ).lastrowid
        for game in iter_dat(path):
            game_id = conn.execute(
                "INSERT INTO dat_game (dat_id, name, description, cloneof, is_bios)"
                " VALUES (?, ?, ?, ?, ?)",
                (dat_id, game.name, game.description, game.cloneof, int(game.is_bios)),
            ).lastrowid
            conn.executemany(
                "INSERT INTO dat_rom (game_id, name, size, crc32, sha1, md5, kind, status)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (game_id, r.name, r.size, r.crc32, r.sha1, r.md5, r.kind, r.status)
                    for r in game.roms
                ],
            )
            games += 1
            roms += len(game.roms)
        conn.execute("UPDATE dat SET games = ?, roms = ? WHERE id = ?", (games, roms, dat_id))

    return DatImport(
        header.name, header.version, games, roms, "replaced" if old is not None else "imported"
    )
