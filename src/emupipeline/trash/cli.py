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
        _say("Nenhum original guardado.")
        return 0
    total = 0
    _say(f"  {'EXECUÇÃO':<24} {'ARQUIVOS':>8} {'TAMANHO':>10}  PASTAS")
    for r in runs:
        total += r.bytes
        dirs = ", ".join(str(d) for d in r.trash_dirs) or "—"
        _say(f"  {r.run_id:<24} {r.files:>8} {human_size(r.bytes):>10}  {dirs}")
        if r.permanent:
            _say(f"  {'':<24} {r.permanent:>8} apagados de vez (não dá para restaurar)")
        for d in r.missing_dirs:
            _say(f"  {'':<24} {'':>8} {'':>10}  ⚠ não encontrada (disco desligado?): {d}")
        if r.damaged_lines:
            _say(f"  {'':<24} {'':>8} {'':>10}  {_damaged(r.damaged_lines)}")
    _say(f"\n  Total guardado: {human_size(total)}")
    _say("  Esvaziar: emupipeline trash purge --older-than <dias>")
    return 0


def _damaged(n: int) -> str:
    return f"⚠ {n} linha(s) do registro estragada(s) (manifest.jsonl), pulada(s)"


def _cmd_restore(base: Path, args: argparse.Namespace) -> int:
    from emupipeline.core.trash import restore

    res = restore(base, args.run_id, dry_run=args.dry_run, replace_existing=args.replace_existing)
    verb = "Restauraria" if args.dry_run else "Restaurado"
    removed = (
        "  – Removeria a saída da execução: {}"
        if args.dry_run
        else "  – Saída da execução guardada nos originais: {}"
    )
    lines = (
        (res.removed_outputs, removed),
        (res.restored, f"  ✓ {verb}: {{}}"),
        (res.replaced, "    (o arquivo atual foi guardado antes): {}"),
        (res.conflicts, "  ✗ Já existe, não sobrescrevi: {}  (use --replace-existing)"),
        (res.corrupt, "  ✗ O original guardado não confere com o registrado (SHA-256): {}"),
        (res.permanent, "  – Apagado de vez, não dá para restaurar: {}"),
        (res.already, "  – Já restaurado antes: {}"),
        (res.superseded, "  – Versão intermediária, continua guardada (voltou a primeira): {}"),
    )
    for paths, template in lines:
        for path in paths:
            _say(template.format(path))
    for changed in res.changed_outputs:
        _say(
            f"  ✗ {changed['output']} mudou depois da execução; não removi e "
            f"{changed['source']} não voltou  (use --replace-existing: a saída é guardada)"
        )
    for failure in res.failed:
        _say(f"  ✗ Não consegui restaurar: {failure['source']} — {failure['reason']}")
    for d in res.missing_dirs:
        _say(f"  ⚠ Lixeira não encontrada (disco desligado?): {d}")
    if res.damaged_lines:
        _say(f"  {_damaged(res.damaged_lines)}")
    _say(f"\n  {len(res.restored)} arquivo(s) {'a restaurar' if args.dry_run else 'restaurados'}.")
    return 1 if (res.conflicts or res.corrupt or res.failed or res.changed_outputs) else 0


def _cmd_purge(base: Path, args: argparse.Namespace) -> int:
    from emupipeline.core.trash import purge

    runs = purge(base, older_than_days=args.older_than, dry_run=args.dry_run)
    verb = "Apagaria" if args.dry_run else "Apagado"
    freed = 0
    gone = [r for r in runs if r.trash_dirs]
    for r in runs:
        for d in r.missing_dirs:
            _say(f"  ⚠ {r.run_id}: não encontrada (disco desligado?), continua na lista: {d}")
    for r in gone:
        freed += r.bytes
        _say(f"  {verb}: {r.run_id}  ({r.files} arquivo(s), {human_size(r.bytes)})")
    if not runs:
        _say(f"  Nenhuma execução com mais de {args.older_than:g} dia(s).")
    elif gone:
        what = "a liberar" if args.dry_run else "liberados"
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
        _say(f"✗ Configuração inválida.{exc.code}", err=True)
        return 2
    except (NotConfigured, TrashError, StateError, RunInProgress) as exc:
        _say(f"✗ {exc}", err=True)
        return 2
