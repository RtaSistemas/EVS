"""
EmuPipeline CLI — entry point formal (emupipeline = "emupipeline.cli:main").

Menu gerado dinamicamente a partir do registry de steps.
Modos: interativo | --pipeline | --step N | --web | --audit | --dry-run
"""

from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path


def _build_menu() -> str:
    from emupipeline.core.registry import autodiscover, get_all_steps
    autodiscover()

    groups: dict[str, list] = {}
    for cls in sorted(get_all_steps().values(), key=lambda c: (c.meta.group, c.meta.menu_number)):
        groups.setdefault(cls.meta.group, []).append(cls)

    w = 52
    lines = ["╔" + "═"*w + "╗", f"║{'  EmuPipeline v5.0':^{w}}║", "╠" + "═"*w + "╣"]
    for group_name, group_steps in groups.items():
        lines.append(f"║  {group_name:<{w-2}}║")
        for cls in group_steps:
            line = f"  {cls.meta.menu_number:>3}. {cls.meta.label}"
            lines.append(f"║{line:<{w}}║")
        lines.append("╠" + "═"*w + "╣")
    lines += [
        f"║{'  99. PIPELINE COMPLETO (automático)':<{w}}║",
        f"║{'   0. Sair':<{w}}║",
        "╚" + "═"*w + "╝",
    ]
    return "\n".join(lines)


def _make_step(cls: type, mode, audit=None) -> object:
    """Instancia step injetando mode e audit quando suportado."""
    import inspect
    sig = inspect.signature(cls.__init__)
    kwargs: dict = {}
    if "mode" in sig.parameters:
        kwargs["mode"] = mode
    if "audit" in sig.parameters:
        kwargs["audit"] = audit
    return cls(**kwargs)


def _load_dat():
    from emupipeline.core.config import cfg
    from emupipeline.core.dat_manager import DatMaster
    dat_path = cfg.get("paths", "dat_file")
    if not dat_path or not Path(str(dat_path)).exists():
        print(f"\n⚠  DAT não encontrado: {dat_path}")
        print("   Configure 'paths.dat_file' no config.yaml\n")
        return None
    return DatMaster(dat_path)


def _run_step_by_number(number: int, mode, audit=None) -> None:
    from emupipeline.core.registry import get_by_menu_number
    cls = get_by_menu_number(number)
    if cls is None:
        print(f"  Step '{number}' não encontrado.")
        return
    step = _make_step(cls, mode, audit)
    if cls.meta.requires_dat:
        dat = _load_dat()
        if dat is None:
            return
        step.run(dat=dat)
    else:
        step.run()


def _run_pipeline(
    dat=None,
    mode=None,
    audit=None,
    stop_on_error: bool = True,
    skip_steps: set[int] | None = None,
) -> None:
    """Pipeline programático sem prompts interativos (para uso em testes e scripts)."""
    from emupipeline.core.execution_mode import ExecutionMode as _EM
    from emupipeline.core.logger import setup_logger
    from emupipeline.core.metrics import MetricsCollector
    from emupipeline.core.registry import autodiscover, get_pipeline_steps

    if mode is None:
        mode = _EM.NORMAL

    autodiscover()
    log = setup_logger("Pipeline")
    pipeline_steps = get_pipeline_steps()
    if skip_steps:
        pipeline_steps = [c for c in pipeline_steps if c.meta.menu_number not in skip_steps]
    collector = MetricsCollector()

    for cls in pipeline_steps:
        try:
            step = _make_step(cls, mode, audit)
            if cls.meta.requires_dat:
                _dat = dat
                if _dat is None:
                    _dat = _load_dat()
                if _dat is None:
                    log.warning(f"DAT não disponível, pulando {cls.meta.id}")
                    continue
                step.run(dat=_dat)
            else:
                step.run()
            if hasattr(step, "last_metrics") and step.last_metrics is not None:
                collector.register(step.last_metrics)
        except Exception as exc:
            log.error(f"Erro em '{cls.meta.label}': {exc}")
            if stop_on_error:
                raise

    from emupipeline.core.config import cfg
    reports = cfg.get("paths", "output_reports")
    if reports:
        collector.export_json(Path(str(reports)) / "metrics.json")

    if audit is not None:
        if reports:
            audit.export_json(Path(str(reports)) / "audit_report.json")
            audit.export_html(Path(str(reports)) / "audit_report.html")


