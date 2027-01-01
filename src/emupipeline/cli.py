"""
EmuPipeline CLI — entry point formal (emupipeline = "emupipeline.cli:main").

Menu gerado dinamicamente a partir do registry de steps.
Modos: interativo | --pipeline | --step N | --web | --audit | --dry-run
"""

from __future__ import annotations

import argparse
import sys
import traceback
from typing import TYPE_CHECKING, Any

from emupipeline import __version__

if TYPE_CHECKING:
    from emupipeline.core.execution_mode import AuditReport, ExecutionMode
    from emupipeline.core.pipeline import PipelineResult
    from emupipeline.core.step_interface import StepProtocol


def _build_menu() -> str:
    from emupipeline.core.registry import autodiscover, get_all_steps

    autodiscover()

    groups: dict[str, list[Any]] = {}
    for cls in sorted(get_all_steps().values(), key=lambda c: (c.meta.group, c.meta.menu_number)):
        groups.setdefault(cls.meta.group, []).append(cls)

    w = 52
    lines = ["╔" + "═" * w + "╗", f"║{'  EmuPipeline v5.0':^{w}}║", "╠" + "═" * w + "╣"]
    for group_name, group_steps in groups.items():
        lines.append(f"║  {group_name:<{w - 2}}║")
        for cls in group_steps:
            line = f"  {cls.meta.menu_number:>3}. {cls.meta.label}"
            lines.append(f"║{line:<{w}}║")
        lines.append("╠" + "═" * w + "╣")
    lines += [
        f"║{'  99. PIPELINE COMPLETO (automático)':<{w}}║",
        f"║{'   0. Sair':<{w}}║",
        "╚" + "═" * w + "╝",
    ]
    return "\n".join(lines)


_STATE_ICON = {
    "done": "✓",
    "error": "✗",
    "skipped": "–",
    "cancelled": "■",
    "pending": "○",
    "running": "►",
}


def _print_result(result: PipelineResult) -> None:
    """Resumo da execução no terminal."""
    from emupipeline.core.progress import printable

    print("\n" + "─" * 60)
    for step in result.steps:
        duration = step.to_dict()["duration_s"]
        took = f"{duration:7.1f}s" if duration is not None else "        "
        print(
            f"  {_STATE_ICON.get(step.state, '?')} {step.menu_number:>3}. {step.label:<42} {took}"
        )
        if step.error:
            print(printable(f"        {step.error}"))
    label = {"done": "concluída", "failed": "terminou com erro", "cancelled": "cancelada"}.get(
        result.status, result.status
    )
    print(f"\n  Execução {label}.")
    if result.reports:
        print(printable(f"  Relatórios: {', '.join(result.reports)}"))
    from emupipeline.core.pipeline import trash_summary_line

    t = result.trash
    line = trash_summary_line(int(t.get("files", 0)), int(t.get("bytes", 0)), result.run_id)
    if line:
        print(f"  {line}")


def _run_step_by_number(
    number: int,
    mode: ExecutionMode,
    audit: AuditReport | None = None,
    threads: int | None = None,
    reverify: bool = False,
) -> PipelineResult | None:
    """Roda um step pelo número do menu."""
    from emupipeline.core.pipeline import Pipeline
    from emupipeline.core.registry import get_by_menu_number

    cls = get_by_menu_number(number)
    if cls is None:
        print(f"  Step '{number}' não encontrado.")
        return None
    result = Pipeline([cls], mode, audit=audit, threads=threads, reverify=reverify).run()
    _print_result(result)
    return result


