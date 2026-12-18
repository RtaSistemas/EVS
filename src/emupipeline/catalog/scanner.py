"""
Varredura de uma pasta de ROMs para o catálogo.

Só lê os arquivos do usuário. Só grava no catalog.db.

Varredura incremental: um arquivo com o mesmo tamanho e a mesma data de
modificação da última vez não é lido de novo. Na segunda varredura de um
disco grande, quase nada é relido.

Arquivos que sumiram desde a última varredura completa saem do catálogo.
Uma varredura interrompida (Ctrl+C) não remove nada, nem uma que não achou
arquivo nenhum num volume que já tinha (pasta de rede desmontada).

Uma varredura por catálogo de cada vez (`flock` em `<catalog.db>.lock`): duas ao
mesmo tempo, do terminal e do painel, apagavam as linhas uma da outra.
"""

from __future__ import annotations

import fcntl
import os
import posixpath
import re
import stat
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.catalog.db import path_from_db, path_to_db
from emupipeline.catalog.identify import (
    DEFAULT_IGNORE_DIRS,
    DEFAULT_IGNORE_EXTS,
    FileReport,
    identify,
    kind_of,
)
from emupipeline.catalog.systems import detect_roms_root, system_for_folder
from emupipeline.catalog.volume import VolumeInfo, volume_info
from emupipeline.core.progress import printable

if TYPE_CHECKING:
    import logging
    import sqlite3
    from collections.abc import Callable, Iterable, Iterator

MIB = 1024 * 1024
COMMIT_EVERY = 200
PROGRESS_EVERY = 500
# E pelo menos uma linha por minuto: arquivos grandes demoram, e o painel encerra um
# comando calado por muito tempo (web/idle.py).
PROGRESS_EVERY_S = 60.0


class ScanError(RuntimeError):
    """A varredura não pode começar (pasta inexistente, nome de dispositivo vazio…)."""


def _db_file(conn: sqlite3.Connection) -> str:
    """Caminho do arquivo do banco principal ("" para um banco em memória)."""
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main":
            return str(row[2] or "")
    return ""  # pragma: no mutate — sqlite sempre lista "main"


@contextmanager
def scan_lock(conn: sqlite3.Connection) -> Iterator[None]:
    """
    Segura `<catalog.db>.lock` durante a varredura (banco em memória: nada a travar).

    Raises:
        ScanError: outra varredura deste catálogo está rodando.
    """
    db = _db_file(conn)
    if not db:
        yield
        return
    fd = os.open(f"{db}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ScanError(
                "Já há outra varredura deste catálogo em andamento (no terminal ou no "
                "painel). Espere ela terminar e tente de novo."
            ) from None
        yield
    finally:
        os.close(fd)  # fechar libera o flock


def name_matcher(patterns: Iterable[str]) -> Callable[[str], bool]:
    """
    Função que diz se um nome casa com algum padrão (maiúsculas não importam).

    Só `*` (qualquer coisa) e `?` (um caractere) são curingas. Colchetes são texto:
    `*[BIOS]*` é o nome que contém "[BIOS]", não "qualquer B, I, O ou S", que pularia
    quase tudo. Um nome sem curinga casa só com ele mesmo, como antes.
    """
    parts = []
    for pattern in patterns:
        escaped = re.escape(pattern.lower()).replace(r"\*", ".*").replace(r"\?", ".")
        parts.append(f"(?:{escaped})")
    if not parts:
        return lambda name: False
    rx = re.compile("|".join(parts), re.DOTALL)
    return lambda name: rx.fullmatch(name.lower()) is not None


@dataclass
class ScanOptions:
    """Parâmetros de uma varredura."""

    device: str
    root: Path
    system: str | None = None  # força um sistema para todos os arquivos
    force_full: bool = False  # hash completo mesmo de arquivos grandes
    rescan: bool = False  # relê todos os arquivos, mesmo os sem mudança
    threads: int = 1
    detect_root: bool = True  # acha Emulation/roms ou roms dentro da pasta dada
    full_hash_max_mb: int = 1024
    aliases: dict[str, str] = field(default_factory=dict)
    ignore_dirs: frozenset[str] = DEFAULT_IGNORE_DIRS
    ignore_exts: frozenset[str] = DEFAULT_IGNORE_EXTS
    ignore_files: tuple[str, ...] = ()  # padrões de nome de arquivo (`*(Beta)*`)
    dry_run: bool = False


