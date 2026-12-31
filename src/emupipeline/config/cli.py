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
        description="A configuração mora num banco com histórico; cada gravação é uma versão.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    show = sub.add_parser("show", help="Mostra a versão atual")
    show.add_argument("--json", action="store_true", help="Só os dados, em JSON")
    sub.add_parser("get", help="Mostra o valor de uma chave").add_argument("key")
    sub.add_parser("set", help="Grava chave=valor (uma versão nova)").add_argument(
        "pairs", nargs="+", metavar="chave=valor"
    )
    sub.add_parser("unset", help="Volta chaves ao valor padrão").add_argument("keys", nargs="+")
    sub.add_parser("history", help="Versões gravadas")
    sub.add_parser("restore", help="Volta a uma versão antiga").add_argument("revision", type=int)
    sub.add_parser("import", help="Importa um arquivo (JSON ou config.yaml)").add_argument("file")
    sub.add_parser("export", help="Grava a versão atual num JSON").add_argument("file")
    return parser


class _Refused(Exception):
    """Pedido que não dá para atender (sai com código 2)."""


def _current() -> Any:
    from emupipeline.core import settings

    rev = settings.current()
    if rev is None:
        raise _Refused(
            f"nada configurado em {settings.settings_path()}.\n"
            "  Abra o painel (emupipeline --web) ou use: emupipeline config set\n  global.base_dir=<pasta>, ou emupipeline config import <arquivo>"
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

    print(printable(f"✓ Gravada a versão {rev.id} em {settings.settings_path()}"))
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
        printable(f"{settings.settings_path()} — versão {rev.id} ({rev.saved_at}, {rev.source})\n")
    )
    print(text)
    return 0


def _cmd_get(args: argparse.Namespace) -> int:
    from emupipeline.core.config import parse

    rev = _current()
    schema, _data, _notes = parse(rev.data, "configuração")
    value = _dig(schema.model_dump(mode="json", by_alias=True), args.key)
    if value is _MISSING:
        raise _Refused(f"chave desconhecida: {args.key}")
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
            raise _Refused(f"use chave=valor (ex.: videos.crf=23), não {pair!r}")
        changes.append((key.split("."), _parse_value(value)))
    return _edit(changes)


def _cmd_history() -> int:
    from emupipeline.core import settings

    revs = settings.history()
    if not revs:
        print("Nenhuma versão gravada.")
        return 0
    print(f"  {'VERSÃO':>6}  {'GRAVADA EM':<25}  ORIGEM")
    for rev in revs:
        print(f"  {rev.id:>6}  {rev.saved_at:<25}  {rev.source}")
    print("\n  Voltar a uma versão: emupipeline config restore <versão>")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    from emupipeline.core import settings

    dest = Path(args.file)
    if dest.exists():
        raise _Refused(f"{dest} já existe; escolha outro nome")
    _current()
    settings.export_json(dest)
    print(printable(f"✓ Exportada para {dest}"))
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
        print(f"✗ Nada gravado.{exc.code}", file=sys.stderr)
        return 2
    except KeyError as exc:
        print(f"✗ {exc.args[0]}", file=sys.stderr)
        return 2
    except (_Refused, settings.SettingsError, OSError) as exc:
        print(printable(f"✗ {exc}"), file=sys.stderr)
        return 2
    except sqlite3.DatabaseError as exc:
        print(
            printable(f"✗ Banco de configurações ilegível ({settings.settings_path()}): {exc}"),
            file=sys.stderr,
        )
        return 2
