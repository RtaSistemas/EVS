"""Tests for emupipeline.catalog.db."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

import pytest

from emupipeline.catalog.db import SCHEMA_VERSION, CatalogError, connect

if TYPE_CHECKING:
    from pathlib import Path


class TestConnect:
    def test_creates_schema_and_folders(self, tmp_path: Path) -> None:
        path = tmp_path / "sub" / "catalog.db"
        conn = connect(path)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert {"device", "volume", "file", "member", "dat_rom", "unit_match"} <= tables
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        conn.close()

    def test_reopen_keeps_data(self, tmp_path: Path) -> None:
        path = tmp_path / "c.db"
        with connect(path) as conn:
            conn.execute("INSERT INTO device (name, created_at) VALUES ('pc', 0)")
        conn.close()
        conn = connect(path, create=False)
        assert conn.execute("SELECT name FROM device").fetchone()[0] == "pc"
        conn.close()

    def test_missing_file_without_create(self, tmp_path: Path) -> None:
        with pytest.raises(CatalogError, match="Cannot find"):
            connect(tmp_path / "nope.db", create=False)

    def test_foreign_sqlite_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "other.db"
        other = sqlite3.connect(path)
        other.execute("CREATE TABLE x (a)")
        other.commit()
        other.close()
        with pytest.raises(CatalogError, match="not an EmuPipeline catalog"):
            connect(path)

    def test_newer_schema_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "new.db"
        connect(path).close()
        raw = sqlite3.connect(path)
        raw.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
        raw.close()
        with pytest.raises(CatalogError, match="newer"):
            connect(path)

    def test_group_links_use_an_index(self, conn) -> None:
        """Without an index on file_ref.ref_relpath, each scan was quadratic (10 thousand: 10 s)."""
        plan = conn.execute(
            "EXPLAIN QUERY PLAN SELECT owner.relpath FROM file_ref r"
            " JOIN file owner ON owner.id = r.file_id WHERE r.ref_relpath = ?",
            ("a.bin",),
        ).fetchall()
        assert any("file_ref_path" in str(tuple(row)) for row in plan), plan

    def test_a_version_1_catalog_is_migrated(self, tmp_path: Path) -> None:
        path = tmp_path / "catalog.db"
        connect(path).close()
        raw = sqlite3.connect(path)
        raw.execute("DROP INDEX file_ref_path")
        raw.execute("PRAGMA user_version = 1")
        raw.commit()
        raw.close()
        conn = connect(path)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 2
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert "file_ref_path" in names
        conn.close()

    def test_not_sqlite(self, tmp_path: Path) -> None:
        path = tmp_path / "text.db"
        path.write_text("this is not a database " * 50, encoding="utf-8")
        with pytest.raises(CatalogError, match="SQLite"):
            connect(path)

    def test_deleting_device_cascades(self, conn) -> None:
        with conn:
            conn.execute("INSERT INTO device (id, name, created_at) VALUES (1, 'pc', 0)")
            conn.execute("INSERT INTO volume (id, device_id, key, root) VALUES (1, 1, 'k', '/')")
            conn.execute(
                "INSERT INTO file (volume_id, relpath, size, mtime_ns, kind,"
                " hash_quality, last_seen_scan) VALUES (1, 'a', 1, 1, 'raw', 'none', 1)"
            )
            conn.execute("DELETE FROM device WHERE id = 1")
        assert conn.execute("SELECT count(*) FROM file").fetchone()[0] == 0


class TestPathsInTheDb:
    """A name that is not UTF-8 (latin-1) goes as a BLOB with the original bytes, without loss."""

    def test_utf8_stays_text(self) -> None:
        from emupipeline.catalog.db import path_from_db, path_to_db

        assert path_to_db("psx/Pokémon.bin") == "psx/Pokémon.bin"
        assert path_from_db("psx/Pokémon.bin") == "psx/Pokémon.bin"

    def test_latin1_goes_as_bytes_and_comes_back(self, tmp_path) -> None:
        import os

        from emupipeline.catalog.db import path_from_db, path_to_db

        name = os.fsdecode(b"psx/Pok\xe9mon.bin")
        assert path_to_db(name) == b"psx/Pok\xe9mon.bin"
        assert path_from_db(path_to_db(name)) == name
        # A name that contains "\xe9" as text is not confused with it.
        assert path_to_db("psx/Pok\\xe9mon.bin") == "psx/Pok\\xe9mon.bin"
        conn = connect(tmp_path / "c.db")
        conn.execute("CREATE TEMP TABLE t (p TEXT UNIQUE)")
        conn.execute("INSERT INTO t VALUES (?)", (path_to_db(name),))
        conn.execute("INSERT INTO t VALUES (?)", (path_to_db("psx/Pok\\xe9mon.bin"),))
        (got,) = conn.execute("SELECT p FROM t WHERE p = ?", (path_to_db(name),)).fetchone()
        assert path_from_db(got) == name
