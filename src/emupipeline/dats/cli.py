"""
`emupipeline dats …` — download and check DATs (EVS-WO-008, D25).

    emupipeline dats list [source]                  sources, or the names that a source offers
    emupipeline dats fetch <source> [name …]        downloads (without a name: the default)
    emupipeline dats fetch <source> --match TEXT    downloads all the names that contain TEXT (up to 25)
    emupipeline dats status                         what was downloaded, and if the file is the same
    emupipeline dats check [source]                 do the sources answer with what is expected?
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from emupipeline.core import runlock
from emupipeline.core.progress import human_size
from emupipeline.dats import manifest, store

MAX_MATCH = 25


class _Refused(Exception):
    """Request that cannot be done (exit with code 2)."""


def build_parser() -> argparse.ArgumentParser:
    """Parser of `emupipeline dats`."""
    parser = argparse.ArgumentParser(
        prog="emupipeline dats",
        description=(
            "Downloads the DATs (FBNeo, MAME, libretro), checks that they are DATs, "
            "and keeps the versions."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("list", help="The sources, or the names that one source has")
    p.add_argument("source", nargs="?")
    p = sub.add_parser("fetch", help="Download DATs from a source")
    p.add_argument("source")
    p.add_argument("names", nargs="*", metavar="name")
    p.add_argument(
        "--match",
        metavar="TEXT",
        help=(f"Download the names that contain TEXT (up to {MAX_MATCH})"),
    )
    sub.add_parser("status", help="The downloaded files, and if each file is still the same")
    p = sub.add_parser("check", help="Check that the sources answer")
    p.add_argument("source", nargs="?")
    return parser


def _sources(wanted: str | None) -> list[manifest.DatSource]:
    return [manifest.get_source(wanted)] if wanted else list(manifest.SOURCES)


def _cmd_list(args: argparse.Namespace) -> int:
    if args.source:
        for name in store.list_remote(manifest.get_source(args.source)):
            print(name)
        return 0
    for s in manifest.SOURCES:
        print(f"  {s.id:<9} {s.label:<20} {s.kind:<14} {s.location}")
        if s.default_names:
            print(f"  {'':<9} default: {', '.join(s.default_names)}")
        print(f"  {'':<9} {s.note}")
    print("\n  Names of a source: emupipeline dats list <source>")
    return 0


def _names(
    args: argparse.Namespace, dats: store.DatStore, source: manifest.DatSource
) -> list[str | None]:
    names: list[str | None] = list(args.names)
    if args.match:
        remote = store.list_remote(source)
        hits = [n for n in remote if args.match.lower() in n.lower()]
        if not hits:
            raise _Refused(
                f"no name contains {args.match!r} (see: emupipeline dats list {source.id})"
            )
        if len(hits) > MAX_MATCH:
            raise _Refused(
                f"{len(hits)} files match {args.match!r}; the maximum is {MAX_MATCH} at a "
                "time: use a more exact text or give the names"
            )
        names += hits
    return names or [None]


def _print_result(result: store.FetchResult) -> None:
    where = f"{result.source}/{result.name}"
    if result.status == "unchanged":
        print(f"= no change: {where}")
        return
    verb = "new" if result.status == "new" else "updated"
    e = result.entry
    print(
        f"✓ {verb}: {where}  ({e['games']} games, version {e['dat_version'] or '?'}, "
        f"{human_size(e['size'])})"
    )
    if result.status == "updated":
        print("    the version before it is in versions/, in the same folder")


def _cmd_fetch(args: argparse.Namespace, dats: store.DatStore, base: Path) -> int:
    source = manifest.get_source(args.source)
    names = _names(args, dats, source)
    failed = False
    last: store.FetchResult | None = None
    with runlock.hold(base, "download of DATs"):
        for name in names:
            try:
                last = dats.fetch(source, name)
            except store.DatError as exc:
                print(f"✗ {name or source.id}: {exc}", file=sys.stderr)
                failed = True
                continue
            except OSError as exc:  # no space: the next one would also fail
                print(f"✗ {name or source.id}: {exc}", file=sys.stderr)
                return 2
            _print_result(last)
    if last is not None and not failed:
        print(
            f"\n  To use it: set paths.dat_file to {last.path}\n  (Settings, or: emupipeline "
            "config set paths.dat_file=<path>)"
        )
    return 2 if failed else 0


def _cmd_status(dats: store.DatStore) -> int:
    rows = dats.status()
    if not rows:
        print("No DAT is downloaded yet. Use: emupipeline dats fetch <source>")
        return 0
    print(f"  {'SOURCE':<9} {'STATUS':<10} {'GAMES':>7}  {'VERSION':<14} {'DOWNLOADED':<21} FILE")
    for r in rows:
        print(
            f"  {r.source:<9} {r.state:<9} {r.games:>7}  {r.dat_version:<14} {r.fetched_at:<21} {r.name}"
        )
    for r in rows:
        if r.detail:
            print(f"  ! {r.name}: {r.detail}")
    return 0 if all(r.state == "ok" for r in rows) else 1


def _cmd_check(args: argparse.Namespace) -> int:
    ok = True
    for source in _sources(args.source):
        row = store.check(source)
        print(f"{'✓' if row.ok else '✗'} {row.source:<9} {row.detail}")
        ok = ok and row.ok
    return 0 if ok else 1


def _run(args: argparse.Namespace) -> int:
    from emupipeline.core.config import get_config

    if args.command == "list":  # it only asks the source: it needs no configuration
        return _cmd_list(args)
    if args.command == "check":
        return _cmd_check(args)
    cfg = get_config()
    dats = store.DatStore(store.dats_root(cfg))
    if args.command == "fetch":
        return _cmd_fetch(args, dats, Path(cfg.base_dir))
    return _cmd_status(dats)


def main(argv: list[str] | None = None) -> int:
    """Run `emupipeline dats …`. Return the exit code."""
    from emupipeline.core.config import NotConfigured

    args = build_parser().parse_args(argv)
    try:
        return _run(args)
    except NotConfigured as exc:
        print(f"✗ {exc}", file=sys.stderr)
    except KeyError as exc:
        print(f"✗ {exc.args[0]}", file=sys.stderr)
    except (_Refused, store.DatError, runlock.RunInProgress, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
    return 2
