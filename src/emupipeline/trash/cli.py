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

from emupipeline.core.progress import human_size


def build_parser() -> argparse.ArgumentParser:
    """Parser de `emupipeline trash`."""
    parser = argparse.ArgumentParser(
        prog="emupipeline trash",
        description=(
            "Arquivos que os steps descartaram ficam em .emupipeline-original, na pasta de "
            "cada arquivo, até você apagá-los (purge)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="Lista as execuções que têm originais guardados")

    r = sub.add_parser("restore", help="Devolve os arquivos de uma execução")
    r.add_argument("run_id", help="Id da execução (veja `emupipeline trash list`)")
    r.add_argument("--dry-run", action="store_true", help="Só mostra o que faria")
    r.add_argument(
        "--replace-existing",
        action="store_true",
        help="Se a origem já tem um arquivo, guarda esse arquivo como original e restaura",
    )

    p = sub.add_parser("purge", help="Apaga de vez as execuções antigas")
    p.add_argument("--older-than", type=float, required=True, metavar="DIAS")
    p.add_argument("--dry-run", action="store_true", help="Só mostra o que apagaria")
    return parser


def _base_dir() -> Path:
    from emupipeline.core.config import get_config

    cfg = get_config()

    return Path(cfg.base_dir)


def _cmd_list(base: Path) -> int:
    from emupipeline.core.trash import list_runs

    runs = list_runs(base)
    if not runs:
        print("Nenhum original guardado.")
        return 0
    total = 0
    print(f"  {'EXECUÇÃO':<24} {'ARQUIVOS':>8} {'TAMANHO':>10}  PASTAS")
    for r in runs:
        total += r.bytes
        dirs = ", ".join(str(d) for d in r.trash_dirs) or "—"
        print(f"  {r.run_id:<24} {r.files:>8} {human_size(r.bytes):>10}  {dirs}")
        if r.permanent:
            print(f"  {'':<24} {r.permanent:>8} apagados de vez (não dá para restaurar)")
        for d in r.missing_dirs:
            print(f"  {'':<24} {'':>8} {'':>10}  ⚠ não encontrada (disco desligado?): {d}")
    print(f"\n  Total guardado: {human_size(total)}")
    print("  Esvaziar: emupipeline trash purge --older-than <dias>")
    return 0


def _cmd_restore(base: Path, args: argparse.Namespace) -> int:
    from emupipeline.core.trash import restore

    res = restore(base, args.run_id, dry_run=args.dry_run, replace_existing=args.replace_existing)
    verb = "Restauraria" if args.dry_run else "Restaurado"
    for path in res.restored:
        print(f"  ✓ {verb}: {path}")
    for path in res.replaced:
        print(f"    (o arquivo atual foi guardado antes): {path}")
    for path in res.conflicts:
        print(f"  ✗ Já existe, não sobrescrevi: {path}  (use --replace-existing)")
    for path in res.corrupt:
        print(f"  ✗ O original guardado não confere com o registrado (SHA-256): {path}")
    for path in res.permanent:
        print(f"  – Apagado de vez, não dá para restaurar: {path}")
    for path in res.already:
        print(f"  – Já restaurado antes: {path}")
    for path in res.superseded:
        print(f"  – Versão intermediária, continua guardada (voltou a primeira): {path}")
    for d in res.missing_dirs:
        print(f"  ⚠ Lixeira não encontrada (disco desligado?): {d}")
    print(f"\n  {len(res.restored)} arquivo(s) {'a restaurar' if args.dry_run else 'restaurados'}.")
    return 1 if (res.conflicts or res.corrupt) else 0


def _cmd_purge(base: Path, args: argparse.Namespace) -> int:
    from emupipeline.core.trash import purge

    runs = purge(base, older_than_days=args.older_than, dry_run=args.dry_run)
    verb = "Apagaria" if args.dry_run else "Apagado"
    freed = 0
    for r in runs:
        freed += r.bytes
        print(f"  {verb}: {r.run_id}  ({r.files} arquivo(s), {human_size(r.bytes)})")
    if not runs:
        print(f"  Nenhuma execução com mais de {args.older_than:g} dia(s).")
    else:
        what = "a liberar" if args.dry_run else "liberados"
        print(f"\n  {human_size(freed)} {what}.")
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
        print(f"✗ Configuração inválida.{exc.code}", file=sys.stderr)
        return 2
    except (NotConfigured, TrashError, StateError, RunInProgress) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