@dataclass
class ScanReport:
    """Resultado de uma varredura."""

    device: str
    root: Path
    dry_run: bool
    status: str = "done"  # done | cancelled
    volume_key: str | None = None
    scan_id: int | None = None
    seen: int = 0
    new: int = 0
    changed: int = 0
    unchanged: int = 0
    removed: int = 0
    ignored: int = 0
    errors: int = 0
    hashed_bytes: int = 0
    total_bytes: int = 0
    by_system: Counter[str] = field(default_factory=Counter)
    by_kind: Counter[str] = field(default_factory=Counter)
    error_samples: list[str] = field(default_factory=list)
    walk_errors: int = 0  # pastas que não deu para ler


@dataclass(frozen=True, slots=True)
class _Entry:
    path: Path
    relpath: str
    size: int
    mtime_ns: int
    system: str | None


class Scanner:
    """Varre uma pasta e atualiza o catálogo."""

    def __init__(
        self,
        conn: sqlite3.Connection | None,
        options: ScanOptions,
        logger: logging.Logger,
    ) -> None:
        if not options.device.strip():
            raise ScanError("Dê um nome ao dispositivo (--device).")
        if not options.dry_run and conn is None:
            raise ScanError("Varredura real precisa de um catálogo aberto.")
        self.conn = conn
        self.opts = options
        self.log = logger

    # ── percurso ──────────────────────────────────────────────────────────

    def _system_for(self, relpath: str) -> str | None:
        """Sistema da pasta; pasta com nome que não é UTF-8 vira um rótulo legível (\\xe3)."""
        if self.opts.system:
            system = system_for_folder(self.opts.system, self.opts.aliases)
        else:
            parts = relpath.split("/")
            if len(parts) < 2:
                return None
            system = system_for_folder(parts[0], self.opts.aliases)
        return printable(system)

    def walk(self, root: Path, report: ScanReport) -> Iterator[_Entry]:
        """Arquivos candidatos dentro de `root`, pulando pastas e extensões ignoradas."""
        skip_dir = name_matcher(self.opts.ignore_dirs)
        skip_file = name_matcher(self.opts.ignore_files)

        def unreadable(exc: OSError) -> None:
            # Pasta que não deu para ler (SD falhando, permissão): conta como erro e o
            # fim da varredura não apaga do catálogo o que estava nela.
            report.walk_errors += 1
            self._note_error(report, f"{exc.filename}: {exc.strerror or exc}")

        for dirpath, dirnames, filenames in os.walk(root, onerror=unreadable, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and not skip_dir(d))
            for name in sorted(filenames):
                path = Path(dirpath) / name
                if (
                    name.startswith(".")
                    or path.suffix.lower() in self.opts.ignore_exts
                    or skip_file(name)
                ):
                    report.ignored += 1
                    continue
                try:
                    st = path.lstat()
                except OSError as exc:
                    self._note_error(report, f"{path}: {exc}")
                    continue
                if not stat.S_ISREG(st.st_mode):
                    # Link, FIFO, soquete, dispositivo: ler um FIFO travaria para sempre.
                    report.ignored += 1
                    continue
                # Nome em Latin-1 de uma cópia antiga entra também (db.path_to_db).
                relpath = path.relative_to(root).as_posix()
                yield _Entry(path, relpath, st.st_size, st.st_mtime_ns, self._system_for(relpath))

    # ── execução ──────────────────────────────────────────────────────────

    def run(self) -> ScanReport:
        """
        Faz a varredura.

        Raises:
            ScanError: a pasta não existe.
        """
        root = self.opts.root.expanduser().resolve()
        if not root.is_dir():
            raise ScanError(f"Pasta não encontrada: {root}")
        if self.opts.detect_root and not self.opts.system:
            found = detect_roms_root(root)
            if found != root:
                self.log.info(f"Pasta de ROMs encontrada: {found}")
            root = found

        report = ScanReport(device=self.opts.device, root=root, dry_run=self.opts.dry_run)
        if self.opts.dry_run:
            for entry in self.walk(root, report):
                self._count(report, entry)
            return report

        if self.conn is None:
            raise RuntimeError("estado interno inválido: self.conn é None")
        with scan_lock(self.conn):
            volume_id = self._prepare_volume(root, report)
            try:
                self._scan(root, volume_id, report)
            except KeyboardInterrupt:
                report.status = "cancelled"
                self.conn.commit()
                self.log.warning("Varredura interrompida. Nada foi removido do catálogo.")
            except Exception:
                report.status = "failed"
                self.conn.commit()
                raise
            finally:
                self._finish(volume_id, report)
        return report

    def _count(self, report: ScanReport, entry: _Entry) -> None:
        report.seen += 1
        report.total_bytes += entry.size
        report.by_system[entry.system or "(raiz)"] += 1
        report.by_kind[kind_of(entry.path)] += 1

    def _note_error(self, report: ScanReport, message: str) -> None:
        report.errors += 1
        if len(report.error_samples) < 20:
            report.error_samples.append(message)

    # ── banco ─────────────────────────────────────────────────────────────

    def _prepare_volume(self, root: Path, report: ScanReport) -> int:
        conn = self.conn
        if conn is None:
            raise RuntimeError("estado interno inválido: conn é None")
        info = volume_info(root)
        key = info.key_for(root)
        report.volume_key = key
        with conn:
            conn.execute(
                "INSERT INTO device (name, created_at) VALUES (?, ?) ON CONFLICT(name) DO NOTHING",
                (self.opts.device, time.time()),
            )
            device_id = conn.execute(
                "SELECT id FROM device WHERE name = ?", (self.opts.device,)
            ).fetchone()[0]
            self._migrate_volume_key(conn, device_id, info, root, key)
            conn.execute(
                "INSERT INTO volume (device_id, key, uuid, label, fs_type, root, system_forced)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(device_id, key) DO UPDATE SET uuid = excluded.uuid,"
                " label = excluded.label, fs_type = excluded.fs_type, root = excluded.root,"
                " system_forced = excluded.system_forced",
                (
                    device_id,
                    path_to_db(key),
                    info.uuid,
                    info.label,
                    info.fs_type,
                    path_to_db(str(root)),
                    self.opts.system,
                ),
            )
            volume_id: int = conn.execute(
                "SELECT id FROM volume WHERE device_id = ? AND key = ?",
                (device_id, path_to_db(key)),
            ).fetchone()[0]
            report.scan_id = conn.execute(
                "INSERT INTO scan (volume_id, started_at, status) VALUES (?, ?, 'running')",
                (volume_id, time.time()),
            ).lastrowid
        return volume_id

    @staticmethod
    def _migrate_volume_key(
        conn: sqlite3.Connection, device_id: int, info: VolumeInfo, root: Path, key: str
    ) -> None:
        """
        Volume gravado com a chave antiga (sem FSROOT) passa para a nova, com as linhas.

        Só quando a chave antiga é desta pasta: montagem na raiz do sistema de arquivos
        (o caso comum) ou a mesma pasta da última varredura. A chave antiga de um bind
        mount ou de outro subvolume pode ser de outra pasta: fica como está.
        """
        legacy = info.legacy_key_for(root)
        if legacy is None:
            return
        conn.execute(
            "UPDATE volume SET key = ? WHERE device_id = ? AND key = ? AND (? OR root = ?)"
            " AND NOT EXISTS (SELECT 1 FROM volume WHERE device_id = ? AND key = ?)",
            (
                path_to_db(key),
                device_id,
                path_to_db(legacy),
                info.whole_fs,
                path_to_db(str(root)),
                device_id,
                path_to_db(key),
            ),
        )

    def _scan(self, root: Path, volume_id: int, report: ScanReport) -> None:  # noqa: C901, PLR0912 — função longa já existente; dividir pede testes por ramo (pendente)
        conn = self.conn
        if conn is None:
            raise RuntimeError("estado interno inválido: conn é None")
        if report.scan_id is None:
            raise RuntimeError("estado interno inválido: report.scan_id é None")
        existing: dict[str, sqlite3.Row] = {
            path_from_db(row["relpath"]): row
            for row in conn.execute(
                "SELECT id, relpath, size, mtime_ns, hash_quality, system FROM file"
                " WHERE volume_id = ?",
                (volume_id,),
            )
        }

        work: list[tuple[_Entry, int | None]] = []
        unchanged: list[int] = []
        for entry in self.walk(root, report):
            self._count(report, entry)
            row = existing.get(entry.relpath)
            if row is None:
                work.append((entry, None))
                continue
            same = row["size"] == entry.size and row["mtime_ns"] == entry.mtime_ns
            upgrade = self.opts.force_full and row["hash_quality"] == "quick"
            if same and not upgrade and not self.opts.rescan:
                unchanged.append(row["id"])
                if row["system"] != entry.system:
                    conn.execute(
                        "UPDATE file SET system = ? WHERE id = ?", (entry.system, row["id"])
                    )
            else:
                work.append((entry, row["id"]))

        report.unchanged = len(unchanged)
        for i in range(0, len(unchanged), 500):
            chunk = unchanged[i : i + 500]
            conn.execute(
                f"UPDATE file SET last_seen_scan = ? WHERE id IN ({','.join('?' * len(chunk))})",  # noqa: S608 — só placeholders ? e WHERE fixo; nenhum dado do usuário no SQL
                (report.scan_id, *chunk),
            )
        conn.commit()

        if work:
            self.log.info(f"{len(work)} arquivo(s) para identificar, {len(unchanged)} sem mudança.")
        max_bytes = self.opts.full_hash_max_mb * MIB

        def _identify(item: tuple[_Entry, int | None]) -> FileReport:
            return identify(
                item[0].path, full_hash_max_bytes=max_bytes, force_full=self.opts.force_full
            )

        done = 0
        noted = time.monotonic()
        with ThreadPoolExecutor(max_workers=max(1, self.opts.threads)) as pool:
            for (entry, old_id), result in zip(work, pool.map(_identify, work), strict=True):
                self._store(volume_id, report.scan_id, entry, result)
                if old_id is None:
                    report.new += 1
                else:
                    report.changed += 1
                report.hashed_bytes += result.hashed_bytes
                if result.error:
                    self._note_error(report, f"{entry.relpath}: {result.error}")
                done += 1
                if done % COMMIT_EVERY == 0:
                    conn.commit()
                if done % PROGRESS_EVERY == 0 or time.monotonic() - noted >= PROGRESS_EVERY_S:
                    noted = time.monotonic()
                    self.log.info(
                        f"Identificados {done}/{len(work)} "
                        f"({report.hashed_bytes / MIB:.0f} MB lidos)"
                    )
        conn.commit()

        self._prune_and_link(conn, volume_id, report, had_rows=bool(existing))

    def _prune_and_link(
        self, conn: sqlite3.Connection, volume_id: int, report: ScanReport, *, had_rows: bool
    ) -> None:
        """Tira o que sumiu do volume (se toda pasta foi lida) e liga faixas ao CUE/GDI/M3U."""
        with conn:
            if report.walk_errors:
                # Uma pasta não pôde ser lida: o que "sumiu" pode estar só nela.
                self.log.warning(
                    f"{report.walk_errors} pasta(s) não puderam ser lidas; nada foi removido "
                    "do catálogo nesta varredura."
                )
            elif report.seen == 0 and had_rows:
                # Pasta de rede desmontada ou disco fora: a raiz existe, mas está vazia.
                self.log.warning(
                    f"A pasta {report.root} está vazia, mas o catálogo tinha arquivos dela; "
                    "nada foi removido. Confira se o disco ou a pasta de rede está montado."
                )
            else:
                report.removed = conn.execute(
                    "DELETE FROM file WHERE volume_id = ? AND last_seen_scan <> ?",
                    (volume_id, report.scan_id),
                ).rowcount
            conn.execute(
                "UPDATE file SET group_relpath = ("
                " SELECT owner.relpath FROM file_ref r JOIN file owner ON owner.id = r.file_id"
                " WHERE owner.volume_id = file.volume_id AND r.ref_relpath = file.relpath"
                " LIMIT 1) WHERE volume_id = ?",
                (volume_id,),
            )

    def _store(self, volume_id: int, scan_id: int, entry: _Entry, result: FileReport) -> None:
        conn = self.conn
        if conn is None:
            raise RuntimeError("estado interno inválido: conn é None")
        values: dict[str, Any] = {
            "volume_id": volume_id,
            "relpath": path_to_db(entry.relpath),
            "system": entry.system,
            "size": entry.size,
            "mtime_ns": entry.mtime_ns,
            "kind": result.kind,
            "crc32": result.crc32,
            "sha1": result.sha1,
            "fingerprint": result.fingerprint,
            "hash_quality": result.hash_quality,
            "scan": scan_id,
            "error": printable(result.error) if result.error else None,
        }
        conn.execute(
            "INSERT INTO file (volume_id, relpath, system, size, mtime_ns, kind, crc32, sha1,"
            " fingerprint, hash_quality, last_seen_scan, error)"
            " VALUES (:volume_id, :relpath, :system, :size, :mtime_ns, :kind, :crc32, :sha1,"
            " :fingerprint, :hash_quality, :scan, :error)"
            " ON CONFLICT(volume_id, relpath) DO UPDATE SET system = excluded.system,"
            " size = excluded.size, mtime_ns = excluded.mtime_ns, kind = excluded.kind,"
            " crc32 = excluded.crc32, sha1 = excluded.sha1, fingerprint = excluded.fingerprint,"
            " hash_quality = excluded.hash_quality, last_seen_scan = excluded.last_seen_scan,"
            " error = excluded.error",
            values,
        )
        file_id = conn.execute(
            "SELECT id FROM file WHERE volume_id = ? AND relpath = ?",
            (volume_id, path_to_db(entry.relpath)),
        ).fetchone()[0]
        conn.execute("DELETE FROM member WHERE file_id = ?", (file_id,))
        conn.execute("DELETE FROM file_ref WHERE file_id = ?", (file_id,))
        if result.members:
            conn.executemany(
                "INSERT INTO member (file_id, name, size, crc32, sha1) VALUES (?, ?, ?, ?, ?)",
                [(file_id, path_to_db(m.name), m.size, m.crc32, m.sha1) for m in result.members],
            )
        if result.refs:
            base = posixpath.dirname(entry.relpath)
            conn.executemany(
                "INSERT INTO file_ref (file_id, ref_relpath) VALUES (?, ?)",
                [
                    (file_id, path_to_db(posixpath.normpath(posixpath.join(base, ref))))
                    for ref in result.refs
                ],
            )

    def _finish(self, volume_id: int, report: ScanReport) -> None:
        conn = self.conn
        if conn is None:
            raise RuntimeError("estado interno inválido: conn é None")
        with conn:
            conn.execute(
                "UPDATE scan SET finished_at = ?, status = ?, files_seen = ?, files_new = ?,"
                " files_changed = ?, files_removed = ?, bytes_hashed = ?, errors = ?"
                " WHERE id = ?",
                (
                    time.time(),
                    report.status,
                    report.seen,
                    report.new,
                    report.changed,
                    report.removed,
                    report.hashed_bytes,
                    report.errors,
                    report.scan_id,
                ),
            )
            if report.status == "done":
                conn.execute(
                    "UPDATE volume SET last_scan_id = ? WHERE id = ?", (report.scan_id, volume_id)
                )
