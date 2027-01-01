"""
`emupipeline favorites …` — steps, sequence, and options kept with a name.

    emupipeline favorites list emupipeline favorites save "Only pictures" --steps
    organize_images,convert_webp [--mode normal] [--replace] emupipeline favorites delete "Only
    pictures"

To run one: emupipeline --favorite "Only pictures"
"""

from __future__ import annotations

import argparse
import sqlite3
import sys

from emupipeline.core import favorites
from emupipeline.core.favorites import MODE_LABELS, Favorite, FavoriteError, FavoriteExists
from emupipeline.core.settings import SettingsError


def build_parser() -> argparse.ArgumentParser:
    """Parser of `emupipeline favorites`."""
    parser = argparse.ArgumentParser(
        prog="emupipeline favorites",
        description=(
            "Favorites: steps, sequence, and options with a name. The panel uses the "
            "same favorites."
        ),
        epilog='to run: emupipeline --favorite "NAME"',
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="List the favorites")

    s = sub.add_parser("save", help="Save a favorite")
    s.add_argument("name", metavar="NAME")
    s.add_argument(
        "--steps",
        required=True,
        metavar="STEP[,STEP...]",
        help="Names of the steps, in the sequence of the run (see emupipeline --list-steps)",
    )
    s.add_argument(
        "--mode",
        choices=list(MODE_LABELS),
        default="dry-run",
        help="dry-run: simulate (default); audit: audit; normal: real run",
    )
    s.add_argument("--threads", type=int, metavar="N", help="Files at the same time")
    s.add_argument("--continue-on-error", action="store_true", help="Continue after a step fails")
    s.add_argument(
        "--reverify", action="store_true", help=("Check the CHD/RVZ/CSO files (compress_roms)")
    )
    s.add_argument(
        "--replace", action="store_true", help=("Replace the favorite that has this name")
    )

    d = sub.add_parser("delete", help="Delete a favorite (no other file changes)")
    d.add_argument("name", metavar="NAME")
    return parser


def _step_ids(text: str) -> tuple[str, ...]:
    """`organize_images,convert_webp` → the steps, in the same sequence; refuses one that does not
    exist."""
    from emupipeline.core.registry import find_step

    try:
        return tuple(find_step(p).meta.id for p in text.split(",") if p.strip())
    except ValueError as exc:
        raise FavoriteError(f"--steps: {exc}") from None


def _list() -> None:
    from emupipeline.core.registry import autodiscover, get_all_steps

    autodiscover()
    steps = get_all_steps()
    saved = favorites.all_favorites()
    if not saved:
        print("There are no saved favorites.")
    for fav in saved:
        order = " → ".join(s if s in steps else f"{s} (does not exist now)" for s in fav.steps)
        options = [MODE_LABELS[fav.mode]]
        if fav.threads is not None:
            options.append(f"{fav.threads} file(s) at the same time")
        options.append("stops at an error" if fav.stop_on_error else "continues after an error")
        if fav.reverify:
            options.append("checks the compressed files")
        print(f"  {fav.name}\n      steps {order}  ·  {'  ·  '.join(options)}")


def _save(args: argparse.Namespace) -> None:
    from emupipeline.core.pipeline import order_warnings

    fav = favorites.save(
        Favorite(
            args.name,
            _step_ids(args.steps),
            args.mode,
            args.threads,
            not args.continue_on_error,
            args.reverify,
        ),
        replace=args.replace,
    )
    for line in order_warnings(favorites.step_classes(fav)):
        print(f"  Warning: {line}")
    print(f'  Saved. To run it: emupipeline --favorite "{fav.name}"')


def main(argv: list[str]) -> int:
    """Entry point; returns the exit code."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "list":
            _list()
        elif args.command == "save":
            _save(args)
        else:
            favorites.delete(args.name)
            print("  Deleted.")
    except FavoriteExists as exc:
        print(f"{exc}. To replace it: --replace", file=sys.stderr)
        return 2
    except (FavoriteError, SettingsError, sqlite3.Error) as exc:
        print(f"Favorites: {exc}", file=sys.stderr)
        return 2
    return 0
