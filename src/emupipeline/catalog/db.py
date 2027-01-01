"""
Banco SQLite do catálogo.

Um arquivo só (`catalog.db`), sem servidor. Pode ser copiado entre máquinas.

Tabelas
-------
device    um aparelho ou disco com nome dado pelo usuário (pc, steamdeck, hd-1…)
volume    uma pasta raiz varrida num dispositivo (identificada pelo UUID do disco)
scan      cada varredura de um volume
file      cada arquivo visto, com tamanho, mtime, tipo e hashes
member    arquivos dentro de zip/7z
file_ref  arquivos citados por .cue/.gdi/.m3u
dat       DATs importados
dat_game  jogos de cada DAT
dat_rom   arquivos esperados de cada jogo, com hashes

Visões
------
content_unit   cada "pedaço de conteúdo" a identificar: membros de arquivos
               compactados e arquivos soltos (menos listas .m3u)
unit_match     unidades que batem com algum arquivo de DAT (por SHA1 ou CRC32+tamanho)
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2

# Migrações: versão → SQL que leva da anterior até ela.
_MIGRATIONS: dict[int, str] = {
    # Índice para ligar faixas ao CUE/GDI/M3U: sem ele cada varredura era quadrática
    # (10 mil arquivos: 10 s; 60 mil: minutos).
    2: "CREATE INDEX IF NOT EXISTS file_ref_path ON file_ref(ref_relpath);",
}

_SCHEMA = """
CREATE TABLE device (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    created_at  REAL NOT NULL
);

CREATE TABLE volume (
    id            INTEGER PRIMARY KEY,
    device_id     INTEGER NOT NULL REFERENCES device(id) ON DELETE CASCADE,
    key           TEXT NOT NULL,          -- "uuid:<UUID>:<pasta no disco>" ou "path:<caminho>"
    uuid          TEXT,
    label         TEXT,
    fs_type       TEXT,
    root          TEXT NOT NULL,          -- caminho absoluto na última varredura
    system_forced TEXT,                   -- sistema fixo (--system) ou NULL
    last_scan_id  INTEGER,
    UNIQUE (device_id, key)
);

CREATE TABLE scan (
    id            INTEGER PRIMARY KEY,
    volume_id     INTEGER NOT NULL REFERENCES volume(id) ON DELETE CASCADE,
    started_at    REAL NOT NULL,
    finished_at   REAL,
    status        TEXT NOT NULL,          -- running | done | failed | cancelled
    files_seen    INTEGER DEFAULT 0,
    files_new     INTEGER DEFAULT 0,
    files_changed INTEGER DEFAULT 0,
    files_removed INTEGER DEFAULT 0,
    bytes_hashed  INTEGER DEFAULT 0,
    errors        INTEGER DEFAULT 0
);

CREATE TABLE file (
    id             INTEGER PRIMARY KEY,
    volume_id      INTEGER NOT NULL REFERENCES volume(id) ON DELETE CASCADE,
    relpath        TEXT NOT NULL,         -- relativo à raiz do volume, com "/" (path_to_db)
    system         TEXT,
    size           INTEGER NOT NULL,
    mtime_ns       INTEGER NOT NULL,
    kind           TEXT NOT NULL,         -- archive | chd | index | playlist | opaque | raw
    crc32          TEXT,
    sha1           TEXT,
    fingerprint    TEXT,                  -- impressão digital rápida (não casa com DAT)
    hash_quality   TEXT NOT NULL,         -- full | header | quick | none
    group_relpath  TEXT,                  -- .cue/.gdi/.m3u que usa este arquivo
    last_seen_scan INTEGER NOT NULL,
    error          TEXT,
    UNIQUE (volume_id, relpath)
);
CREATE INDEX file_sha1 ON file(sha1);
CREATE INDEX file_crc ON file(crc32, size);
CREATE INDEX file_fingerprint ON file(fingerprint);
CREATE INDEX file_system ON file(volume_id, system);

CREATE TABLE member (
    id       INTEGER PRIMARY KEY,
    file_id  INTEGER NOT NULL REFERENCES file(id) ON DELETE CASCADE,
    name     TEXT NOT NULL,
    size     INTEGER NOT NULL,
    crc32    TEXT,
    sha1     TEXT
);
CREATE INDEX member_file ON member(file_id);
CREATE INDEX member_crc ON member(crc32, size);
CREATE INDEX member_sha1 ON member(sha1);

CREATE TABLE file_ref (
    file_id      INTEGER NOT NULL REFERENCES file(id) ON DELETE CASCADE,
    ref_relpath  TEXT NOT NULL
);
CREATE INDEX file_ref_file ON file_ref(file_id);
CREATE INDEX file_ref_path ON file_ref(ref_relpath);

