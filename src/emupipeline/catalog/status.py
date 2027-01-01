"""
Consultas de resumo do catálogo.

"Unidade" é cada pedaço de conteúdo que pode ser identificado: um arquivo
dentro de um zip/7z, ou um arquivo solto (ROM crua, CHD, RVZ…).

Uma unidade é "identificada" quando o SHA1, ou o CRC32 com o tamanho, bate
com algum arquivo de algum DAT importado.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from emupipeline.catalog.db import path_from_db

if TYPE_CHECKING:
    import sqlite3


@dataclass(frozen=True, slots=True)
class VolumeRow:
    """Um volume de um dispositivo, com dados da última varredura."""

    device: str
    root: str
    label: str | None
    uuid: str | None
    files: int
    bytes: int
    last_scan: float | None
    last_status: str | None


@dataclass(frozen=True, slots=True)
class SystemSummary:
    """Contagens de um sistema num dispositivo."""

    device: str
    system: str
    files: int
    bytes: int
    units: int
    identified: int
    quick_only: int  # arquivos só com impressão digital rápida
    errors: int

    @property
    def unidentified(self) -> int:
        """Unidades que não batem com nenhum DAT."""
        return self.units - self.identified


@dataclass(frozen=True, slots=True)
class DatRow:
    """Um DAT importado."""

    name: str
    version: str | None
    system: str | None
    games: int
    roms: int


def volumes(conn: sqlite3.Connection) -> list[VolumeRow]:
    """Todos os volumes, com o tamanho atual e a última varredura."""
    rows = conn.execute(
        """
        SELECT d.name AS device, v.root, v.label, v.uuid,
               (SELECT count(*) FROM file f WHERE f.volume_id = v.id) AS files,
               (SELECT coalesce(sum(size), 0) FROM file f WHERE f.volume_id = v.id) AS bytes,
               s.finished_at AS last_scan, s.status AS last_status
          FROM volume v
          JOIN device d ON d.id = v.device_id
          LEFT JOIN scan s ON s.id = (SELECT max(id) FROM scan WHERE volume_id = v.id)
         ORDER BY d.name, v.root
        """
    ).fetchall()
    # Pasta com nome que não é UTF-8 está como BLOB (db.path_to_db): volta como nome.
    return [VolumeRow(**{**dict(r), "root": path_from_db(r["root"])}) for r in rows]


def system_summary(conn: sqlite3.Connection, device: str | None = None) -> list[SystemSummary]:
    """Contagem de arquivos e de unidades identificadas, por dispositivo e sistema."""
    where = "WHERE d.name = :device" if device else ""
    rows = conn.execute(
        f"""
        WITH files AS (
            SELECT d.name AS device, coalesce(f.system, '(raiz)') AS system,
                   count(*) AS files, sum(f.size) AS bytes,
                   sum(f.hash_quality = 'quick') AS quick_only,
                   sum(f.error IS NOT NULL) AS errors
              FROM file f
              JOIN volume v ON v.id = f.volume_id
              JOIN device d ON d.id = v.device_id
              {where}
             GROUP BY 1, 2
        ),
        units AS (
            SELECT d.name AS device, coalesce(u.system, '(raiz)') AS system,
                   count(*) AS units,
                   sum(EXISTS (SELECT 1 FROM dat_rom r WHERE r.sha1 = u.sha1)
                       OR EXISTS (SELECT 1 FROM dat_rom r
                                   WHERE r.crc32 = u.crc32 AND r.size = u.size)) AS identified
              FROM content_unit u
              JOIN volume v ON v.id = u.volume_id
              JOIN device d ON d.id = v.device_id
              {where}
             GROUP BY 1, 2
        )
        SELECT f.device, f.system, f.files, f.bytes, coalesce(u.units, 0) AS units,
               coalesce(u.identified, 0) AS identified, f.quick_only, f.errors
          FROM files f LEFT JOIN units u ON u.device = f.device AND u.system = f.system
         ORDER BY f.device, f.system
        """,  # noqa: S608 — só placeholders e WHERE fixo; nenhum dado do usuário no SQL
        {"device": device},
    ).fetchall()
    return [SystemSummary(**dict(r)) for r in rows]


def dats(conn: sqlite3.Connection) -> list[DatRow]:
    """DATs importados, por nome."""
    rows = conn.execute(
        "SELECT name, version, system, games, roms FROM dat ORDER BY name"
    ).fetchall()
    return [DatRow(**dict(r)) for r in rows]
