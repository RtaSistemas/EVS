"""
`emupipeline favorites …` — steps, ordem e opções guardados com um nome.

    emupipeline favorites list
    emupipeline favorites save "Só imagens" --steps 5,7,6 [--mode normal] [--replace]
    emupipeline favorites delete "Só imagens"

Para rodar: emupipeline --favorite "Só imagens"
"""

from __future__ import annotations

import argparse
import sqlite3
import sys

from emupipeline.core import favorites
from emupipeline.core.favorites import MODE_LABELS, Favorite, FavoriteError, FavoriteExists
from emupipeline.core.settings import SettingsError


def build_parser() -> argparse.ArgumentParser:
    """Parser de `emupipeline favorites`."""
    parser = argparse.ArgumentParser(
        prog="emupipeline favorites",
        description="Favoritos: steps, ordem e opções com um nome. Os mesmos do painel.",
        epilog='para rodar: emupipeline --favorite "NOME"',
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="Lista os favoritos")

    s = sub.add_parser("save", help="Guarda um favorito")
    s.add_argument("name", metavar="NOME")
    s.add_argument(
        "--steps",
        required=True,
        metavar="NUM[,NUM...]",
        help="Números de menu, na ordem em que rodam (veja emupipeline --list-steps)",
    )
    s.add_argument(
        "--mode",
        choices=list(MODE_LABELS),
        default="dry-run",
        help="dry-run: simular (padrão); audit: auditar; normal: executar de verdade",
    )
    s.add_argument("--threads", type=int, metavar="N", help="Arquivos ao mesmo tempo")
    s.add_argument(
        "--continue-on-error", action="store_true", help="Segue depois de um step que falha"
    )
    s.add_argument("--reverify", action="store_true", help="Confere os CHD/RVZ/CSO (step 12)")
    s.add_argument("--replace", action="store_true", help="Troca o que já tem este nome")

    d = sub.add_parser("delete", help="Apaga um favorito (nenhum outro arquivo muda)")
    d.add_argument("name", metavar="NOME")
    return parser


def _steps_from_numbers(text: str) -> tuple[str, ...]:
    """`5,7,6` → ids dos steps, na mesma ordem."""
    from emupipeline.core.registry import autodiscover, get_all_steps

    autodiscover()
    by_number = {str(c.meta.menu_number): c.meta.id for c in get_all_steps().values()}
    asked = [p.strip() for p in text.split(",") if p.strip()]
    unknown = [p for p in asked if p not in by_number]
    if unknown:
        raise FavoriteError(
            f"--steps: o step {', '.join(unknown)} não existe (veja emupipeline --list-steps)"
        )
    return tuple(by_number[p] for p in asked)


def _list() -> None:
    from emupipeline.core.registry import autodiscover, get_all_steps

    autodiscover()
    steps = get_all_steps()
    saved = favorites.all_favorites()
    if not saved:
        print("Nenhum favorito salvo.")
    for fav in saved:
        order = " → ".join(
            str(steps[s].meta.menu_number) if s in steps else f"{s} (não existe mais)"
            for s in fav.steps
        )
        options = [MODE_LABELS[fav.mode]]
        if fav.threads is not None:
            options.append(f"{fav.threads} arquivo(s) ao mesmo tempo")
        options.append("para no erro" if fav.stop_on_error else "segue depois de erro")
        if fav.reverify:
            options.append("confere os comprimidos")
        print(f"  {fav.name}\n      steps {order}  ·  {'  ·  '.join(options)}")


def _save(args: argparse.Namespace) -> None:
    from emupipeline.core.pipeline import order_warnings

    fav = favorites.save(
        Favorite(
            args.name,
            _steps_from_numbers(args.steps),
            args.mode,
            args.threads,
            not args.continue_on_error,
            args.reverify,
        ),
        replace=args.replace,
    )
    for line in order_warnings(favorites.step_classes(fav)):
        print(f"  Aviso: {line}")
    print(f'  Salvo. Para rodar: emupipeline --favorite "{fav.name}"')


def main(argv: list[str]) -> int:
    """Ponto de entrada; devolve o código de saída."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "list":
            _list()
        elif args.command == "save":
            _save(args)
        else:
            favorites.delete(args.name)
            print("  Apagado.")
    except FavoriteExists as exc:
        print(f"{exc}. Para trocar: --replace", file=sys.stderr)
        return 2
    except (FavoriteError, SettingsError, sqlite3.Error) as exc:
        print(f"Favoritos: {exc}", file=sys.stderr)
        return 2
    return 0
