"""
`emupipeline archive …` — empacotar o que foi baixado da internet (EVS-WO-008, D25).

    emupipeline archive pack [--out PASTA] [--dry-run]   monta o pacote (e confere)
    emupipeline archive verify PASTA                      confere um pacote contra o manifesto

Este comando só empacota. Nada é enviado para lugar nenhum.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from emupipeline.archive import pack
from emupipeline.core import runlock
from emupipeline.core.progress import human_size
from emupipeline.dats.store import dats_root


def build_parser() -> argparse.ArgumentParser:
    """Parser de `emupipeline archive`."""
    parser = argparse.ArgumentParser(
        prog="emupipeline archive",
        description=(
            "Packs the files that EmuPipeline downloaded (tools and DATs). It sends nothing."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("pack", help="Make the pack in a folder")
    p.add_argument(
        "--out", metavar="FOLDER", help="Folder of the pack (default: <base_dir>/archive/<name>)"
    )
    p.add_argument("--dry-run", action="store_true", help=("Only show what the pack would contain"))
    sub.add_parser("verify", help="Check a pack against its manifest").add_argument("folder")
    return parser


def _summary(items: list[pack.Item]) -> None:
    print(f"  {'TYPE':<9} {'FILES':>8} {'SIZE':>10}")
    for kind in ("tool", "dat", "registry"):
        chosen = [i for i in items if i.kind == kind]
        if chosen:
            print(f"  {kind:<9} {len(chosen):>8} {human_size(sum(i.size for i in chosen)):>10}")
    print(f"\n  {len(items)} file(s), {human_size(sum(i.size for i in items))}")
    for item in items:
        if item.kind == "tool" and not item.meta["registered"]:
            print(f"  ⚠ no record of the source (tools.lock.json): {item.rel}")


def _print_skipped(skipped: list[str]) -> None:
    for line in skipped:
        print(f"  ⚠ skipped: {line}")


def _cmd_pack(args: argparse.Namespace) -> int:
    from emupipeline.core.config import get_config

    cfg = get_config()
    skipped: list[str] = []
    items = pack.collect(dats_root(cfg), skipped)
    _print_skipped(skipped)
    for lock in pack.unreadable_registries(dats_root(cfg)):
        print(f"  ⚠ cannot read the record: {lock} — its files go without their source")
    if not items:
        print("Nothing is downloaded yet (no tools and no DATs).")
        return 0
    if args.dry_run:
        _summary(items)
        return 0
    created = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = Path(args.out) if args.out else Path(cfg.base_dir) / "archive" / pack.pack_name(created)
    with runlock.hold(Path(cfg.base_dir), pack.LOCK_WHAT):
        pack.build(items, out, created=created)
    problems = pack.verify(out)
    if problems:
        print("✗ the pack is not correct:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 2
    _summary(items)
    print(f"\n✓ checked: {out}\n  Nothing was sent: this command only makes the pack.")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    folder = Path(args.folder)
    problems = pack.verify(folder)
    if problems:
        print("✗ the pack is not correct:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    import json

    count = len(json.loads((folder / pack.MANIFEST).read_text(encoding="utf-8"))["items"])
    print(f"✓ {count} file(s) checked against the manifest")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Executa `emupipeline archive …`. Devolve o código de saída."""
    from emupipeline.core.config import NotConfigured

    args = build_parser().parse_args(argv)
    try:
        return _cmd_pack(args) if args.command == "pack" else _cmd_verify(args)
    except NotConfigured as exc:
        print(f"✗ {exc}", file=sys.stderr)
    except (pack.PackError, runlock.RunInProgress, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
    return 2
