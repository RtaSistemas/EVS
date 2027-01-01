"""
Comando `emupipeline catalog`.

    emupipeline catalog init
    emupipeline catalog import-dat ARQUIVO.dat [...] [--system SIS]
    emupipeline catalog scan PASTA --device NOME [--system SIS] [--full] [--dry-run]
    emupipeline catalog devices
    emupipeline catalog status [--device NOME]
    emupipeline catalog diff DISPOSITIVO OUTRO [--system SIS] [--csv ARQUIVO]

O catálogo fica em `paths.catalog_db` da configuração, ou em
`<base_dir>/output/catalog.db`. Use `--db` para outro arquivo.
Sem configuração, `--db` é obrigatório.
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
    Lê a configuração, se houver. Sem ela, usa os padrões.

    Raises:
        CatalogError: a configuração existe mas é inválida (ou EMUPIPELINE_CONFIG
            aponta para um arquivo que não existe); não vale ignorar em silêncio.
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
        raise CatalogError(f"Configuração inválida.{exc.code}") from None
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
    """A lista padrão com as entradas do usuário; `!nome` tira um nome da lista."""
    names = [e.lower() for e in extra]
    kept = {n[1:] for n in names if n.startswith("!")}
    return (defaults | {n for n in names if not n.startswith("!")}) - kept


def _table(headers: list[str], rows: list[list[Any]], right: set[int] | None = None) -> str:
    right = right or set()
    # Nome que não é UTF-8 sai escapado (\\xe9) antes de medir: a coluna fica alinhada.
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
# Subcomandos
# ---------------------------------------------------------------------------


def _open(settings: _Settings, *, create: bool = True) -> Any:
    from emupipeline.catalog.db import CatalogError, connect

    if settings.db is None:
        # CatalogError: main() mostra a mensagem e sai com 2 (como os outros "nada configurado").
        raise CatalogError("Nada configurado. Informe o arquivo do catálogo com --db.")
    return connect(settings.db, create=create)


def cmd_init(args: argparse.Namespace, settings: _Settings) -> int:
    conn = _open(settings)
    conn.close()
    print(printable(f"Catálogo pronto: {settings.db}"))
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
            "imported": "importado",
            "replaced": "substituiu a versão anterior",
            "unchanged": "já importado, sem mudança",
        }[result.status]
        print(
            f"✓ {result.name} {result.version}: {result.games} jogos, "
            f"{result.roms} arquivos ({label})"
        )
    conn.close()
    return 1 if failed else 0


_LINKS_SHOWN = 10


def _counts(counter: Counter[str]) -> str:
    """'.png 12, .txt 3', do mais comum para o menos."""
    return ", ".join(f"{name} {n}" for name, n in counter.most_common())


def _print_scan(report: ScanReport, elapsed: float) -> None:
    title = "SIMULAÇÃO (nada foi gravado)" if report.dry_run else f"Varredura: {report.status}"
    print(f"\n{title}")
    print(printable(f"  Dispositivo : {report.device}"))
    print(printable(f"  Pasta       : {report.root}"))
    if report.volume_key:
        print(printable(f"  Volume      : {report.volume_key}"))
    by = f" ({_counts(report.ignored_by)})" if report.ignored else ""
    print(
        f"  Arquivos    : {report.seen} ({human_size(report.total_bytes)})"
        f"  ignorados: {report.ignored}{by}"
    )
    if not report.dry_run:
        print(
            f"  Novos {report.new} · alterados {report.changed} · sem mudança "
            f"{report.unchanged} · removidos {report.removed}"
            + (f" · relidos por erro {report.retried}" if report.retried else "")
        )
        print(f"  Lidos       : {human_size(report.hashed_bytes)} em {elapsed:.1f}s")
    if report.by_system:
        print()
        print(
            _table(
                ["Sistema", "Arquivos"],
                [[s, n] for s, n in sorted(report.by_system.items())],
                right={1},
            )
        )


def _print_left_out(report: ScanReport) -> None:
    """O que a varredura não leu, e por quê."""
    if report.skipped_dirs:
        print(f"\n  Pastas puladas: {_counts(report.skipped_dirs)}")
        name = next((d for d in report.skipped_dirs if not d.startswith(".")), None)
        if name:
            print(f'    Tem jogos numa delas? Ponha "!{name.lower()}" em catalog.ignore_dirs.')
    if report.unfollowed:
        print(f"\n  {len(report.unfollowed)} link(s) não seguido(s):")
        for rel, why in report.unfollowed[:_LINKS_SHOWN]:
            print(printable(f"    - {rel}: {why}"))
        if len(report.unfollowed) > _LINKS_SHOWN:
            print(f"    … e mais {len(report.unfollowed) - _LINKS_SHOWN}")
    if report.errors:
        print(f"\n  {report.errors} problema(s). Primeiros:")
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
        print("Nenhum dispositivo varrido ainda. Use: emupipeline catalog scan PASTA --device NOME")
        return 0
    print(
        _table(
            ["Dispositivo", "Pasta", "Rótulo", "Arquivos", "Tamanho", "Última varredura"],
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
        print("DATs importados")
        print(
            _table(
                ["Nome", "Versão", "Jogos", "Arquivos"],
                [[d.name, d.version or "—", d.games, d.roms] for d in dat_rows],
                right={2, 3},
            )
        )
    else:
        print(
            "Nenhum DAT importado. Sem DAT, nada é identificado: "
            "emupipeline catalog import-dat ARQUIVO.dat"
        )
    print()
    if not summary:
        print("Nenhum arquivo no catálogo" + (f" para {args.device}." if args.device else "."))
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
                "Dispositivo",
                "Sistema",
                "Arquivos",
                "Tamanho",
                "Unidades",
                "Identif.",
                "Não identif.",
                "%",
                "Só rápido",
                "Erros",
            ],
            rows,
            right={2, 3, 4, 5, 6, 7, 8, 9},
        )
    )
    print(
        "\nUnidade: arquivo dentro de zip/7z, ou arquivo solto. "
        "'Só rápido': arquivos grandes com impressão digital rápida (use --full para hash completo)."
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
            f"⚠ A última varredura de {device} não terminou: o que falta pode só não ter "
            "sido lido. Varra de novo antes de copiar."
        )
    print(f"Iguais nos dois: {sum(diff.same.values())} jogo(s)")
    if not (diff.only_left or diff.only_right):
        print("Nada falta em nenhum dos dois.")
    _print_missing(diff.right, diff.only_left)
    _print_missing(diff.left, diff.only_right)
    _print_pairs("Iguais, com outro nome ou pasta", "=", diff.moved)
    _print_pairs("Mesmo nome, mas outro formato ou versão", "≠", diff.versions)
    _print_pairs("Mesmo nome, mas não deu para comparar", "?", diff.unknown)
    if diff.unknown:
        print(
            "  Um dos dois não foi lido por inteiro (veja os erros da varredura) ou foi lido de "
            "outro jeito. Varra os dois de novo com --rescan."
        )
    if args.csv:
        return _write_diff_csv(Path(args.csv).expanduser(), diff)
    return 0


_SHOWN = 20  # itens por lista na tela; o --csv tem todos


def _print_list(title: str, lines: list[str]) -> None:
    if not lines:
        return
    print(printable(f"\n{title}"))
    for line in lines[:_SHOWN]:
        print(printable(f"  {line}"))
    if len(lines) > _SHOWN:
        print(f"  … e mais {len(lines) - _SHOWN} (use --csv ARQUIVO para a lista inteira)")


def _print_missing(device: str, games: list[Game]) -> None:
    total = human_size(sum(g.bytes for g in games))
    _print_list(
        f"Falta em {device}: {len(games)} jogo(s), {total}",
        [f"{g.relpath}  ({human_size(g.bytes)})" for g in games],
    )


def _print_pairs(title: str, sign: str, pairs: list[tuple[Game, Game]]) -> None:
    _print_list(
        f"{title}: {len(pairs)} jogo(s)",
        [f"{a.relpath}  {sign}  {b.relpath}" for a, b in pairs],
    )


def _write_diff_csv(target: Path, diff: DeviceDiff) -> int:
    """A lista inteira em CSV; nunca escreve por cima de um arquivo que existe."""
    rows: list[tuple[str, str, str, str, int]] = []
    rows += [(f"falta em {diff.right}", g.system, g.relpath, "", g.bytes) for g in diff.only_left]
    rows += [(f"falta em {diff.left}", g.system, "", g.relpath, g.bytes) for g in diff.only_right]
    for status, pairs in (
        ("outro nome ou pasta", diff.moved),
        ("outro formato ou versao", diff.versions),
        ("nao deu para comparar", diff.unknown),
    ):
        rows += [(status, a.system, a.relpath, b.relpath, a.bytes) for a, b in pairs]
    try:
        with target.open("x", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["situacao", "sistema", diff.left, diff.right, "bytes"])
            writer.writerows(rows)
    except FileExistsError:
        print(printable(f"✗ {target} já existe; escolha outro nome."), file=sys.stderr)
        return 2
    except OSError as exc:
        print(printable(f"✗ Não foi possível gravar {target}: {exc}"), file=sys.stderr)
        return 2
    print(printable(f"\nLista inteira: {target}"))
    return 0


# ---------------------------------------------------------------------------
# Entrada
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Parser do comando `emupipeline catalog`."""
    parser = argparse.ArgumentParser(
        prog="emupipeline catalog",
        description="Catálogo de ROMs entre dispositivos (PC, Steam Deck, portáteis, HDs).",
    )
    parser.add_argument("--db", metavar="ARQUIVO", help="Arquivo do catálogo (catalog.db)")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMANDO")

    p = sub.add_parser("init", help="Cria o arquivo do catálogo")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("import-dat", help="Importa DATs (No-Intro, Redump, MAME, FBNeo)")
    p.add_argument("files", nargs="+", metavar="ARQUIVO")
    p.add_argument("--system", help="Sistema deste DAT (opcional)")
    p.set_defaults(func=cmd_import_dat)

    p = sub.add_parser("scan", help="Varre uma pasta de ROMs de um dispositivo")
    p.add_argument("path", metavar="PASTA")
    p.add_argument("--device", required=True, help="Nome do dispositivo: pc, steamdeck, hd-1…")
    p.add_argument("--system", help="Todos os arquivos são deste sistema (pasta de um sistema só)")
    p.add_argument(
        "--full", action="store_true", help="Hash completo também de arquivos grandes (lento)"
    )
    p.add_argument(
        "--rescan", action="store_true", help="Relê todos os arquivos, mesmo os sem mudança"
    )
    p.add_argument(
        "--threads",
        type=int,
        default=1,
        help="Arquivos lidos ao mesmo tempo (padrão 1; use 4+ em SSD)",
    )
    p.add_argument(
        "--no-detect-root",
        action="store_true",
        help="Não procura Emulation/roms ou roms dentro da pasta",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Só conta os arquivos. Não lê conteúdo, não grava nada",
    )
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("devices", help="Lista dispositivos e volumes varridos")
    p.set_defaults(func=cmd_devices)

    p = sub.add_parser("status", help="Resumo por dispositivo e sistema")
    p.add_argument("--device", help="Só este dispositivo")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("diff", help="Compara dois dispositivos: o que falta em cada um")
    p.add_argument("left", metavar="DISPOSITIVO")
    p.add_argument("right", metavar="OUTRO")
    p.add_argument("--system", help="Só este sistema (ex.: snes)")
    p.add_argument("--csv", metavar="ARQUIVO", help="Grava a lista inteira num arquivo novo")
    p.set_defaults(func=cmd_diff)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Executa `emupipeline catalog …`. Devolve o código de saída."""
    from emupipeline.catalog.db import CatalogError

    args = build_parser().parse_args(argv)
    if getattr(args, "threads", 1) < 1:
        print("--threads deve ser 1 ou mais.", file=sys.stderr)
        return 2
    try:
        return int(args.func(args, _settings(args.db)))
    except CatalogError as exc:
        print(printable(f"✗ {exc}"), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrompido.", file=sys.stderr)
        return 130
