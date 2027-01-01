"""
EmuPipeline CLI — formal entry point (emupipeline = "emupipeline.cli:main").

The menu comes from the register of steps.
Modes: interactive | --pipeline | --step NAME | --web | --audit | --dry-run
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


def _menu_steps() -> list[type[StepProtocol]]:
    """The steps in the sequence of the menu: option 1 is the first."""
    from emupipeline.core.registry import steps_by_group

    return [cls for group in steps_by_group().values() for cls in group]


def _build_menu() -> str:
    from emupipeline.core.registry import steps_by_group

    option = {cls.meta.id: n for n, cls in enumerate(_menu_steps(), 1)}

    w = 52
    lines = ["╔" + "═" * w + "╗", f"║{f'EmuPipeline {__version__}':^{w}}║", "╠" + "═" * w + "╣"]
    for group_name, group_steps in steps_by_group().items():
        lines.append(f"║  {group_name:<{w - 2}}║")
        for cls in group_steps:
            line = f"  {option[cls.meta.id]:>3}. {cls.meta.label}"
            lines.append(f"║{line:<{w}}║")
        lines.append("╠" + "═" * w + "╣")
    lines += [
        f"║{'  99. FULL PIPELINE (automatic)':<{w}}║",
        f"║{'   0. Exit':<{w}}║",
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
    """Summary of the run in the terminal."""
    from emupipeline.core.progress import printable

    print("\n" + "─" * 60)
    for step in result.steps:
        duration = step.to_dict()["duration_s"]
        took = f"{duration:7.1f}s" if duration is not None else "        "
        print(f"  {_STATE_ICON.get(step.state, '?')} {step.label:<42} {took}")
        if step.error:
            print(printable(f"        {step.error}"))
    label = {"done": "completed", "failed": "stopped with an error", "cancelled": "cancelled"}.get(
        result.status, result.status
    )
    print(f"\n  Run {label}.")
    if result.reports:
        print(printable(f"  Reports: {', '.join(result.reports)}"))
    from emupipeline.core.pipeline import trash_summary_line

    t = result.trash
    line = trash_summary_line(int(t.get("files", 0)), int(t.get("bytes", 0)), result.run_id)
    if line:
        print(f"  {line}")


def _run_step(
    cls: type[StepProtocol],
    mode: ExecutionMode,
    audit: AuditReport | None = None,
    threads: int | None = None,
    reverify: bool = False,
) -> PipelineResult:
    """Run a step and show the summary."""
    from emupipeline.core.pipeline import Pipeline

    result = Pipeline([cls], mode, audit=audit, threads=threads, reverify=reverify).run()
    _print_result(result)
    return result


def _without_unused(steps: list[type[StepProtocol]]) -> list[type[StepProtocol]]:
    """
    Remove from the pipeline the steps with an input that the person never configured, and name
    them.

    A user without videos stopped at the videos and got no gamelist. A configured folder that does
    not exist (disk removed?) is still an error of the step.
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
        print(f"  – {cls.meta.label}: not included, configure {what}")
    if not kept:
        raise SystemExit(
            "\nNo step of the pipeline has what it needs. Configure the folders: emupipeline "
            "--web, or emupipeline config set"
        )
    return kept


def _run_pipeline(  # noqa: PLR0913 — named options; an object of options would not be clearer
    dat: Any = None,
    mode: ExecutionMode | None = None,
    audit: AuditReport | None = None,
    stop_on_error: bool = True,
    skip_steps: set[str] | None = None,
    threads: int | None = None,
    reverify: bool = False,
) -> PipelineResult:
    """Automatic pipeline without questions (for --pipeline, scripts, and tests)."""
    from emupipeline.core.execution_mode import ExecutionMode as _EM
    from emupipeline.core.pipeline import Pipeline
    from emupipeline.core.registry import autodiscover, get_pipeline_steps

    autodiscover()
    chosen = [c for c in get_pipeline_steps() if c.meta.id not in (skip_steps or set())]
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
    """`--favorite NAME`: what was saved; the options of the command line win."""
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
    print(f"  Favorite '{fav.name}': {favorites.MODE_LABELS[asked]}, {len(classes)} step(s)")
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
    """Option 99 of the menu: check the tools, run the pipeline, and ask if it continues after an
    error."""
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
            "\n❌ Correct the dependencies before you continue.\n   To install the missing "
            "tools: emupipeline tools install --missing"
        )

    def ask(step: StepRun) -> bool:
        resp = input(f"\nError in '{step.label}'. Continue? (y/N): ").strip().lower()
        return resp in ("y", "yes")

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
    """Menu with numbers in the terminal."""
    steps = _menu_steps()

    while True:
        print(_build_menu())
        try:
            opt = input("Option: ").strip()
        except EOFError:
            break

        if opt == "0":
            print("The program stops.")
            break
        if opt == "99":
            run_full_pipeline(mode, audit, threads)
        elif opt.isdecimal() and 1 <= int(opt) <= len(steps):
            try:
                _run_step(steps[int(opt) - 1], mode, audit, threads)
            except KeyboardInterrupt:
                print("\n  Interrupted.")
        else:
            print(f"  The option '{opt}' is not valid.")


