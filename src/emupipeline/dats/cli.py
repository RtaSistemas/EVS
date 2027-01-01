"""
`emupipeline dats …` — baixar e conferir DATs (EVS-WO-008, D25).

    emupipeline dats list [fonte]                   fontes, ou os nomes que uma fonte oferece
    emupipeline dats fetch <fonte> [nome …]         baixa (sem nome: o padrão da fonte)
    emupipeline dats fetch <fonte> --match TEXTO    baixa todos os nomes que contêm TEXTO (até 25)
    emupipeline dats status                         o que foi baixado e se o arquivo continua igual
    emupipeline dats check [fonte]                  as fontes respondem e trazem o esperado?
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
    """Pedido que não dá para atender (sai com código 2)."""


def build_parser() -> argparse.ArgumentParser:
    """Parser de `emupipeline dats`."""
    parser = argparse.ArgumentParser(
        prog="emupipeline dats",
        description="Baixa os DATs (FBNeo, MAME, libretro), confere que são DATs e guarda as versões.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("list", help="Fontes, ou os nomes que uma fonte oferece")
    p.add_argument("source", nargs="?")
    p = sub.add_parser("fetch", help="Baixa DATs de uma fonte")
    p.add_argument("source")
    p.add_argument("names", nargs="*", metavar="nome")
    p.add_argument(
        "--match", metavar="TEXTO", help=f"Baixa os nomes que contêm TEXTO (até {MAX_MATCH})"
    )
    sub.add_parser("status", help="O que foi baixado e se o arquivo continua igual")
    p = sub.add_parser("check", help="Confere que as fontes respondem")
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
            print(f"  {'':<9} padrão: {', '.join(s.default_names)}")
        print(f"  {'':<9} {s.note}")
    print("\n  Nomes de uma fonte: emupipeline dats list <fonte>")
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
                f"nenhum nome contém {args.match!r} (veja: emupipeline dats list {source.id})"
            )
        if len(hits) > MAX_MATCH:
            raise _Refused(
                f"{len(hits)} arquivos casam {args.match!r}; são no máximo {MAX_MATCH} por vez: "
                "seja mais específico ou liste os nomes"
            )
        names += hits
    return names or [None]


def _print_result(result: store.FetchResult) -> None:
    where = f"{result.source}/{result.name}"
    if result.status == "unchanged":
        print(f"= sem mudança: {where}")
        return
    verb = "novo" if result.status == "new" else "atualizado"
    e = result.entry
    print(
        f"✓ {verb}: {where}  ({e['games']} jogos, versão {e['dat_version'] or '?'}, {human_size(e['size'])})"
    )
    if result.status == "updated":
        print("    a versão anterior ficou em versions/ ao lado")


def _cmd_fetch(args: argparse.Namespace, dats: store.DatStore, base: Path) -> int:
    source = manifest.get_source(args.source)
    names = _names(args, dats, source)
    failed = False
    last: store.FetchResult | None = None
    with runlock.hold(base, "baixar DATs"):
        for name in names:
            try:
                last = dats.fetch(source, name)
            except store.DatError as exc:
                print(f"✗ {name or source.id}: {exc}", file=sys.stderr)
                failed = True
                continue
            except OSError as exc:  # sem espaço: o próximo também falharia
                print(f"✗ {name or source.id}: {exc}", file=sys.stderr)
                return 2
            _print_result(last)
    if last is not None and not failed:
        print(
            f"\n  Para usar: aponte paths.dat_file para {last.path}\n  (Configurações, ou: emupipeline config set paths.dat_file=<caminho>)"
        )
    return 2 if failed else 0


def _cmd_status(dats: store.DatStore) -> int:
    rows = dats.status()
    if not rows:
        print("Nenhum DAT baixado ainda. Use: emupipeline dats fetch <fonte>")
        return 0
    print(f"  {'FONTE':<9} {'ESTADO':<9} {'JOGOS':>7}  {'VERSÃO':<14} {'BAIXADO':<21} ARQUIVO")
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

    if args.command == "list":  # só pergunta à fonte: não precisa de configuração
        return _cmd_list(args)
    if args.command == "check":
        return _cmd_check(args)
    cfg = get_config()
    dats = store.DatStore(store.dats_root(cfg))
    if args.command == "fetch":
        return _cmd_fetch(args, dats, Path(cfg.base_dir))
    return _cmd_status(dats)


def main(argv: list[str] | None = None) -> int:
    """Executa `emupipeline dats …`. Devolve o código de saída."""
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