def _without_unused(steps: list[type[StepProtocol]]) -> list[type[StepProtocol]]:
    """
    Tira do pipeline os steps cuja entrada a pessoa nunca configurou, e diz quais.

    Quem não tem vídeos parava no step 8 e ficava sem o gamelist (step 9). Uma pasta
    configurada que não existe (disco desligado?) continua sendo erro do step.
    """
    from emupipeline.core.config import get_config
    from emupipeline.core.needs import missing_inputs

    cfg = get_config()
    kept = []
    for cls in steps:
        unused = [m for m in missing_inputs(cls.meta.needs, cfg) if m.unused]
        if not unused:
            kept.append(cls)
            continue
        what = ", ".join(f"{m.label} ({m.key})" for m in unused)
        print(f"  – {cls.meta.menu_number:>3}. {cls.meta.label}: fora, falta configurar {what}")
    if not kept:
        raise SystemExit(
            "\nNenhum step do pipeline tem o que precisa. Configure as pastas: "
            "emupipeline --web, ou emupipeline config set"
        )
    return kept


def _run_pipeline(  # noqa: PLR0913 — opções nomeadas; um objeto de opções não deixaria mais claro
    dat: Any = None,
    mode: ExecutionMode | None = None,
    audit: AuditReport | None = None,
    stop_on_error: bool = True,
    skip_steps: set[int] | None = None,
    threads: int | None = None,
    reverify: bool = False,
) -> PipelineResult:
    """Pipeline automático sem perguntas (para --pipeline, scripts e testes)."""
    from emupipeline.core.execution_mode import ExecutionMode as _EM
    from emupipeline.core.pipeline import Pipeline
    from emupipeline.core.registry import autodiscover, get_pipeline_steps

    autodiscover()
    chosen = [c for c in get_pipeline_steps() if c.meta.menu_number not in (skip_steps or set())]
    steps = _without_unused(chosen)
    return Pipeline(
        steps,
        mode or _EM.NORMAL,
        audit=audit,
        stop_on_error=stop_on_error,
        threads=threads,
        reverify=reverify,
        dat=dat,
    ).run()


def _run_favorite(args: argparse.Namespace) -> PipelineResult:
    """`--favorite NOME`: o que foi salvo; o que vier na linha de comando vale mais."""
    from emupipeline.core import favorites
    from emupipeline.core.execution_mode import AuditReport, ExecutionMode
    from emupipeline.core.pipeline import Pipeline

    fav = favorites.get(args.favorite)
    classes = favorites.step_classes(fav)
    asked = "audit" if args.audit else "dry-run" if args.dry_run else fav.mode
    mode = {
        "normal": ExecutionMode.NORMAL,
        "dry-run": ExecutionMode.DRY_RUN,
        "audit": ExecutionMode.AUDIT,
    }[asked]
    print(f"  Favorito '{fav.name}': {favorites.MODE_LABELS[asked]}, {len(classes)} step(s)")
    return Pipeline(
        classes,
        mode,
        audit=AuditReport() if mode == ExecutionMode.AUDIT else None,
        stop_on_error=fav.stop_on_error and not args.continue_on_error,
        threads=args.threads if args.threads is not None else fav.threads,
        reverify=fav.reverify or args.reverify,
        keep_order=True,
    ).run()


def run_full_pipeline(
    mode: ExecutionMode, audit: AuditReport | None = None, threads: int | None = None
) -> PipelineResult | None:
    """Opção 99 do menu: verifica as ferramentas, roda o pipeline e pergunta se segue após erro."""
    from emupipeline.core.config import get_config

    cfg = get_config()
    from emupipeline.core.env_checker import EnvironmentChecker
    from emupipeline.core.pipeline import Pipeline, StepRun
    from emupipeline.core.registry import get_pipeline_steps

    checker = EnvironmentChecker(cfg)
    checker.check_all()
    print(checker.report())
    if checker.has_critical_failures():
        raise SystemExit(
            "\n❌ Corrija as dependências antes de continuar."
            "\n   Para instalar o que falta: emupipeline tools install --missing"
        )

    def ask(step: StepRun) -> bool:
        resp = input(f"\nErro em '{step.label}'. Continuar? (s/N): ").strip().lower()
        return resp == "s"

    result = Pipeline(
        _without_unused(get_pipeline_steps()),
        mode,
        audit=audit,
        threads=threads,
        decide_continue=ask,
    ).run()
    _print_result(result)
    if audit is not None:
        print(audit.summary_text())
    return result


