"""
Queries for the summary of the catalog.

A "unit" is each piece of contents that can be identified: a file in a zip/7z, or a loose file (raw
ROM, CHD, RVZ…).

A unit is "identified" when its SHA1, or its CRC32 with the size, agrees with a file of an imported
DAT.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from emupipeline.catalog.db import path_from_db

if TYPE_CHECKING:
    import sqlite3


@dataclass(frozen=True, slots=True)
class VolumeRow:
    """A volume of a device, with the data of its last scan."""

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
    """Counts of a system on a device."""

    device: str
    system: str
    files: int
    bytes: int
    units: int
    identified: int
    quick_only: int  # files with only the quick fingerprint
    errors: int

    @property
    def unidentified(self) -> int:
        """Units that agree with no DAT."""
        return self.units - self.identified


@dataclass(frozen=True, slots=True)
class DatRow:
    """An imported DAT."""

    name: str
    version: str | None
    system: str | None
    games: int
    roms: int


def volumes(conn: sqlite3.Connection) -> list[VolumeRow]:
    """All the volumes, with the current size and the last scan."""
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
    # A folder with a name that is not UTF-8 is a BLOB (db.path_to_db): it becomes a name again.
    return [VolumeRow(**{**dict(r), "root": path_from_db(r["root"])}) for r in rows]


def system_summary(conn: sqlite3.Connection, device: str | None = None) -> list[SystemSummary]:
    """Count of the files and of the identified units, by device and system."""
    where = "WHERE d.name = :device" if device else ""
    rows = conn.execute(
        f"""
        WITH files AS (
            SELECT d.name AS device, coalesce(f.system, '(root)') AS system,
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
            SELECT d.name AS device, coalesce(u.system, '(root)') AS system,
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
        """,  # noqa: S608 — only placeholders and a fixed WHERE; no data of the user in the SQL
        {"device": device},
    ).fetchall()
    return [SystemSummary(**dict(r)) for r in rows]


def dats(conn: sqlite3.Connection) -> list[DatRow]:
    """Imported DATs, by name."""
    rows = conn.execute(
        "SELECT name, version, system, games, roms FROM dat ORDER BY name"
    ).fetchall()
    return [DatRow(**dict(r)) for r in rows]