def _launch_web(host: str, port: int, open_browser: bool = True) -> None:
    """Start the web panel. Tell how to install the extra if FastAPI/uvicorn is missing."""
    try:
        from emupipeline.web.server import serve
    except ImportError as exc:
        print(f"❌  The web panel needs more packages ({exc.name}):")
        print('   pip install "emupipeline[web]"')
        raise SystemExit(1) from None
    serve(host=host, port=port, open_browser=open_browser, announce=print)


def _step_name(text: str) -> str:
    """The name of a step that exists; if not, an argparse error (code 2)."""
    from emupipeline.core.registry import find_step

    try:
        return find_step(text).meta.id
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _step_names(text: str) -> set[str]:
    """`--skip convert_webp,optimize_videos` → the names. An empty part (one more comma) does not
    count."""
    parts = [p for p in (p.strip() for p in text.split(",")) if p]
    if not parts:
        raise argparse.ArgumentTypeError("give the name of a step (see emupipeline --list-steps)")
    return {_step_name(p) for p in parts}


def _thread_count(text: str) -> int:
    """`--threads N`: an integer of 1 or more; if not, an argparse error (code 2)."""
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"'{text}' is not correct: use a number that is 1 or more")
    return value


def _check_skip(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """--skip only with --pipeline, and only with steps of the pipeline; if not, code 2."""
    if args.skip is None:
        return
    if not args.pipeline:
        parser.error("--skip is only for use with --pipeline")
    from emupipeline.core.registry import find_step

    for name in sorted(args.skip):
        if find_step(name).meta.pipeline_order >= 999:
            parser.error(f"--skip: the step {name} is not in the pipeline (see --list-steps)")


_COMMANDS = """\
without options, the numbered menu opens. Other commands (each one has --help):
  emupipeline config         show and change the configuration, with history
  emupipeline tools          check and install the external programs
  emupipeline favorites      save and list sequences of steps
  emupipeline trash          list, restore, and delete the kept files
  emupipeline catalog        catalog of the ROMs of each device
  emupipeline dats           download and check DATs
  emupipeline archive        pack DATs and check the pack
  emupipeline upscale-bench  measure the upscale models on your GPU

to start: emupipeline --web
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="emupipeline",
        description="EmuPipeline — Manager for an emulation library",
        epilog=_COMMANDS,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    # What to run: only one at a time (before, --step with --pipeline ran the full pipeline).
    what = parser.add_mutually_exclusive_group()
    what.add_argument(
        "--pipeline", action="store_true", help=("Run the full pipeline without the menu")
    )
    what.add_argument(
        "--step",
        metavar="STEP",
        type=_step_name,
        help="Run one step by its name (example: convert_webp; see --list-steps)",
    )
    what.add_argument(
        "--favorite",
        metavar="NAME",
        help=("Run a favorite: its steps, sequence, and options (see: emupipeline favorites list)"),
    )
    # Simulate or audit: only one (before, the two together ran only the audit, without a message).
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--dry-run", action="store_true", help="Simulate. No file changes")
    how.add_argument(
        "--audit", action="store_true", help="Make a report of the operations. No file changes"
    )
    what.add_argument(
        "--web",
        action="store_true",
        help="Open the web panel (needs: pip install emupipeline[web])",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Address of the web panel (default: 127.0.0.1, only this computer)",
    )
    parser.add_argument(
        "--port", type=int, default=8765, help=("Port of the web panel (default: 8765)")
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help=("With --web: do not open the browser automatically"),
    )
    parser.add_argument(
        "--tui", action="store_true", help=argparse.SUPPRESS
    )  # TUI removed; the option stays only to tell this
    parser.add_argument(
        "--check-env", action="store_true", help=("Check the dependencies and stop")
    )
    parser.add_argument("--list-steps", action="store_true", help="List all the steps and stop")
    parser.add_argument(
        "--threads",
        metavar="N",
        type=_thread_count,
        help="Replace global.threads of the configuration for this run",
    )
    parser.add_argument(
        "--reverify",
        action="store_true",
        help=(
            "Only for the step compress_roms: check the CHD/RVZ/CSO files that exist and "
            "make the bad ones again"
        ),
    )
    parser.add_argument(
        "--skip",
        metavar="STEP[,STEP...]",
        type=_step_names,
        help="With --pipeline: steps to skip (example: convert_webp,optimize_videos)",
    )
    err_group = parser.add_mutually_exclusive_group()
    err_group.add_argument(
        "--stop-on-error",
        action="store_true",
        default=True,
        help="Stop the pipeline at the first error (default)",
    )
    err_group.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Continue the pipeline after a step has an error",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args()
    _check_skip(parser, args)
    return args


def main() -> None:  # noqa: C901, PLR0912, PLR0915 — long function that existed; a split needs tests for each branch (pending)
    # `emupipeline catalog …` has its own subcommands.
    if len(sys.argv) > 1 and sys.argv[1] == "catalog":
        from emupipeline.catalog.cli import main as catalog_main

        raise SystemExit(catalog_main(sys.argv[2:]))
    # `emupipeline archive …`: pack what was downloaded (EVS-WO-008).
    if len(sys.argv) > 1 and sys.argv[1] == "archive":
        from emupipeline.archive.cli import main as archive_main

        raise SystemExit(archive_main(sys.argv[2:]))

    # `emupipeline dats …`: download and check DATs (EVS-WO-008).
    if len(sys.argv) > 1 and sys.argv[1] == "dats":
        from emupipeline.dats.cli import main as dats_main

        raise SystemExit(dats_main(sys.argv[2:]))

    # `emupipeline config …`: the configuration in the terminal (EVS-WO-006).
    if len(sys.argv) > 1 and sys.argv[1] == "config":
        from emupipeline.config.cli import main as config_main

        raise SystemExit(config_main(sys.argv[2:]))

    # `emupipeline favorites …`: steps, sequence, and options with a name.
    if len(sys.argv) > 1 and sys.argv[1] == "favorites":
        from emupipeline.favorites.cli import main as favorites_main

        raise SystemExit(favorites_main(sys.argv[2:]))

    if len(sys.argv) > 1 and sys.argv[1] == "trash":
        from emupipeline.trash.cli import main as trash_main

        raise SystemExit(trash_main(sys.argv[2:]))

    if len(sys.argv) > 1 and sys.argv[1] == "upscale-bench":
        from emupipeline.upscale_bench import main as bench_main

        raise SystemExit(bench_main(sys.argv[2:]))

    # `emupipeline tools …`: check and install external tools.
    if len(sys.argv) > 1 and sys.argv[1] == "tools":
        from emupipeline.tools.cli import main as tools_main

        raise SystemExit(tools_main(sys.argv[2:]))

    args = parse_args()

    from emupipeline.core.config import NotConfigured

    # Select the execution mode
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

        setup_logger("CLI").warning(f"The mode is {label}.")

    # --threads is only for this run (it does not change the global config).
    threads: int | None = args.threads

    # --list-steps: print the register and exit
    if args.list_steps:
        print(f"\n{'Name (--step)':<20} {'Group':<20} {'Pipeline':<9} Function")
        print("─" * 88)
        for cls in _menu_steps():
            auto = "yes" if cls.meta.pipeline_order < 999 else "manual"
            print(f"{cls.meta.id:<20} {cls.meta.group:<20} {auto:<9} {cls.meta.label}")
        raise SystemExit(0)

    # Check the environment and exit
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
            print("\nTo install the missing tools: emupipeline tools install --missing")
        raise SystemExit(1 if checker.has_critical_failures() else 0)

    if args.tui:
        print("The terminal interface (--tui) was removed.")
        print("Use the web panel:  emupipeline --web")
        raise SystemExit(2)

    try:
        if args.web:
            _launch_web(args.host, args.port, open_browser=not args.no_browser)
        elif args.pipeline:
            skip = args.skip  # parse_args checked the names already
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
            from emupipeline.core.registry import find_step

            result = _run_step(find_step(args.step), mode, audit, threads, args.reverify)
            raise SystemExit(0 if result.status == "done" else 1)
        else:
            interactive_menu(mode, audit, threads)
    except KeyboardInterrupt:
        print("\nExit.")
        sys.exit(130)  # 128 + SIGINT: the caller (script, CI) sees that it was interrupted
    except SystemExit:
        raise
    except (NotConfigured, RunInProgress, FavoriteError) as exc:
        print(f"\n{exc}", file=sys.stderr)
        sys.exit(2)
    except Exception as exc:  # noqa: BLE001 — last barrier: show the error and exit with code 1
        from emupipeline.core.space import disk_full

        full = disk_full(exc)
        if full:
            print(f"\nStopped: {full}", file=sys.stderr)
            sys.exit(1)
        print(f"\nFatal error: {exc}", file=sys.stderr)
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