def run_full_pipeline(mode, audit=None) -> None:
    from emupipeline.core.logger import setup_logger
    from emupipeline.core.metrics import MetricsCollector
    from emupipeline.core.registry import get_pipeline_steps

    log = setup_logger("Pipeline")
    log.info("=" * 60)
    log.info("  PIPELINE COMPLETO")
    log.info("=" * 60)

    # Verifica ambiente antes de começar
    from emupipeline.core.config import cfg
    from emupipeline.core.env_checker import EnvironmentChecker
    checker = EnvironmentChecker(cfg.schema)
    checker.check_all()
    print(checker.report())
    if checker.has_critical_failures():
        raise SystemExit("\n❌ Corrija as dependências antes de continuar.")

    pipeline_steps = get_pipeline_steps()
    collector = MetricsCollector()
    dat = None

    for cls in pipeline_steps:
        log.info(f"\n>>> [{cls.meta.label}]")
        try:
            step = _make_step(cls, mode, audit)
            if cls.meta.requires_dat:
                if dat is None:
                    dat = _load_dat()
                if dat is None:
                    log.warning(f"DAT não disponível, pulando {cls.meta.id}")
                    continue
                step.run(dat=dat)
            else:
                step.run()
            if hasattr(step, "last_metrics") and step.last_metrics is not None:
                collector.register(step.last_metrics)
        except Exception as exc:
            log.error(f"Erro em '{cls.meta.label}': {exc}")
            traceback.print_exc()
            resp = input(f"\nErro em '{cls.meta.label}'. Continuar? (s/N): ").strip().lower()
            if resp != "s":
                log.warning("Pipeline interrompido.")
                return

    log.info("\n>>> Pipeline completo finalizado.")
    collector.print_summary()

    reports = cfg.get("paths", "output_reports")
    if reports:
        collector.export_json(Path(str(reports)) / "metrics.json")

    # Exporta relatório de auditoria
    if audit is not None:
        if reports:
            audit.export_json(Path(str(reports)) / "audit_report.json")
            audit.export_html(Path(str(reports)) / "audit_report.html")
            audit.print_summary()


def interactive_menu(mode, audit=None) -> None:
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
            run_full_pipeline(mode, audit)
        elif opt.isdigit():
            try:
                _run_step_by_number(int(opt), mode, audit)
            except KeyboardInterrupt:
                print("\n  Interrompido.")
            except Exception as exc:
                print(f"  Erro: {exc}")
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
    serve(host=host, port=port, open_browser=open_browser)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="emupipeline",
        description="EmuPipeline v5 — Gerenciador de biblioteca de emulação",
    )
    parser.add_argument("--pipeline",    action="store_true",
                        help="Executa pipeline completo sem menu")
    parser.add_argument("--step",        metavar="NUM", type=int,
                        help="Executa step pelo número do menu")
    parser.add_argument("--dry-run",     action="store_true",
                        help="Simula sem modificar arquivos")
    parser.add_argument("--audit",       action="store_true",
                        help="Gera relatório de operações sem modificar disco")
    parser.add_argument("--config",      metavar="PATH",
                        help="Caminho alternativo para config.yaml")
    parser.add_argument("--web",         action="store_true",
                        help="Abre o painel web (requer: pip install emupipeline[web])")
    parser.add_argument("--host",        default="127.0.0.1",
                        help="Endereço do painel web (padrão: 127.0.0.1, só este computador)")
    parser.add_argument("--port",        type=int, default=8765,
                        help="Porta do painel web (padrão: 8765)")
    parser.add_argument("--no-browser",  action="store_true",
                        help="Com --web: não abre o navegador automaticamente")
    parser.add_argument("--tui",         action="store_true",
                        help=argparse.SUPPRESS)  # TUI removida; opção mantida só para avisar
    parser.add_argument("--check-env",   action="store_true",
                        help="Verifica dependências e sai")
    parser.add_argument("--list-steps",  action="store_true",
                        help="Lista todos os steps registrados e sai")
    parser.add_argument("--threads",     metavar="N", type=int,
                        help="Sobrescreve global.threads do config em tempo de execução")
    parser.add_argument("--skip",        metavar="NUM[,NUM...]",
                        help="Números de menu dos steps a pular no pipeline (ex: 3,7)")
    err_group = parser.add_mutually_exclusive_group()
    err_group.add_argument("--stop-on-error",     action="store_true", default=True,
                           help="Interrompe o pipeline no primeiro erro (padrão)")
    err_group.add_argument("--continue-on-error", action="store_true",
                           help="Continua o pipeline mesmo após erros em steps")
    parser.add_argument("--version",     action="version",
                        version="%(prog)s 5.0.0")
    return parser.parse_args()