CREATE TABLE dat (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL UNIQUE,    -- um DAT por nome; nova versão substitui
    version      TEXT,
    description  TEXT,
    system       TEXT,
    source_path  TEXT NOT NULL,
    sha256       TEXT NOT NULL,
    imported_at  REAL NOT NULL,
    games        INTEGER NOT NULL,
    roms         INTEGER NOT NULL
);

CREATE TABLE dat_game (
    id           INTEGER PRIMARY KEY,
    dat_id       INTEGER NOT NULL REFERENCES dat(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    description  TEXT,
    cloneof      TEXT,
    is_bios      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX dat_game_dat ON dat_game(dat_id, name);

CREATE TABLE dat_rom (
    id       INTEGER PRIMARY KEY,
    game_id  INTEGER NOT NULL REFERENCES dat_game(id) ON DELETE CASCADE,
    name     TEXT NOT NULL,
    size     INTEGER,
    crc32    TEXT,
    sha1     TEXT,
    md5      TEXT,
    kind     TEXT NOT NULL,               -- rom | disk
    status   TEXT NOT NULL
);
CREATE INDEX dat_rom_game ON dat_rom(game_id);
CREATE INDEX dat_rom_crc ON dat_rom(crc32, size);
CREATE INDEX dat_rom_sha1 ON dat_rom(sha1);

CREATE VIEW content_unit AS
    SELECT f.id AS file_id, f.volume_id, f.system, f.relpath,
           m.name AS name, m.size AS size, m.crc32 AS crc32, m.sha1 AS sha1
      FROM member m JOIN file f ON f.id = m.file_id
    UNION ALL
    SELECT f.id, f.volume_id, f.system, f.relpath,
           f.relpath, f.size, f.crc32, f.sha1
      FROM file f
     WHERE f.kind <> 'playlist'
       AND NOT EXISTS (SELECT 1 FROM member m WHERE m.file_id = f.id);

CREATE VIEW unit_match AS
    SELECT u.*, r.id AS dat_rom_id
      FROM content_unit u JOIN dat_rom r ON r.sha1 = u.sha1
     WHERE u.sha1 IS NOT NULL
    UNION
    SELECT u.*, r.id
      FROM content_unit u JOIN dat_rom r ON r.crc32 = u.crc32 AND r.size = u.size
     WHERE u.crc32 IS NOT NULL;
"""


def path_to_db(path: str) -> str | bytes:
    """
    Caminho (ou nome) como o catálogo guarda: texto, ou os bytes do nome se não é UTF-8.

    Nome gravado em Latin-1 num HD antigo chega do sistema como surrogate (\\udce9), que o
    SQLite recusa. Os bytes originais vão como BLOB na mesma coluna: sem perda, sem
    ambiguidade com um nome que tenha "\\xe9" escrito, e a próxima varredura gera os mesmos
    bytes e acha a mesma linha (UNIQUE e "=" comparam BLOB com BLOB).
    """
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return os.fsencode(path)
    return path


def path_from_db(value: str | bytes) -> str:
    """O inverso de `path_to_db`: BLOB volta ao nome do sistema (com surrogates)."""
    return os.fsdecode(value) if isinstance(value, bytes) else value


class CatalogError(RuntimeError):
    """Problema com o arquivo do catálogo."""


def configured_db_path(cfg: Any) -> Path:
    """O catálogo da configuração: `paths.catalog_db` ou `<base_dir>/output/catalog.db`."""
    configured = cfg.get("paths", "catalog_db")
    return Path(str(configured)) if configured else Path(cfg.base_dir) / "output" / "catalog.db"


def connect(path: str | Path, *, create: bool = True) -> sqlite3.Connection:
    """
    Abre o catálogo e cria as tabelas se for um arquivo novo.

    Raises:
        CatalogError: arquivo não existe (com create=False), não é um catálogo
            ou foi criado por uma versão mais nova do EmuPipeline.
    """
    path = Path(path)
    if not path.exists():
        if not create:
            raise CatalogError(f"Cannot find the catalog: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA synchronous = NORMAL")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise CatalogError(f"{path} is not a valid SQLite database: {exc}") from exc

    if version == 0:
        tables = conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
        if tables:
            conn.close()
            raise CatalogError(
                f"{path} is a SQLite database, but it is not an EmuPipeline catalog."
            )
        with conn:
            conn.executescript(_SCHEMA)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif version < SCHEMA_VERSION:
        with conn:
            for step in range(version + 1, SCHEMA_VERSION + 1):
                conn.executescript(_MIGRATIONS[step])
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif version > SCHEMA_VERSION:
        conn.close()
        raise CatalogError(
            f"A newer version of EmuPipeline made {path} (schema {version}; this version "
            f"reads up to {SCHEMA_VERSION})."
        )
    return conn
