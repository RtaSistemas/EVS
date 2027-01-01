"""
`emupipeline config …` — a configuração no terminal (EVS-WO-006).

    emupipeline config show [--json]
    emupipeline config get <chave>              # ex.: videos.crf
    emupipeline config set <chave>=<valor> …    # uma versão nova; nada inválido é gravado
    emupipeline config unset <chave> …          # volta ao valor padrão
    emupipeline config history
    emupipeline config restore <versão>
    emupipeline config import <arquivo>         # JSON exportado ou o config.yaml antigo
    emupipeline config export <arquivo.json>

O valor de `set` é lido como JSON (20, true, null, [".png"]); o que não é JSON
fica como texto (slow, /home/deck/roms).
"""

from __future__ import annotations

import argparse
import copy
import json
import sqlite3
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.progress import printable

if TYPE_CHECKING:
    from collections.abc import Callable

_MISSING = object()


def build_parser() -> argparse.ArgumentParser:
    """Parser de `emupipeline config`."""
    parser = argparse.ArgumentParser(
        prog="emupipeline config",
        description=("The configuration is in a database with history. Each save makes a version."),
    )
    sub = parser.add_subparsers(dest="command", required=True)
    show = sub.add_parser("show", help="Show the current version")
    show.add_argument("--json", action="store_true", help="Only the data, as JSON")
    sub.add_parser("get", help="Show the value of a key").add_argument("key")
    sub.add_parser("set", help="Save key=value (a new version)").add_argument(
        "pairs", nargs="+", metavar="key=value"
    )
    sub.add_parser("unset", help="Set keys to their default value").add_argument("keys", nargs="+")
    sub.add_parser("history", help="Saved versions")
    sub.add_parser("restore", help="Go back to an old version").add_argument("revision", type=int)
    sub.add_parser("import", help="Import a file (JSON or config.yaml)").add_argument("file")
    sub.add_parser("export", help="Write the current version to a JSON file").add_argument("file")
    return parser


class _Refused(Exception):
    """Pedido que não dá para atender (sai com código 2)."""


def _current() -> Any:
    from emupipeline.core import settings

    rev = settings.current()
    if rev is None:
        raise _Refused(
            f"nothing is configured in {settings.settings_path()}.\n  Open the panel "
            "(emupipeline --web) or use: emupipeline config set\n  global.base_dir=<folder>, "
            "or emupipeline config import <file>"
        )
    return rev


def _dig(data: Any, key: str) -> Any:
    for part in key.split("."):
        if not isinstance(data, dict) or part not in data:
            return _MISSING
        data = data[part]
    return data


def _parse_value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def _saved(rev: Any) -> int:
    from emupipeline.core import settings

    print(printable(f"✓ Saved version {rev.id} in {settings.settings_path()}"))
    for note in rev.notes:
        print(f"  · {note}")
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    from emupipeline.core import settings

    rev = _current()
    text = json.dumps(rev.data, ensure_ascii=False, indent=2)
    if args.json:
        print(text)
        return 0
    print(
        printable(f"{settings.settings_path()} — version {rev.id} ({rev.saved_at}, {rev.source})\n")
    )
    print(text)
    return 0


def _cmd_get(args: argparse.Namespace) -> int:
    from emupipeline.core.config import parse

    rev = _current()
    schema, _data, _notes = parse(rev.data, "configuration")
    value = _dig(schema.model_dump(mode="json", by_alias=True), args.key)
    if value is _MISSING:
        raise _Refused(f"unknown key: {args.key}")
    print(json.dumps(value, ensure_ascii=False))
    return 0


def _edit(changes: list[tuple[list[str], Any]]) -> int:
    from emupipeline.core import settings

    rev = settings.current()  # máquina nova: o primeiro `set` cria a configuração
    data = copy.deepcopy(rev.data) if rev else {}
    for parts, value in changes:
        holder = data
        for part in parts[:-1]:
            nxt = holder.get(part)
            if not isinstance(nxt, dict):
                if value is _MISSING:
                    break
                nxt = holder[part] = {}
            holder = nxt
        else:
            if value is _MISSING:
                holder.pop(parts[-1], None)
            else:
                holder[parts[-1]] = value
    return _saved(settings.save(data, source="cli", expected=rev.id if rev else 0))


def _cmd_set(args: argparse.Namespace) -> int:
    changes = []
    for pair in args.pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise _Refused(f"use key=value (example: videos.crf=23), not {pair!r}")
        changes.append((key.split("."), _parse_value(value)))
    return _edit(changes)


def _cmd_history() -> int:
    from emupipeline.core import settings

    revs = settings.history()
    if not revs:
        print("There are no saved versions.")
        return 0
    print(f"  {'VERSION':>7}  {'SAVED AT':<25}  SOURCE")
    for rev in revs:
        print(f"  {rev.id:>6}  {rev.saved_at:<25}  {rev.source}")
    print("\n  To go back to a version: emupipeline config restore <version>")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    from emupipeline.core import settings

    dest = Path(args.file)
    if dest.exists():
        raise _Refused(f"{dest} exists; select a different name")
    _current()
    settings.export_json(dest)
    print(printable(f"✓ Exported to {dest}"))
    return 0


def _dispatch(args: argparse.Namespace) -> int:
    from emupipeline.core import settings

    commands: dict[str, Callable[[], int]] = {
        "show": lambda: _cmd_show(args),
        "get": lambda: _cmd_get(args),
        "set": lambda: _cmd_set(args),
        "unset": lambda: _edit([(key.split("."), _MISSING) for key in args.keys]),
        "history": _cmd_history,
        "restore": lambda: _saved(settings.restore(args.revision)),
        "import": lambda: _saved(settings.import_file(Path(args.file))),
        "export": lambda: _cmd_export(args),
    }
    return commands[args.command]()


def main(argv: list[str] | None = None) -> int:
    """Executa `emupipeline config …`. Devolve o código de saída."""
    from emupipeline.core import settings
    from emupipeline.core.config_schema import ConfigError

    args = build_parser().parse_args(argv)
    try:
        return _dispatch(args)
    except ConfigError as exc:
        print(f"✗ Nothing was saved.{exc.code}", file=sys.stderr)
        return 2
    except KeyError as exc:
        print(f"✗ {exc.args[0]}", file=sys.stderr)
        return 2
    except (_Refused, settings.SettingsError, OSError) as exc:
        print(printable(f"✗ {exc}"), file=sys.stderr)
        return 2
    except sqlite3.DatabaseError as exc:
        print(
            printable(
                f"✗ Cannot read the configuration database ({settings.settings_path()}): {exc}"
            ),
            file=sys.stderr,
        )
        return 2
