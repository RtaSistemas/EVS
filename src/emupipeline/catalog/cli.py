"""
Command `emupipeline catalog`.

    emupipeline catalog init
    emupipeline catalog import-dat FILE.dat [...] [--system SYS]
    emupipeline catalog scan FOLDER --device NAME [--system SYS] [--full] [--dry-run]
    emupipeline catalog devices
    emupipeline catalog status [--device NAME]
    emupipeline catalog diff DEVICE OTHER [--system SYS] [--csv FILE]

The catalog is in `paths.catalog_db` of the configuration, or in `<base_dir>/output/catalog.db`.
Use `--db` for a different file. Without a configuration, `--db` is mandatory.
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.catalog.identify import DEFAULT_IGNORE_DIRS, DEFAULT_IGNORE_EXTS
from emupipeline.core.progress import human_size, printable

if TYPE_CHECKING:
    from collections import Counter

    from emupipeline.catalog.diff import DeviceDiff, Game
    from emupipeline.catalog.scanner import ScanReport


@dataclass
class _Settings:
    db: Path | None
    full_hash_max_mb: int = 1024
    aliases: dict[str, str] = field(default_factory=dict)
    ignore_dirs: frozenset[str] = DEFAULT_IGNORE_DIRS
    ignore_exts: frozenset[str] = DEFAULT_IGNORE_EXTS
    ignore_files: tuple[str, ...] = ()


def _settings(db_arg: str | None) -> _Settings:
    """
    Read the configuration, if there is one. Without it, use the defaults.

    Raises:
        CatalogError: the configuration exists but is incorrect (or EMUPIPELINE_CONFIG points to a
            file that does not exist); it is not ignored without a message.
    """
    from emupipeline.catalog.db import CatalogError
    from emupipeline.core.config import NotConfigured, get_config
    from emupipeline.core.config_schema import ConfigError

    settings = _Settings(db=Path(db_arg).expanduser() if db_arg else None)
    try:
        cfg = get_config()
    except NotConfigured:
        return settings
    except ConfigError as exc:
        raise CatalogError(f"The configuration is not valid.{exc.code}") from None
    except FileNotFoundError as exc:
        raise CatalogError(str(exc)) from None
    if settings.db is None:
        from emupipeline.catalog.db import configured_db_path

        settings.db = configured_db_path(cfg)
    section = cfg.get("catalog")
    settings.full_hash_max_mb = int(getattr(section, "full_hash_max_mb", 1024))
    settings.aliases = dict(getattr(section, "system_aliases", None) or {})
    extra_dirs = getattr(section, "ignore_dirs", None) or []
    extra_exts = getattr(section, "ignore_extensions", None) or []
    settings.ignore_dirs = _with_exceptions(DEFAULT_IGNORE_DIRS, extra_dirs)
    settings.ignore_exts = _with_exceptions(DEFAULT_IGNORE_EXTS, extra_exts)
    settings.ignore_files = tuple(getattr(section, "ignore_files", None) or ())
    return settings


def _with_exceptions(defaults: frozenset[str], extra: list[str]) -> frozenset[str]:
    """The default list with the entries of the user; `!name` removes a name from the list."""
    names = [e.lower() for e in extra]
    kept = {n[1:] for n in names if n.startswith("!")}
    return (defaults | {n for n in names if not n.startswith("!")}) - kept


def _table(headers: list[str], rows: list[list[Any]], right: set[int] | None = None) -> str:
    right = right or set()
    # A name that is not UTF-8 is escaped (\\xe9) before the measure: the column stays aligned.
    cells = [[printable(str(c)) for c in row] for row in rows]
    widths = [
        max(len(h), *(len(r[i]) for r in cells)) if cells else len(h) for i, h in enumerate(headers)
    ]

    def fmt(row: list[str]) -> str:
        return "  ".join(
            c.rjust(w) if i in right else c.ljust(w)
            for i, (c, w) in enumerate(zip(row, widths, strict=True))
        ).rstrip()

    lines = [fmt(headers), "  ".join("─" * w for w in widths)]
    lines += [fmt(r) for r in cells]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------


def _open(settings: _Settings, *, create: bool = True) -> Any:
    from emupipeline.catalog.db import CatalogError, connect

    if settings.db is None:
        # CatalogError: main() shows the message and ends with 2 (as the others that are "not
        # configured").
        raise CatalogError("Nothing is configured. Give the catalog file with --db.")
    return connect(settings.db, create=create)


def cmd_init(args: argparse.Namespace, settings: _Settings) -> int:
    conn = _open(settings)
    conn.close()
    print(printable(f"The catalog is ready: {settings.db}"))
    return 0


def cmd_import_dat(args: argparse.Namespace, settings: _Settings) -> int:
    from emupipeline.catalog.dats import import_dat
    from emupipeline.core.dat_parser import DatParseError

    conn = _open(settings)
    failed = 0
    for raw in args.files:
        path = Path(raw).expanduser()
        try:
            result = import_dat(conn, path, system=args.system)
        except (DatParseError, OSError) as exc:
            print(printable(f"✗ {path.name}: {exc}"), file=sys.stderr)
            failed += 1
            continue
        label = {
            "imported": "imported",
            "replaced": "replaced the version before it",
            "unchanged": "already imported, no change",
        }[result.status]
        print(
            f"✓ {result.name} {result.version}: {result.games} games, {result.roms} files ({label})"
        )
    conn.close()
    return 1 if failed else 0


_LINKS_SHOWN = 10


def _counts(counter: Counter[str]) -> str:
    """'.png 12, .txt 3', from the most frequent to the least."""
    return ", ".join(f"{name} {n}" for name, n in counter.most_common())


def _print_scan(report: ScanReport, elapsed: float) -> None:
    title = "SIMULATION (nothing was written)" if report.dry_run else f"Scan: {report.status}"
    print(f"\n{title}")
    print(printable(f"  Device      : {report.device}"))
    print(printable(f"  Folder      : {report.root}"))
    if report.volume_key:
        print(printable(f"  Volume      : {report.volume_key}"))
    by = f" ({_counts(report.ignored_by)})" if report.ignored else ""
    print(
        f"  Files       : {report.seen} ({human_size(report.total_bytes)})  ignored: "
        f"{report.ignored}{by}"
    )
    if not report.dry_run:
        print(
            f"  New {report.new} · changed {report.changed} · no change {report.unchanged} · "
            f"removed {report.removed}"
            + (f" · read again after an error {report.retried}" if report.retried else "")
        )
        print(f"  Read        : {human_size(report.hashed_bytes)} in {elapsed:.1f}s")
    if report.by_system:
        print()
        print(
            _table(
                ["System", "Files"],
                [[s, n] for s, n in sorted(report.by_system.items())],
                right={1},
            )
        )


def _print_left_out(report: ScanReport) -> None:
    """What the scan did not read, and why."""
    if report.skipped_dirs:
        print(f"\n  Skipped folders: {_counts(report.skipped_dirs)}")
        name = next((d for d in report.skipped_dirs if not d.startswith(".")), None)
        if name:
            print(f'    Does one of them have games? Put "!{name.lower()}" in catalog.ignore_dirs.')
    if report.unfollowed:
        print(f"\n  {len(report.unfollowed)} link(s) not followed:")
        for rel, why in report.unfollowed[:_LINKS_SHOWN]:
            print(printable(f"    - {rel}: {why}"))
        if len(report.unfollowed) > _LINKS_SHOWN:
            print(f"    … and {len(report.unfollowed) - _LINKS_SHOWN} more")
    if report.errors:
        print(f"\n  {report.errors} problem(s). The first ones:")
        for msg in report.error_samples[:10]:
            print(printable(f"    - {msg}"))


def cmd_scan(args: argparse.Namespace, settings: _Settings) -> int:
    from emupipeline.catalog.scanner import ScanError, Scanner, ScanOptions
    from emupipeline.core.logger import setup_logger

    options = ScanOptions(
        device=args.device,
        root=Path(args.path),
        system=args.system,
        force_full=args.full,
        rescan=args.rescan,
        threads=args.threads,
        detect_root=not args.no_detect_root,
        full_hash_max_mb=settings.full_hash_max_mb,
        aliases=settings.aliases,
        ignore_dirs=settings.ignore_dirs,
        ignore_exts=settings.ignore_exts,
        ignore_files=settings.ignore_files,
        dry_run=args.dry_run,
    )
    conn = None if args.dry_run else _open(settings)
    start = time.monotonic()
    try:
        report = Scanner(conn, options, setup_logger("Catalog")).run()
    except ScanError as exc:
        print(printable(f"✗ {exc}"), file=sys.stderr)
        return 2
    finally:
        if conn is not None:
            conn.close()
    elapsed = time.monotonic() - start

    _print_scan(report, elapsed)
    _print_left_out(report)
    return 0 if report.status in ("done",) else 1


def cmd_devices(args: argparse.Namespace, settings: _Settings) -> int:
    from emupipeline.catalog.status import volumes

    conn = _open(settings, create=False)
    rows = volumes(conn)
    conn.close()
    if not rows:
        print("No device is scanned yet. Use: emupipeline catalog scan FOLDER --device NAME")
        return 0
    print(
        _table(
            ["Device", "Folder", "Label", "Files", "Size", "Last scan"],
            [
                [
                    r.device,
                    r.root,
                    r.label or "—",
                    r.files,
                    human_size(r.bytes),
                    (
                        time.strftime("%Y-%m-%d %H:%M", time.localtime(r.last_scan))
                        if r.last_scan
                        else "—"
                    )
                    + (f" ({r.last_status})" if r.last_status and r.last_status != "done" else ""),
                ]
                for r in rows
            ],
            right={3, 4},
        )
    )
    return 0


def cmd_status(args: argparse.Namespace, settings: _Settings) -> int:
    from emupipeline.catalog.status import dats, system_summary

    conn = _open(settings, create=False)
    summary = system_summary(conn, args.device)
    dat_rows = dats(conn)
    conn.close()

    if dat_rows:
        print("Imported DATs")
        print(
            _table(
                ["Name", "Version", "Games", "Files"],
                [[d.name, d.version or "—", d.games, d.roms] for d in dat_rows],
                right={2, 3},
            )
        )
    else:
        print(
            "No DAT is imported. Without a DAT, nothing is identified: emupipeline catalog "
            "import-dat FILE.dat"
        )
    print()
    if not summary:
        print(
            "There are no files in the catalog" + (f" for {args.device}." if args.device else ".")
        )
        return 0
    rows = []
    for s in summary:
        pct = f"{100 * s.identified / s.units:.0f}%" if s.units else "—"
        rows.append(
            [
                s.device,
                s.system,
                s.files,
                human_size(s.bytes),
                s.units,
                s.identified,
                s.unidentified,
                pct,
                s.quick_only or "",
                s.errors or "",
            ]
        )
    print(
        _table(
            [
                "Device",
                "System",
                "Files",
                "Size",
                "Units",
                "Identif.",
                "Not identif.",
                "%",
                "Quick only",
                "Errors",
            ],
            rows,
            right={2, 3, 4, 5, 6, 7, 8, 9},
        )
    )
    print(
        "\nUnit: a file in a zip/7z, or a loose file. 'Quick only': large files with a quick "
        "fingerprint (use --full for the full hash)."
    )
    return 0


def cmd_diff(args: argparse.Namespace, settings: _Settings) -> int:
    from emupipeline.catalog.diff import compare

    conn = _open(settings, create=False)
    try:
        diff = compare(conn, args.left, args.right, args.system, settings.aliases)
    finally:
        conn.close()

    for device in diff.incomplete:
        print(
            f"⚠ The last scan of {device} is not complete. A missing game is possibly only "
            "not read. Scan again before you copy."
        )
    print(f"The same on the two: {sum(diff.same.values())} game(s)")
    if not (diff.only_left or diff.only_right):
        print("Nothing is missing on the two devices.")
    _print_missing(diff.right, diff.only_left)
    _print_missing(diff.left, diff.only_right)
    _print_pairs("The same, with a different name or folder", "=", diff.moved)
    _print_pairs("The same name, but a different format or version", "≠", diff.versions)
    _print_pairs("The same name, but it was not possible to compare", "?", diff.unknown)
    if diff.unknown:
        print(
            "  One of the two was not read fully (see the errors of the scan), or was read "
            "in a different way. Scan the two again with --rescan."
        )
    if args.csv:
        return _write_diff_csv(Path(args.csv).expanduser(), diff)
    return 0


_SHOWN = 20  # items for each list on the screen; --csv has all of them


def _print_list(title: str, lines: list[str]) -> None:
    if not lines:
        return
    print(printable(f"\n{title}"))
    for line in lines[:_SHOWN]:
        print(printable(f"  {line}"))
    if len(lines) > _SHOWN:
        print(f"  … and {len(lines) - _SHOWN} more (use --csv FILE for the full list)")


def _print_missing(device: str, games: list[Game]) -> None:
    total = human_size(sum(g.bytes for g in games))
    _print_list(
        f"Missing on {device}: {len(games)} game(s), {total}",
        [f"{g.relpath}  ({human_size(g.bytes)})" for g in games],
    )


def _print_pairs(title: str, sign: str, pairs: list[tuple[Game, Game]]) -> None:
    _print_list(
        f"{title}: {len(pairs)} game(s)",
        [f"{a.relpath}  {sign}  {b.relpath}" for a, b in pairs],
    )


def _write_diff_csv(target: Path, diff: DeviceDiff) -> int:
    """The full list as CSV; it never writes over a file that exists."""
    rows: list[tuple[str, str, str, str, int]] = []
    rows += [(f"missing on {diff.right}", g.system, g.relpath, "", g.bytes) for g in diff.only_left]
    rows += [(f"missing on {diff.left}", g.system, "", g.relpath, g.bytes) for g in diff.only_right]
    for status, pairs in (
        ("different name or folder", diff.moved),
        ("different format or version", diff.versions),
        ("not possible to compare", diff.unknown),
    ):
        rows += [(status, a.system, a.relpath, b.relpath, a.bytes) for a, b in pairs]
    try:
        with target.open("x", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["status", "system", diff.left, diff.right, "bytes"])
            writer.writerows(rows)
    except FileExistsError:
        print(printable(f"✗ {target} exists; select a different name."), file=sys.stderr)
        return 2
    except OSError as exc:
        print(printable(f"✗ Cannot write {target}: {exc}"), file=sys.stderr)
        return 2
    print(printable(f"\nFull list: {target}"))
    return 0


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Parser of the command `emupipeline catalog`."""
    parser = argparse.ArgumentParser(
        prog="emupipeline catalog",
        description="Catalog of the ROMs on all your devices (PC, handhelds, disks).",
    )
    parser.add_argument("--db", metavar="FILE", help="The catalog file (catalog.db)")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    p = sub.add_parser("init", help="Make the catalog file")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("import-dat", help="Import DATs (No-Intro, Redump, MAME, FBNeo)")
    p.add_argument("files", nargs="+", metavar="FILE")
    p.add_argument("--system", help="The system of this DAT (optional)")
    p.set_defaults(func=cmd_import_dat)

    p = sub.add_parser("scan", help="Scan a folder of ROMs of a device")
    p.add_argument("path", metavar="FOLDER")
    p.add_argument("--device", required=True, help="Name of the device: pc, steamdeck, hd-1…")
    p.add_argument(
        "--system", help=("All the files are of this system (a folder of one system only)")
    )
    p.add_argument("--full", action="store_true", help="Full hash also for large files (slow)")
    p.add_argument(
        "--rescan",
        action="store_true",
        help=("Read all the files again, also those with no change"),
    )
    p.add_argument(
        "--threads",
        type=int,
        default=1,
        help="Files to read at the same time (default 1; use 4 or more on an SSD)",
    )
    p.add_argument(
        "--no-detect-root",
        action="store_true",
        help="Do not look for Emulation/roms or roms in the folder",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Only count the files. Do not read them and write nothing",
    )
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("devices", help="List the devices and the scanned volumes")
    p.set_defaults(func=cmd_devices)

    p = sub.add_parser("status", help="Summary for each device and system")
    p.add_argument("--device", help="Only this device")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("diff", help="Compare two devices: what is missing on each one")
    p.add_argument("left", metavar="DEVICE")
    p.add_argument("right", metavar="OTHER")
    p.add_argument("--system", help="Only this system (example: snes)")
    p.add_argument("--csv", metavar="FILE", help="Write the full list to a new file")
    p.set_defaults(func=cmd_diff)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run `emupipeline catalog …`. Return the exit code."""
    from emupipeline.catalog.db import CatalogError

    args = build_parser().parse_args(argv)
    if getattr(args, "threads", 1) < 1:
        print("--threads must be 1 or more.", file=sys.stderr)
        return 2
    try:
        return int(args.func(args, _settings(args.db)))
    except CatalogError as exc:
        print(printable(f"✗ {exc}"), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