def interactive_menu(
    mode: ExecutionMode, audit: AuditReport | None = None, threads: int | None = None
) -> None:
    """Menu numerado no terminal."""
    from emupipeline.core.registry import autodiscover

    autodiscover()

    while True:
        print(_build_menu())
        try:
            opt = input("Opção: ").strip()
        except EOFError:
            break

        if opt == "0":
            print("Saindo.")
            break
        if opt == "99":
            run_full_pipeline(mode, audit, threads)
        elif opt.isdigit():
            try:
                _run_step_by_number(int(opt), mode, audit, threads)
            except KeyboardInterrupt:
                print("\n  Interrompido.")
        else:
            print(f"  Opção '{opt}' inválida.")


def _launch_web(host: str, port: int, open_browser: bool = True) -> None:
    """Inicia o painel web. Mostra como instalar o extra se faltar FastAPI/uvicorn."""
    try:
        from emupipeline.web.server import serve
    except ImportError as exc:
        print(f"❌  O painel web precisa de pacotes extras ({exc.name}):")
        print('   pip install "emupipeline[web]"')
        raise SystemExit(1) from None
    serve(host=host, port=port, open_browser=open_browser, announce=print)


def _menu_numbers(text: str) -> set[int]:
    """`--skip 3,7` → {3, 7}; texto que não é lista de números é erro do argparse (código 2).

    Parte vazia (`3,` ou `3,,7`) é ignorada; sem número nenhum, é erro.
    """
    parts = [p for p in (p.strip() for p in text.split(",")) if p]
    if not parts or not all(p.isdigit() for p in parts):
        raise argparse.ArgumentTypeError(
            f"'{text}' não é uma lista de números de step (ex.: 3,7; veja --list-steps)"
        )
    return {int(p) for p in parts}


def _thread_count(text: str) -> int:
    """`--threads N`: um número inteiro de 1 para cima; senão, erro do argparse (código 2)."""
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"'{text}' não serve: use um número de 1 para cima")
    return value


