"""
Comparison of two devices: what is missing on each one.

A "game" here is a file of the catalog with what it uses. A CUE/GDI counts with its tracks, and a
zip counts for its contents. The .m3u lists are not games (the discs are compared one by one).

Two games are equal when their contents are equal, with any name or folder. The same name in the
same system with different contents (ISO on one side and CHD on the other, or a different version)
is shown separately: it is not missing, but it is not the same file. If one of the two was not read,
or there is no reading in common, the answer is "not possible to compare", never "different
version".
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from emupipeline.catalog.db import CatalogError, path_from_db
from emupipeline.catalog.identify import QUICK_SPAN
from emupipeline.catalog.systems import system_for_folder

if TYPE_CHECKING:
    import sqlite3

    Content = frozenset[tuple[str, str, int]]

_ROOT = "(root)"  # loose file at the root of the volume, without a system folder


@dataclass(frozen=True, slots=True)
class Game:
    """A game on a device."""

    system: str
    relpath: str
    bytes: int  # with the tracks of the CUE/GDI: what must be copied
    content: Content  # empty: it was not readable (only the name is compared)
    quick: Content = frozenset()  # the same, by the quick fingerprint where it exists
    strong: bool = True  # all with a full hash (or from the index)
    has_quick: bool = True  # each large file has the quick fingerprint
    error: bool = False  # the scan could not read it correctly

    @property
    def key(self) -> tuple[str, str]:
        """System and name without the extension and without uppercase."""
        return self.system, PurePosixPath(self.relpath).stem.casefold()

    def comparable(self, other: Game) -> bool:
        """Is it possible to tell that the contents of the two are different?"""
        if self.error or other.error or not self.content or not other.content:
            return False
        if (self.strong and other.strong) or (self.has_quick and other.has_quick):
            return True
        return _sizes(self) != _sizes(other)


def _sizes(game: Game) -> list[int]:
    return sorted(size for _, _, size in game.content)


@dataclass(slots=True)
class DeviceDiff:
    """Result of the comparison of `left` with `right`."""

    left: str
    right: str
    same: dict[str, int] = field(default_factory=dict)  # system → equal games
    only_left: list[Game] = field(default_factory=list)
    only_right: list[Game] = field(default_factory=list)
    moved: list[tuple[Game, Game]] = field(default_factory=list)  # equal, different name or folder
    versions: list[tuple[Game, Game]] = field(default_factory=list)  # same name, different contents
    unknown: list[tuple[Game, Game]] = field(default_factory=list)  # not possible to compare
    incomplete: list[str] = field(default_factory=list)  # the last scan did not end


def compare(
    conn: sqlite3.Connection,
    left: str,
    right: str,
    system: str | None = None,
    aliases: dict[str, str] | None = None,
) -> DeviceDiff:
    """
    Compare two scanned devices.

    Args:
        conn: open catalog.
        left: name of the first device.
        right: name of the second one.
        system: only this system (accepts the known folder names: "sfc" → snes).
        aliases: folder aliases of the configuration (`catalog.system_aliases`).

    Raises:
        CatalogError: the two are the same, or one of them was never scanned.
    """
    if left == right:
        raise CatalogError("Give two different devices.")
    known = [r["name"] for r in conn.execute("SELECT name FROM device ORDER BY name")]
    for device in (left, right):
        if device not in known:
            raise CatalogError(
                f"The device is not scanned: {device}. Scanned: {', '.join(known) or 'none'}"
            )
    wanted = system_for_folder(system, aliases) if system else None
    ours = _games(conn, left, wanted)
    theirs = _games(conn, right, wanted)
    diff = DeviceDiff(left, right)
    diff.incomplete = [d for d in (left, right) if _unfinished(conn, d)]

    index = _Index(theirs)
    same: Counter[str] = Counter()
    for game in ours:
        twins = index.twins(game)
        homonyms = index.names.get(game.key, [])
        if any(t.key == game.key for t in twins):
            same[game.system] += 1
        elif twins:
            diff.moved.append((game, twins[0]))
        elif homonyms:
            other = next((h for h in homonyms if not game.comparable(h)), homonyms[0])
            (diff.versions if game.comparable(other) else diff.unknown).append((game, other))
        else:
            diff.only_left.append(game)
    diff.same = dict(sorted(same.items()))

    index = _Index(ours)
    diff.only_right = [g for g in theirs if not index.twins(g) and g.key not in index.names]
    return diff


class _Index:
    """The games by contents (hash and quick fingerprint) and by (system, name)."""

    def __init__(self, games: list[Game]) -> None:
        self.contents: dict[Content, list[Game]] = {}
        self.quick: dict[Content, list[Game]] = {}
        self.names: dict[tuple[str, str], list[Game]] = {}
        for game in games:
            self.contents.setdefault(game.content, []).append(game)
            self.quick.setdefault(game.quick, []).append(game)
            self.names.setdefault(game.key, []).append(game)

    def twins(self, game: Game) -> list[Game]:
        """
        The ones with equal contents. The quick fingerprint decides only if one of the two has no
        full hash: it does not see a difference in the middle of the file.
        """
        if not game.content:
            return []
        exact = self.contents.get(game.content, [])
        near = self.quick.get(game.quick, [])
        return exact or [t for t in near if not (game.strong and t.strong)]


def _unfinished(conn: sqlite3.Connection, device: str) -> bool:
    """Did the last scan of a volume of the device not end?"""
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
    """The games of a device (all the volumes), by system and path."""
    rows = conn.execute(
        """
        SELECT f.id, f.volume_id, f.relpath, f.system, f.size, f.kind, f.crc32, f.sha1,
               f.fingerprint, f.error, owner.id AS owner_id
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
            continue  # track: it goes with its CUE/GDI
        name = r["system"] or _ROOT
        if system is not None and name != system:
            continue
        # A CUE counts for its tracks: its text changes with the names of the files.
        parts = tracks.get(r["id"], [])
        files = parts or [r]
        content = {u for p in files for u in members.get(p["id"]) or _unit(p)}
        quick = {u for p in files for u in members.get(p["id"]) or _unit(p, quick=True)}
        size = r["size"] + sum(p["size"] for p in parts)
        games.append(
            Game(
                name,
                path_from_db(r["relpath"]),
                size,
                frozenset(content),
                frozenset(quick),
                strong=not any(kind == "quick" for kind, _, _ in content),
                has_quick=not any(k == "crc32" and n > 2 * QUICK_SPAN for k, _, n in quick),
                error=any(p["error"] for p in [r, *parts]),
            )
        )
    return sorted(games, key=lambda g: (g.system, g.relpath))


def _unit(row: sqlite3.Row, *, quick: bool = False) -> set[tuple[str, str, int]]:
    """
    The identity of the contents of a loose file (empty if it was not read or has 0 bytes).
    With `quick`, the quick fingerprint comes before the full hash.
    """
    if not row["size"]:
        return set()
    if quick and row["fingerprint"]:
        return {("quick", row["fingerprint"], row["size"])}
    if row["crc32"]:
        return {("crc32", row["crc32"], row["size"])}
    if row[
        "sha1"
    ]:  # CHD: the SHA1 of the header is the one of the data, without the size of the file
        return {("sha1", row["sha1"], 0)}
    if row["fingerprint"]:
        return {("quick", row["fingerprint"], row["size"])}
    return set()
