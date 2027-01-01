"""
Download DATs, check them, and keep versions (EVS-WO-008, D25).

Folder (`paths.dats_dir`, default `<base_dir>/dats`):

    dats.lock.json                    what was downloaded: source, URL, SHA-256, version, date
    <source>/<file>                   the current version (this path goes into paths.dat_file)
    <source>/versions/<name>/<date>-<sha8>.dat    the previous versions (never deleted)

Rules:
- a DAT is accepted only if it is readable as a DAT (`core.dat_parser`) and has one game or more: an
  error page of GitHub never becomes a DAT;
- nothing is overwritten: the version that goes out of use goes to `versions/`;
- the new file is written with a rename in the same folder (atomic), and the `dats.lock.json` also;
  if it fails at any point, what was there does not change;
- the download uses `tools.sources.download_file` (one place only for downloads, D14).
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from emupipeline.core import space
from emupipeline.core.dat_parser import DatParseError, iter_dat, read_header
from emupipeline.core.hashing import file_sha256
from emupipeline.tools.sources import SourceError, download_file, fetch_json, latest_asset

if TYPE_CHECKING:
    from collections.abc import Callable

    from emupipeline.dats.manifest import DatSource

LOCK_FILE = "dats.lock.json"
LOCK_VERSION = 1
MAX_UNZIPPED = 2 * 1024**3  # a listxml of MAME has hundreds of MB; more than this is not a DAT
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ().,'&+_\[\]!~-]*$")
_NAME_MAX = 200
_DAT_SUFFIXES = (".dat", ".xml")
_ROOTS = ("datafile", "mame")


class DatError(RuntimeError):
    """The DAT could not be downloaded or accepted; nothing changed."""


@dataclass(frozen=True, slots=True)
class FetchResult:
    """O que `fetch` fez: new | updated | unchanged."""

    source: str
    name: str
    status: str
    path: Path
    entry: dict[str, Any]


@dataclass(frozen=True, slots=True)
class StatusRow:
    """A recorded DAT, and if the file is still equal to the record."""

    source: str
    name: str
    state: str  # ok | changed | missing | invalid
    dat_version: str
    games: int
    fetched_at: str
    path: Path
    detail: str = ""  # what is incorrect in an invalid record


@dataclass(frozen=True, slots=True)
class CheckRow:
    """If a source answers with what the manifest expects."""

    source: str
    ok: bool
    detail: str


_REQUIRED = ("source", "name", "sha256", "path")
_TEXT = ("dat_version", "fetched_at")


def _entry_problem(entry: object) -> str | None:
    """What prevents the use of a line of the record (None: the line is good)."""
    if not isinstance(entry, dict):
        return "it is not a record"
    for key in _REQUIRED:
        if not isinstance(entry.get(key), str):
            return f"{key} is missing"
    rel = Path(entry["path"])
    if not entry["path"] or rel.is_absolute() or ".." in rel.parts:
        return "the path is not in the folder of the DATs"
    if "games" in entry and type(entry["games"]) is not int:  # bool is not a number of games
        return "games is not a number"
    for key in _TEXT:
        if key in entry and not isinstance(entry[key], str):
            return f"{key} is not text"
    return None


def dats_root(cfg: Any) -> Path:
    """The folder of the DATs: `paths.dats_dir` or `<base_dir>/dats`."""
    configured = cfg.get("paths", "dats_dir")
    return Path(str(configured)) if configured else Path(cfg.base_dir) / "dats"


def _stamp_of(path: Path) -> str:
    """Date of change of `path` in the format of the record (UTC, with Z at the end)."""
    return datetime.fromtimestamp(path.stat().st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _valid_name(name: str) -> str:
    if (
        not name
        or len(name) > _NAME_MAX
        or ".." in name
        or not _NAME.match(name)
        or not name.lower().endswith(_DAT_SUFFIXES)
    ):
        raise DatError(
            f"this name is not valid: {name!r} (letters, numbers, space, and ()[].,'&+_-!~; "
            "it ends in .dat or .xml)"
        )
    return name


# ── what the source offers ────────────────────────────────────────────


def _is_dat_file(entry: Any) -> bool:
    """A line of the list of GitHub: a file with a name that ends with .dat/.xml."""
    name = entry.get("name")
    return bool(
        entry.get("type") == "file"
        and isinstance(name, str)
        and name.lower().endswith(_DAT_SUFFIXES)
    )


def list_remote(source: DatSource) -> list[str]:
    """The names that the source offers (.dat/.xml files of the folder, or the file of the release)."""
    if source.kind == "release-asset":
        found = _latest(source)
        return [found[1]["name"]] if found else []
    url = (
        f"https://api.github.com/repos/{source.location}/contents/{source.folder}?ref={source.ref}"
    )
    try:
        listing = fetch_json(url)
    except SourceError as exc:
        raise DatError(str(exc)) from exc
    if not isinstance(listing, list):
        raise DatError(f"unexpected answer from the GitHub API for {source.location}")
    names = [str(e["name"]) for e in listing if _is_dat_file(e)]
    return sorted(names, key=str.casefold)


def check(source: DatSource) -> CheckRow:
    """Check that the source answers with what the manifest expects."""
    try:
        names = list_remote(source)
    except DatError as exc:
        return CheckRow(source.id, False, str(exc))
    if source.kind == "release-asset":
        found = _latest(source)
        if found is None:
            return CheckRow(source.id, False, f"no file like {source.asset} in the latest releases")
        return CheckRow(source.id, True, f"{names[0]} ({found[0].get('tag_name')})")
    if not source.default_names:
        return CheckRow(source.id, True, f"{len(names)} file(s)")
    if all(n in names for n in source.default_names):
        return CheckRow(source.id, True, f"{len(names)} file(s); the default is in the list")
    return CheckRow(source.id, False, (f"{len(names)} file(s), but the default is not in the list"))


def _latest(source: DatSource) -> tuple[dict[str, Any], dict[str, Any]] | None:
    try:
        return latest_asset(source.location, re.compile(source.asset))
    except SourceError as exc:
        raise DatError(str(exc)) from exc


class DatStore:
    """The DATs downloaded to a folder, with the record `dats.lock.json`."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    # ── record ──────────────────────────────────────────────────────────

    @property
    def lock_path(self) -> Path:
        """The file of the record."""
        return self.root / LOCK_FILE

    def entries(self) -> dict[str, dict[str, Any]]:
        """The record (empty if it does not exist or is not readable)."""
        try:
            data = json.loads(self.lock_path.read_text(encoding="utf-8"))
            entries = data["entries"]
        except (OSError, ValueError, KeyError, TypeError):
            return {}
        return entries if isinstance(entries, dict) else {}

    def _entries_for_writing(self) -> dict[str, dict[str, Any]]:
        """The record to update; a lock that exists but is not readable is refused."""
        if self.unreadable():
            raise DatError(
                f"cannot read {self.lock_path}; repair or delete the file before you download "
                "again."
            )
        return self.entries()

    def unreadable(self) -> bool:
        """Does the record exist, but is not readable (`entries` returns empty)?"""
        if not self.lock_path.exists():
            return False
        try:
            data = json.loads(self.lock_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True
        return not isinstance(data, dict) or not isinstance(data.get("entries"), dict)

    def _write_lock(self, entries: dict[str, dict[str, Any]]) -> None:
        tmp = self.lock_path.with_suffix(".json.tmp")  # pragma: no mutate — the temporary name is replaced soon  # fmt: skip
        body = {"schema_version": LOCK_VERSION, "entries": dict(sorted(entries.items()))}
        tmp.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.lock_path)

    def status(self) -> list[StatusRow]:
        """Each recorded DAT: is the file equal (ok), changed, or missing?"""
        if self.unreadable():
            detail = (
                f"cannot read {self.lock_path}: the downloaded files are not known. Repair or "
                "delete the file and download again; the DATs in the folder are not deleted."
            )
            return [StatusRow("?", LOCK_FILE, "unreadable", "", 0, "", self.lock_path, detail)]
        rows = []
        for key, entry in self.entries().items():
            problem = _entry_problem(entry)
            if problem is not None:
                detail = (
                    f"a record in {LOCK_FILE} is not valid ({problem}); download again with: "
                    "emupipeline dats fetch"
                )
                rows.append(StatusRow("?", key, "not valid", "", 0, "", self.lock_path, detail))
                continue
            path = self.root / entry["path"]
            if not path.is_file():
                state = "missing"
            else:
                state = "ok" if file_sha256(path) == entry["sha256"] else "changed"
            rows.append(
                StatusRow(
                    source=entry["source"],
                    name=entry["name"],
                    state=state,
                    dat_version=entry.get("dat_version", ""),
                    games=int(entry.get("games", 0)),
                    fetched_at=entry.get("fetched_at", ""),
                    path=path,
                )
            )
        return rows

    # ── download ────────────────────────────────────────────────────────────

    def fetch(
        self,
        source: DatSource,
        name: str | None = None,
        *,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> FetchResult:
        """
        Download a DAT from the source, check it, and keep it.

        Raises:
            DatError: incorrect name, network failure, a file that is not a DAT. Nothing changes.
            NotEnoughSpace: the folder of the DATs has no space (with the reserve of the system).
        """
        url, stored, version, announced = self._resolve(source, name)
        self.root.mkdir(parents=True, exist_ok=True)
        # Before the download: the size that the release tells (file of the repository: only the
        # reserve; its size is checked after the download, in _store).
        space.require(self.root, announced)
        with tempfile.TemporaryDirectory(dir=self.root, prefix=".download-") as tmp:
            downloaded = Path(tmp) / "download"
            try:
                download_file(url, downloaded, on_progress=on_progress)
            except SourceError as exc:
                raise DatError(str(exc)) from exc
            payload = downloaded
            if source.kind == "release-asset":
                payload, stored = self._unzip(downloaded, Path(tmp), source.id)
            games, header = self._validate(payload, stored)
            sha = file_sha256(payload)
            size = payload.stat().st_size
            return self._store(source, stored, url, payload, sha, size, games, header, version)

    def _resolve(self, source: DatSource, name: str | None) -> tuple[str, str, str, int]:
        """(URL, kept name, version, known size or 0) of what will be downloaded."""
        if source.kind == "release-asset":
            found = _latest(source)
            if found is None:
                raise DatError(
                    f"no file like {source.asset} in the latest releases of "
                    f"{source.location}; check with: emupipeline dats check"
                )
            release, asset = found
            match = re.compile(source.asset).search(asset["name"])
            version = (match.groupdict().get("version") if match else None) or str(
                release.get("tag_name")
            )
            size = asset.get("size")
            announced = max(size, 0) if type(size) is int else 0
            return str(asset["browser_download_url"]), source.id, version, announced
        chosen = (
            name if name is not None else (source.default_names[0] if source.default_names else "")
        )
        if name is None and not chosen:
            raise DatError(
                f"give the name of the DAT of {source.id} (see: emupipeline dats list {source.id})"
            )
        _valid_name(chosen)
        folder = f"{source.folder}/" if source.folder else ""
        url = f"https://raw.githubusercontent.com/{source.location}/{source.ref}/{folder}{quote(chosen)}"
        return url, chosen, "", 0

    def _unzip(self, archive: Path, into: Path, stem: str) -> tuple[Path, str]:
        """The first .xml/.dat of the zip, extracted with a size limit; and the kept name."""
        try:
            with zipfile.ZipFile(archive) as zf:
                member = next(
                    (
                        i
                        for i in zf.infolist()
                        if not i.is_dir() and i.filename.lower().endswith(_DAT_SUFFIXES)
                    ),
                    None,
                )
                if member is None:
                    raise DatError("the zip has no .xml and no .dat")
                if member.file_size > MAX_UNZIPPED:
                    raise DatError("the file in the zip is too large for a DAT")
                space.require(self.root, member.file_size)  # before it is decompressed
                out = into / "member"  # pragma: no mutate — the temporary name is not visible  # fmt: skip
                # zipfile does not read more than the declared size (and checks the CRC): the limit
                # above, on file_size, is already valid for what comes out of here.
                with zf.open(member) as src, out.open("wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)  # pragma: no mutate — size of the block  # fmt: skip
        except zipfile.BadZipFile as exc:
            raise DatError(f"the zip is not valid: {exc}") from exc
        return out, stem + Path(member.filename).suffix.lower()

    def _validate(self, payload: Path, name: str) -> tuple[int, Any]:
        """(games, header) of a DAT that the reader accepts; if not, DatError."""
        try:
            root = next(ET.iterparse(payload, events=("start",)))[1].tag  # noqa: S314 — downloaded XML, only the root is read; expat does not resolve external entities
            if root not in _ROOTS:
                raise DatError(f"{name}: not a valid DAT (the root is <{root}>)")
            games = sum(1 for _ in iter_dat(payload))
            header = read_header(payload)
        except (ET.ParseError, DatParseError, StopIteration) as exc:
            raise DatError(f"{name}: not a valid DAT ({exc})") from exc
        if games == 0:
            raise DatError(f"{name}: the DAT has no games")
        return games, header

    def _store(  # noqa: PLR0913 — the fields of the record; an object would only move them
        self,
        source: DatSource,
        name: str,
        url: str,
        payload: Path,
        sha: str,
        size: int,
        games: int,
        header: Any,
        version: str,
    ) -> FetchResult:
        key = f"{source.id}/{name}"
        entries = self._entries_for_writing()
        old = entries.get(key)
        if _entry_problem(old) is not None:
            old = None  # pragma: no mutate — damaged record; "" is also false
        folder = self.root / source.id
        current = folder / name
        now = _now()
        # "No change" only if the file on the disk is also the recorded one: a damaged DAT
        # ("changed" in the status) is replaced by the downloaded one.
        on_disk = file_sha256(current) if current.is_file() else None
        if old and old["sha256"] == sha and on_disk == sha:
            entries[key] = {**old, "checked_at": now}
            self._write_lock(entries)
            return FetchResult(source.id, name, "unchanged", current, entries[key])
        space.require(
            self.root, size * 2
        )  # the new one and, if there is one, the one that goes out of use
        folder.mkdir(parents=True, exist_ok=True)  # pragma: no mutate — the root exists already  # fmt: skip
        status = "new"
        if on_disk is not None:
            # What is in place is never overwritten: it goes to versions/, also without a record
            # (deleted lock) or if it is damaged.
            status = "updated"
            when = (old or {}).get("fetched_at") or _stamp_of(current)
            stamp = when.replace(":", "").replace("-", "")
            kept = (
                folder / "versions" / Path(name).stem / f"{stamp}-{on_disk[:8]}{Path(name).suffix}"
            )
            kept.parent.mkdir(parents=True, exist_ok=True)
            current.replace(kept)  # the version that goes out of use is never deleted
        payload.replace(current)
        entry = {
            "source": source.id,
            "name": name,
            "url": url,
            "sha256": sha,
            "size": size,
            "fetched_at": now,
            "checked_at": now,
            "version": version,
            "dat_name": header.name,
            "dat_version": header.version,
            "games": games,
            "path": f"{source.id}/{name}",
        }
        entries[key] = entry
        self._write_lock(entries)
        return FetchResult(source.id, name, status, current, entry)