def _check_step_numbers(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """--step e --skip só com números de steps que existem (o registro); senão, código 2."""
    if args.skip is not None and not args.pipeline:
        parser.error("--skip só vale com --pipeline")
    if args.step is None and args.skip is None:
        return
    from emupipeline.core.registry import autodiscover, get_all_steps

    autodiscover()
    steps = {c.meta.menu_number: c for c in get_all_steps().values()}
    if args.step is not None and args.step not in steps:
        parser.error(f"--step: o step {args.step} não existe (veja --list-steps)")
    for number in sorted(args.skip or ()):
        if number not in steps:
            parser.error(f"--skip: o step {number} não existe (veja --list-steps)")
        if steps[number].meta.pipeline_order >= 999:
            parser.error(f"--skip: o step {number} não faz parte do pipeline (veja --list-steps)")


_COMMANDS = """\
sem opções, abre o menu numerado. Outros comandos (cada um tem --help):
  emupipeline config         ver e mudar a configuração, com histórico
  emupipeline tools          verificar e instalar os programas externos
  emupipeline favorites      guardar e listar sequências de steps
  emupipeline trash          listar, restaurar e apagar os originais guardados
  emupipeline catalog        catálogo das ROMs de cada dispositivo
  emupipeline dats           baixar e conferir DATs
  emupipeline archive        empacotar DATs e conferir o pacote
  emupipeline upscale-bench  medir os modelos de upscale na sua placa

para começar: emupipeline --web
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="emupipeline",
        description="EmuPipeline v5 — Gerenciador de biblioteca de emulação",
        epilog=_COMMANDS,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    # O que rodar: um só por vez (antes, --step com --pipeline rodava o pipeline inteiro).
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--pipeline", action="store_true", help="Executa pipeline completo sem menu")
    what.add_argument("--step", metavar="NUM", type=int, help="Executa step pelo número do menu")
    what.add_argument(
        "--favorite",
        metavar="NOME",
        help="Roda um favorito: os steps, a ordem e as opções salvas (veja: emupipeline favorites list)",
    )
    # Simular ou auditar: um só (antes, os dois juntos rodavam só a auditoria, calado).
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--dry-run", action="store_true", help="Simula sem modificar arquivos")
    how.add_argument(
        "--audit", action="store_true", help="Gera relatório de operações sem modificar disco"
    )
    what.add_argument(
        "--web",
        action="store_true",
        help="Abre o painel web (requer: pip install emupipeline[web])",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Endereço do painel web (padrão: 127.0.0.1, só este computador)",
    )
    parser.add_argument("--port", type=int, default=8765, help="Porta do painel web (padrão: 8765)")
    parser.add_argument(
        "--no-browser", action="store_true", help="Com --web: não abre o navegador automaticamente"
    )
    parser.add_argument(
        "--tui", action="store_true", help=argparse.SUPPRESS
    )  # TUI removida; opção mantida só para avisar
    parser.add_argument("--check-env", action="store_true", help="Verifica dependências e sai")
    parser.add_argument(
        "--list-steps", action="store_true", help="Lista todos os steps registrados e sai"
    )
    parser.add_argument(
        "--threads",
        metavar="N",
        type=_thread_count,
        help="Sobrescreve global.threads do config em tempo de execução",
    )
    parser.add_argument(
        "--reverify",
        action="store_true",
        help="Só o step 12 (comprimir): confere os CHD/RVZ/CSO que já existem e refaz os que falharem",
    )
    parser.add_argument(
        "--skip",
        metavar="NUM[,NUM...]",
        type=_menu_numbers,
        help="Com --pipeline: números de menu dos steps a pular (ex: 3,7)",
    )
    err_group = parser.add_mutually_exclusive_group()
    err_group.add_argument(
        "--stop-on-error",
        action="store_true",
        default=True,
        help="Interrompe o pipeline no primeiro erro (padrão)",
    )
    err_group.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Continua o pipeline mesmo após erros em steps",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args()
    _check_step_numbers(parser, args)
    return args


def main() -> None:  # noqa: C901, PLR0912, PLR0915 — função longa já existente; dividir pede testes por ramo (pendente)
    # `emupipeline catalog …` tem subcomandos próprios.
    if len(sys.argv) > 1 and sys.argv[1] == "catalog":
        from emupipeline.catalog.cli import main as catalog_main

        raise SystemExit(catalog_main(sys.argv[2:]))
    # `emupipeline archive …`: empacotar o que foi baixado (EVS-WO-008).
    if len(sys.argv) > 1 and sys.argv[1] == "archive":
        from emupipeline.archive.cli import main as archive_main

        raise SystemExit(archive_main(sys.argv[2:]))

    # `emupipeline dats …`: baixar e conferir DATs (EVS-WO-008).
    if len(sys.argv) > 1 and sys.argv[1] == "dats":
        from emupipeline.dats.cli import main as dats_main

        raise SystemExit(dats_main(sys.argv[2:]))

    # `emupipeline config …`: a configuração no terminal (EVS-WO-006).
    if len(sys.argv) > 1 and sys.argv[1] == "config":
        from emupipeline.config.cli import main as config_main

        raise SystemExit(config_main(sys.argv[2:]))

    # `emupipeline favorites …`: steps, ordem e opções com um nome.
    if len(sys.argv) > 1 and sys.argv[1] == "favorites":
        from emupipeline.favorites.cli import main as favorites_main

        raise SystemExit(favorites_main(sys.argv[2:]))

    if len(sys.argv) > 1 and sys.argv[1] == "trash":
        from emupipeline.trash.cli import main as trash_main

        raise SystemExit(trash_main(sys.argv[2:]))

    if len(sys.argv) > 1 and sys.argv[1] == "upscale-bench":
        from emupipeline.upscale_bench import main as bench_main

        raise SystemExit(bench_main(sys.argv[2:]))

    # `emupipeline tools …`: verificar e instalar ferramentas externas.
    if len(sys.argv) > 1 and sys.argv[1] == "tools":
        from emupipeline.tools.cli import main as tools_main

        raise SystemExit(tools_main(sys.argv[2:]))

    args = parse_args()

    from emupipeline.core.config import NotConfigured

    # Determina modo de execução
    from emupipeline.core.execution_mode import AuditReport, ExecutionMode
    from emupipeline.core.favorites import FavoriteError
    from emupipeline.core.runlock import RunInProgress

    if args.audit:
        mode = ExecutionMode.AUDIT
        audit = AuditReport()
    elif args.dry_run:
        mode = ExecutionMode.DRY_RUN
        audit = None
    else:
        mode = ExecutionMode.NORMAL
        audit = None

    if mode != ExecutionMode.NORMAL:
        label = "AUDIT" if args.audit else "DRY-RUN"
        from emupipeline.core.logger import setup_logger

        setup_logger("CLI").warning(f"Modo {label} ativado.")

    # --threads vale só para esta execução (não altera o config global).
    threads: int | None = args.threads

    # --list-steps: imprime registry e sai
    if args.list_steps:
        from emupipeline.core.registry import autodiscover, get_all_steps

        autodiscover()
        steps = sorted(get_all_steps().values(), key=lambda c: c.meta.menu_number)
        w = 52
        print(f"\n{'#':>4}  {'ID':<22} {'Grupo':<22} {'Pipeline':>8}  Label")
        print("─" * (w + 30))
        for cls in steps:
            order = str(cls.meta.pipeline_order) if cls.meta.pipeline_order < 999 else "—"
            print(
                f"{cls.meta.menu_number:>4}  {cls.meta.id:<22} {cls.meta.group:<22} {order:>8}  {cls.meta.label}"
            )
        raise SystemExit(0)

    # Verifica ambiente e sai
    if hasattr(args, "check_env") and args.check_env:
        from emupipeline.core.config import get_config
        from emupipeline.core.config_schema import ConfigError

        try:
            cfg = get_config()
        except NotConfigured as exc:
            print(f"\n{exc}", file=sys.stderr)
            raise SystemExit(2) from None
        except ConfigError as exc:
            print(exc.code, file=sys.stderr)
            raise SystemExit(2) from None
        from emupipeline.core.env_checker import EnvironmentChecker

        checker = EnvironmentChecker(cfg)
        checker.check_all()
        print(checker.report())
        if checker.has_critical_failures():
            print("\nPara instalar o que falta: emupipeline tools install --missing")
        raise SystemExit(1 if checker.has_critical_failures() else 0)

    if args.tui:
        print("A interface de terminal (--tui) foi removida.")
        print("Use o painel web:  emupipeline --web")
        raise SystemExit(2)

    try:
        if args.web:
            _launch_web(args.host, args.port, open_browser=not args.no_browser)
        elif args.pipeline:
            skip = args.skip  # conjunto de números já conferido em parse_args
            stop = not args.continue_on_error
            result = _run_pipeline(
                mode=mode,
                audit=audit,
                stop_on_error=stop,
                skip_steps=skip,
                threads=threads,
                reverify=args.reverify,
            )
            _print_result(result)
            raise SystemExit(0 if result.status == "done" else 1)
        elif args.favorite is not None:
            result = _run_favorite(args)
            _print_result(result)
            raise SystemExit(0 if result.status == "done" else 1)
        elif args.step is not None:
            step_result = _run_step_by_number(args.step, mode, audit, threads, args.reverify)
            raise SystemExit(0 if step_result is not None and step_result.status == "done" else 1)
        else:
            interactive_menu(mode, audit, threads)
    except KeyboardInterrupt:
        print("\nSaindo.")
        sys.exit(130)  # 128 + SIGINT: quem chamou (script, CI) vê que foi interrompido
    except SystemExit:
        raise
    except (NotConfigured, RunInProgress, FavoriteError) as exc:
        print(f"\n{exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:  # noqa: BLE001 — última barreira: mostra o erro e sai com código 1
        from emupipeline.core.space import disk_full

        full = disk_full(exc)
        if full:
            print(f"\nParou: {full}", file=sys.stderr)
            sys.exit(1)
        print(f"\nErro fatal: {exc}", file=sys.stderr)
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