def main() -> None:
    # `emupipeline catalog …` tem subcomandos próprios.
    if len(sys.argv) > 1 and sys.argv[1] == "catalog":
        from emupipeline.catalog.cli import main as catalog_main
        raise SystemExit(catalog_main(sys.argv[2:]))

    args = parse_args()

    # Config alternativo
    if args.config:
        import os
        os.environ["EMUPIPELINE_CONFIG"] = args.config
        from emupipeline.core.config import cfg
        cfg.reload()

    # Determina modo de execução
    from emupipeline.core.execution_mode import AuditReport, ExecutionMode
    if args.audit:
        mode  = ExecutionMode.AUDIT
        audit = AuditReport()
    elif args.dry_run:
        mode  = ExecutionMode.DRY_RUN
        audit = None
    else:
        mode  = ExecutionMode.NORMAL
        audit = None

    if mode != ExecutionMode.NORMAL:
        label = "AUDIT" if args.audit else "DRY-RUN"
        from emupipeline.core.logger import setup_logger
        setup_logger("CLI").warning(f"Modo {label} ativado.")

    # --threads: sobrescreve global.threads após carregamento do config
    if args.threads:
        from emupipeline.core.config import cfg
        try:
            cfg.get("global").threads = args.threads
        except (AttributeError, TypeError):
            pass  # Pydantic frozen ou _NS sem setter — ignora silenciosamente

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
            print(f"{cls.meta.menu_number:>4}  {cls.meta.id:<22} {cls.meta.group:<22} {order:>8}  {cls.meta.label}")
        raise SystemExit(0)

    # Verifica ambiente e sai
    if hasattr(args, "check_env") and args.check_env:
        from emupipeline.core.config import cfg
        from emupipeline.core.env_checker import EnvironmentChecker
        checker = EnvironmentChecker(cfg.schema)
        checker.check_all()
        print(checker.report())
        raise SystemExit(1 if checker.has_critical_failures() else 0)

    if args.tui:
        print("A interface de terminal (--tui) foi removida.")
        print("Use o painel web:  emupipeline --web")
        raise SystemExit(2)

    try:
        if args.web:
            _launch_web(args.host, args.port, open_browser=not args.no_browser)
        elif args.pipeline:
            skip = {int(n) for n in args.skip.split(",") if n.strip()} if args.skip else None
            stop = not args.continue_on_error
            _run_pipeline(mode=mode, audit=audit, stop_on_error=stop, skip_steps=skip)
        elif args.step is not None:
            _run_step_by_number(args.step, mode, audit)
        else:
            interactive_menu(mode, audit)
    except KeyboardInterrupt:
        print("\nSaindo.")
    except SystemExit:
        raise
    except Exception as exc:
        print(f"\nErro fatal: {exc}", file=sys.stderr)
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
