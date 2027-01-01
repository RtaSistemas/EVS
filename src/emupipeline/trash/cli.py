"""
`emupipeline trash …` — ver, restaurar e apagar os originais guardados (WO-001 T2, WO-004).

    emupipeline trash list
    emupipeline trash restore <run_id> [--dry-run] [--replace-existing]
    emupipeline trash purge --older-than <dias> [--dry-run]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from emupipeline.core.progress import human_size, printable


def _say(line: str = "", *, err: bool = False) -> None:
    """Imprime uma linha; nome de arquivo que não é UTF-8 sai escapado (\\xe9)."""
    print(printable(line), file=sys.stderr if err else sys.stdout)


def build_parser() -> argparse.ArgumentParser:
    """Parser de `emupipeline trash`."""
    parser = argparse.ArgumentParser(
        prog="emupipeline trash",
        description=(
            "The files that the steps replace stay in .emupipeline-original, in the folder "
            "of each file, until you delete them (purge)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List the runs that have kept files")

    r = sub.add_parser("restore", help="Put back the files of a run")
    r.add_argument("run_id", help="ID of the run (see `emupipeline trash list`)")
    r.add_argument("--dry-run", action="store_true", help="Only show what it would do")
    r.add_argument(
        "--replace-existing",
        action="store_true",
        help=(
            "If there is a file at the original location, keep that file as a kept file and restore"
        ),
    )

    p = sub.add_parser("purge", help="Permanently delete the old runs")
    p.add_argument("--older-than", type=float, required=True, metavar="DAYS")
    p.add_argument("--dry-run", action="store_true", help="Only show what it would delete")
    return parser


def _base_dir() -> Path:
    from emupipeline.core.config import get_config

    cfg = get_config()

    return Path(cfg.base_dir)


def _cmd_list(base: Path) -> int:
    from emupipeline.core.trash import list_runs

    runs = list_runs(base)
    if not runs:
        _say("There are no kept files.")
        return 0
    total = 0
    _say(f"  {'RUN':<24} {'FILES':>8} {'SIZE':>10}  FOLDERS")
    for r in runs:
        total += r.bytes
        dirs = ", ".join(str(d) for d in r.trash_dirs) or "—"
        _say(f"  {r.run_id:<24} {r.files:>8} {human_size(r.bytes):>10}  {dirs}")
        if r.permanent:
            _say(f"  {'':<24} {r.permanent:>8} permanently deleted (they cannot be restored)")
        for d in r.missing_dirs:
            _say(f"  {'':<24} {'':>8} {'':>10}  ⚠ not found (is the disk off?): {d}")
        if r.damaged_lines:
            _say(f"  {'':<24} {'':>8} {'':>10}  {_damaged(r.damaged_lines)}")
    _say(f"\n  Total size of the kept files: {human_size(total)}")
    _say("  To delete them: emupipeline trash purge --older-than <days>")
    return 0


def _damaged(n: int) -> str:
    return f"⚠ {n} damaged line(s) of the record (manifest.jsonl) skipped"


def _cmd_restore(base: Path, args: argparse.Namespace) -> int:
    from emupipeline.core.trash import restore

    res = restore(base, args.run_id, dry_run=args.dry_run, replace_existing=args.replace_existing)
    verb = "Would restore" if args.dry_run else "Restored"
    removed = (
        "  – Would remove the output of the run: {}"
        if args.dry_run
        else "  – Output of the run moved to the kept files: {}"
    )
    lines = (
        (res.removed_outputs, removed),
        (res.restored, f"  ✓ {verb}: {{}}"),
        (res.replaced, "    (the current file was kept first): {}"),
        (
            res.conflicts,
            ("  ✗ A file exists there, it was not replaced: {}  (use --replace-existing)"),
        ),
        (res.corrupt, "  ✗ The kept file does not agree with the record (SHA-256): {}"),
        (res.permanent, "  – Permanently deleted, it cannot be restored: {}"),
        (res.already, "  – Restored before: {}"),
        (
            res.superseded,
            ("  – Intermediate version, still a kept file (the first version was restored): {}"),
        ),
    )
    for paths, template in lines:
        for path in paths:
            _say(template.format(path))
    for changed in res.changed_outputs:
        _say(
            f"  ✗ {changed['output']} changed after the run; it was not removed and "
            f"{changed['source']} was not restored  (use --replace-existing: the output goes "
            "to the kept files)"
        )
    for failure in res.failed:
        _say(f"  ✗ Cannot restore: {failure['source']} — {failure['reason']}")
    for d in res.missing_dirs:
        _say(f"  ⚠ Cannot find the folder of kept files (is the disk off?): {d}")
    if res.damaged_lines:
        _say(f"  {_damaged(res.damaged_lines)}")
    _say(f"\n  {len(res.restored)} file(s) {'to restore' if args.dry_run else 'restored'}.")
    return 1 if (res.conflicts or res.corrupt or res.failed or res.changed_outputs) else 0


def _cmd_purge(base: Path, args: argparse.Namespace) -> int:
    from emupipeline.core.trash import purge

    runs = purge(base, older_than_days=args.older_than, dry_run=args.dry_run)
    verb = "Would delete" if args.dry_run else "Deleted"
    freed = 0
    gone = [r for r in runs if r.trash_dirs]
    for r in runs:
        for d in r.missing_dirs:
            _say(f"  ⚠ {r.run_id}: not found (is the disk off?), it stays in the list: {d}")
    for r in gone:
        freed += r.bytes
        _say(f"  {verb}: {r.run_id}  ({r.files} file(s), {human_size(r.bytes)})")
    if not runs:
        _say(f"  There are no runs older than {args.older_than:g} day(s).")
    elif gone:
        what = "to make free" if args.dry_run else "made free"
        _say(f"\n  {human_size(freed)} {what}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Executa `emupipeline trash …`. Devolve o código de saída."""
    from emupipeline.core.config import NotConfigured
    from emupipeline.core.config_schema import ConfigError
    from emupipeline.core.runlock import RunInProgress
    from emupipeline.core.state import StateError
    from emupipeline.core.trash import TrashError

    args = build_parser().parse_args(argv)
    try:
        base = _base_dir()
        if args.command == "list":
            return _cmd_list(base)
        if args.command == "restore":
            return _cmd_restore(base, args)
        return _cmd_purge(base, args)
    except ConfigError as exc:
        _say(f"✗ The configuration is not valid.{exc.code}", err=True)
        return 2
    except (NotConfigured, TrashError, StateError, RunInProgress) as exc:
        _say(f"✗ {exc}", err=True)
        return 2
