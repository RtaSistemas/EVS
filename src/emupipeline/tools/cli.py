"""
Command `emupipeline tools`.

    emupipeline tools check                      # what is installed, and where
    emupipeline tools install ffmpeg chdman      # installs these
    emupipeline tools install --missing          # installs all that is missing and has a download
    emupipeline tools update                     # updates the ones that EmuPipeline installed
    emupipeline tools remove ffmpeg
    emupipeline tools doctor                     # FUSE, Vulkan, PATH, permissions, space

Destination (--prefix):
    auto    /opt on Bazzite and other distributions; ~/.local on SteamOS (default)
    system  /opt/emupipeline/tools + links in /usr/local/bin (needs root)
    user    ~/.local/opt/emupipeline/tools + links in ~/.local/bin

--json writes one JSON event in each line (the web panel uses it).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from emupipeline.core.progress import human_size
from emupipeline.tools.installer import Installer, InstallError, Plan
from emupipeline.tools.locate import all_status, binary_path, tool_status
from emupipeline.tools.manifest import TOOLS, get_tool
from emupipeline.tools.prefix import (
    bin_dir_in_path,
    default_kind,
    os_info,
    privilege_helper,
    resolve_prefix,
)
from emupipeline.tools.sources import SourceError

ORIGIN_LABEL = {
    "config": "configuration",
    "managed": "EmuPipeline",
    "legacy": "/opt (manual)",
    "path": "system (PATH)",
}


def short_path(path: Path | str | None, width: int = 56) -> str:
    """Path with ~ in the place of the home, and cut in the middle if it is long."""
    if not path:
        return "—"
    text = str(path)
    home = str(Path.home())
    if text.startswith(home + "/"):
        text = "~" + text[len(home) :]
    if len(text) > width:
        keep = width - 1
        text = text[: keep // 3] + "…" + text[-(keep - keep // 3) :]
    return text


def _size(n: float | None) -> str:
    """Readable size; '?' when the source did not tell it."""
    return human_size(n) if n else "?"


class _Out:
    """Output for a person, or JSON in each line."""

    def __init__(self, as_json: bool) -> None:
        self.as_json = as_json
        self._progress_shown = False

    def event(self, event: dict[str, Any]) -> None:
        if self.as_json:
            print(json.dumps(event, ensure_ascii=False), flush=True)
            return
        kind = event.get("type")
        if kind == "progress":
            done, total = event.get("done", 0), event.get("total") or 0
            pct = f"{100 * done / total:5.1f}%" if total else "     "
            if sys.stdout.isatty():
                print(f"\r  ↓ {event['tool']}: {pct} {_size(done)}", end="", flush=True)
                self._progress_shown = True
            return
        if self._progress_shown:
            print()
            self._progress_shown = False
        if kind == "log":
            mark = "⚠ " if event.get("level") == "WARNING" else "  "
            print(f"  {mark}{event['tool']}: {event['msg']}")
        elif kind == "done":
            print(f"  ✓ {event['tool']} {event['version']} installed.")
        elif kind == "removed":
            print(f"  ✓ {event['tool']} removed.")
        elif kind == "error":
            print(f"  ✗ {event.get('tool', '')}: {event['msg']}", file=sys.stderr)

    def text(self, line: str = "") -> None:
        if not self.as_json:
            print(line)


def _table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [
        max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)
    ]

    def fmt(row: list[str]) -> str:
        return "  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip()

    return "\n".join([fmt(headers), "  ".join("─" * w for w in widths), *map(fmt, rows)])


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------


def cmd_check(args: argparse.Namespace) -> int:
    statuses = all_status()
    if args.json:
        for st in statuses:
            print(json.dumps(status_dict(st), ensure_ascii=False))
        return 0
    rows = []
    for st in statuses:
        state = "ok" if st.found and st.version_ok else ("old" if st.found else "missing")
        where = (
            f"{ORIGIN_LABEL.get(st.origin or '', '—')}: {short_path(st.path, 48)}"
            if st.path
            else "—"
        )
        rows.append(
            [st.tool.id, state, st.version or "—", _tested(st), where, ", ".join(st.tool.used_by)]
        )
    print(_table(["Tool", "Status", "Version", "Tested", "Location", "Used by"], rows))
    missing = [st.tool.id for st in statuses if not st.found and st.tool.installable]
    if missing:
        print("\nTo install the missing tools: emupipeline tools install --missing")
    return 0


def _tested(st: Any) -> str:
    """Tested version (pin), and if the installed one is different."""
    pin = st.tool.pinned
    if pin is None:
        return "—"
    if st.managed_version and st.managed_version != pin.version:
        return f"{pin.version} (the installed one is not tested)"
    return str(pin.version)


def status_dict(st: Any) -> dict[str, Any]:
    """Status of a tool as JSON (check --json and the panel use it)."""
    tool = st.tool
    family = os_info().family
    return {
        "id": tool.id,
        "label": tool.label,
        "description": tool.description,
        "found": st.found,
        "version": st.version,
        "version_ok": st.version_ok,
        "min_version": tool.min_version,
        "origin": st.origin,
        "path": str(st.path) if st.path else None,
        "managed_version": st.managed_version,
        "used_by": list(tool.used_by),
        "needed_by": list(tool.needed_by),
        "installable": tool.installable,
        "pinned_version": tool.pinned.version if tool.pinned else None,
        "untested": bool(
            tool.pinned and st.managed_version and st.managed_version != tool.pinned.version
        ),
        "notes": tool.notes,
        "package_hint": tool.packages.get(family) or tool.packages.get("any"),
        "binaries": {
            name: (str(loc.path) if loc.path else None) for name, loc in st.binaries.items()
        },
    }


# ---------------------------------------------------------------------------
# install / update / remove
# ---------------------------------------------------------------------------


def _refused(question: str, out: _Out) -> int:
    """Question in the terminal: 0 if the person accepted; if not, the exit code."""
    try:
        answer = input(question).strip().lower()
    except EOFError:
        print("\nThere is no terminal to ask you. To install in this case: --yes", file=sys.stderr)
        return 2
    if answer not in ("y", "yes"):
        out.text("Cancelled.")
        return 1
    return 0


def _root_hint(args: argparse.Namespace, prefix_root: Path) -> str:
    exe = binary_path("emupipeline") or f"{sys.executable} -m emupipeline"
    tools = " ".join(args.tools) if getattr(args, "tools", None) else "--missing"
    return (
        f"The destination {prefix_root} needs root. Run:\n    sudo {exe} tools {args.command} "
        f"{tools} --prefix system\nor install only for you: emupipeline tools {args.command} "
        f"{tools} --prefix user"
    )


def _targets(args: argparse.Namespace) -> list[str]:
    if getattr(args, "missing", False):
        return [
            st.tool.id
            for st in all_status(with_version=False)
            if not st.found and st.tool.installable
        ]
    ids = list(dict.fromkeys(args.tools or []))
    for tool_id in ids:
        get_tool(tool_id)  # KeyError with the valid list
    return ids


def _print_plans(out: _Out, plans: list[Plan]) -> None:
    for plan in plans:
        if out.as_json:
            out.event({"type": "plan", **plan.to_dict()})
            continue
        r = plan.release
        if plan.newer_than_pin:
            out.text(
                f"\n  {plan.tool.label} {plan.installed_version}  (newer than the tested "
                f"version ({r.version}); kept. Use --force to go back to the tested version)"
            )
            continue
        state = (
            "up to date"
            if plan.up_to_date
            else (f"updates from {plan.installed_version}" if plan.installed_version else "new")
        )
        out.text(f"\n  {plan.tool.label} {r.version}  ({state})")
        out.text(f"    source : {r.url}")
        out.text(
            f"    size   : {_size(r.size)}   checksum: "
            f"{'yes' if (r.checksum or r.checksum_url) else 'not published'}"
        )
        out.text(f"    destination: {plan.dest}")
        out.text(f"    links  : {', '.join(str(link) for link, _ in plan.links)}")
        for c in plan.conflicts:
            out.text(f"    ⚠ {c}")
        if r.note:
            out.text(f"    note   : {r.note}")


def cmd_install(args: argparse.Namespace, *, update_only: bool = False) -> int:  # noqa: C901, PLR0912 — long function that existed; a split needs tests for each branch (pending)
    out = _Out(args.json)
    prefix = resolve_prefix(args.prefix)
    installer = Installer(
        prefix,
        on_event=out.event,
        latest=bool(getattr(args, "latest", False)),
        allow_unverified=bool(getattr(args, "allow_unverified", False)),
    )

    if update_only and not args.tools:
        ids = list(installer.installed()["tools"])
        if not ids:
            out.text(f"EmuPipeline installed nothing in {prefix.root}.")
            return 0
    else:
        ids = _targets(args)
    if not ids:
        out.text("Nothing to install: all the tools with a download were found.")
        return 0

    out.text(f"Destination: {prefix.root}  (links in {prefix.bin_dir})")
    plans: list[Plan] = []
    failed = 0
    for tool_id in ids:
        if not get_tool(tool_id).installable:
            out.event(
                {
                    "type": "error",
                    "tool": tool_id,
                    "msg": "no automatic download; install it with the system.",
                }
            )
            failed += 1
            continue
        try:
            plans.append(installer.plan(tool_id))
        except SourceError as exc:
            out.event({"type": "error", "tool": tool_id, "msg": str(exc)})
            failed += 1
    _print_plans(out, plans)
    pending = [p for p in plans if not p.up_to_date or args.force]
    if args.dry_run or not pending:
        if not pending and plans:
            out.text("\nAll the tools have the newest version.")
        return 1 if failed else 0

    if prefix.needs_root:
        msg = _root_hint(args, prefix.root)
        out.event({"type": "error", "tool": "", "msg": msg})
        if not args.json:
            print(f"\n{msg}", file=sys.stderr)
        return 2
    if not (args.yes or args.json):
        refused = _refused(f"\nInstall {len(pending)} tool(s)? (y/N): ", out)
        if refused:
            return refused

    for plan in pending:
        try:
            installer.install(plan.tool.id, force=args.force, release=plan.release)
        except InstallError as exc:
            out.event({"type": "error", "tool": plan.tool.id, "msg": str(exc)})
            failed += 1
    if not bin_dir_in_path(prefix.bin_dir):
        out.text(
            f"\n⚠ {prefix.bin_dir} is not in the PATH. The steps find the tools without it. "
            "To use them in the terminal, add it to the PATH."
        )
    out.event({"type": "summary", "installed": len(pending) - failed, "failed": failed})
    return 1 if failed else 0


def cmd_remove(args: argparse.Namespace) -> int:
    out = _Out(args.json)
    prefix = resolve_prefix(args.prefix)
    installer = Installer(prefix, on_event=out.event)
    failed = 0
    for tool_id in args.tools:
        get_tool(tool_id)
        try:
            if not installer.remove(tool_id):
                out.text(f"  EmuPipeline did not install {tool_id} in {prefix.root}.")
        except InstallError as exc:
            out.event({"type": "error", "tool": tool_id, "msg": str(exc)})
            failed += 1
    return 1 if failed else 0


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


def _fuse_ok() -> bool:
    candidates = [
        "/usr/lib/libfuse.so.2",
        "/usr/lib64/libfuse.so.2",
        "/usr/lib/x86_64-linux-gnu/libfuse.so.2",
        "/lib/x86_64-linux-gnu/libfuse.so.2",
        "/usr/lib/aarch64-linux-gnu/libfuse.so.2",
    ]
    return any(Path(p).exists() for p in candidates)


def doctor_report() -> list[tuple[str, str, str]]:
    """(item, status, detail) — the command and the panel use it."""
    info = os_info()
    rows: list[tuple[str, str, str]] = [
        ("System", "info", f"{info.name} ({info.family}{', immutable' if info.atomic else ''})"),
        (
            "Default destination",
            "info",
            f"{default_kind(info)}"
            + (" — on SteamOS, an update deletes /opt" if info.id == "steamos" else ""),
        ),
    ]
    for kind in ("system", "user"):
        p = resolve_prefix(kind)
        rows.append(
            (
                f"Destination {kind}",
                "ok" if not p.needs_root else "root",
                f"{p.root} → {p.bin_dir}"
                + ("" if bin_dir_in_path(p.bin_dir) else "  (links not in the PATH)"),
            )
        )
    helper = privilege_helper()
    rows.append(
        (
            "Password in the panel (pkexec)",
            "ok" if helper else "missing",
            helper or "no pkexec: in the panel, use the destination of the user",
        )
    )
    rows.append(
        (
            "FUSE 2 (AppImage)",
            "ok" if _fuse_ok() else "warning",
            "found"
            if _fuse_ok()
            else "not found — the installer extracts the AppImage, thus it is not necessary",
        )
    )
    vk = binary_path("vulkaninfo")
    rows.append(
        (
            "Vulkan (upscale)",
            "ok" if vk else "warning",
            vk or "cannot find vulkaninfo; upscayl needs Vulkan (GPU, or Mesa lavapipe on the CPU)",
        )
    )
    root = resolve_prefix("auto").root
    probe = root
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    free = shutil.disk_usage(probe).free
    rows.append(
        ("Free disk space", "ok" if free > 1024**3 else "warning", (f"{_size(free)} in {probe}"))
    )
    rows.append(
        (
            "GITHUB_TOKEN",
            "ok" if os.environ.get("GITHUB_TOKEN") else "info",
            "set"
            if os.environ.get("GITHUB_TOKEN")
            else "not set (limit of 60 requests each hour to the GitHub API)",
        )
    )
    return rows


def cmd_doctor(args: argparse.Namespace) -> int:
    rows = doctor_report()
    if args.json:
        for item, state, detail in rows:
            print(json.dumps({"item": item, "state": state, "detail": detail}, ensure_ascii=False))
        return 0
    icon = {"ok": "✓", "info": "·", "warning": "⚠", "missing": "✗", "root": "🔒"}
    for item, state, detail in rows:
        print(f"  {icon.get(state, '?')} {item:<28} {detail}")
    print("\n  Versions (tested = set in the manifest, with SHA-256):")
    for st in all_status():
        pinned = st.tool.pinned
        installed = st.managed_version or "—"
        untested = bool(pinned and st.managed_version and st.managed_version != pinned.version)
        flag = "  ⚠ not tested" if untested else ""
        pin = pinned.version if pinned else "no fixed version"
        print(f"    {st.tool.id:<14} tested: {pin:<16} installed: {installed}{flag}")
    return 0


# ---------------------------------------------------------------------------
# input
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Parser of the command `emupipeline tools`."""
    parser = argparse.ArgumentParser(
        prog="emupipeline tools", description="Checks and installs the external tools."
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    ids = ", ".join(t.id for t in TOOLS if t.installable)

    p = sub.add_parser("check", help="Show what is installed and where")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_check)

    for name, help_text in (
        ("install", "Install tools"),
        ("update", "Update the tools that EmuPipeline installed"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("tools", nargs="*", metavar="TOOL", help=f"One or more of: {ids}")
        if name == "install":
            p.add_argument("--missing", action="store_true", help="All the missing tools")
        p.add_argument("--prefix", default="auto", choices=["auto", "user", "system"])
        p.add_argument("--dry-run", action="store_true", help="Only show the plan")
        p.add_argument("--yes", "-y", action="store_true", help="Do not ask")
        p.add_argument(
            "--force", action="store_true", help=("Install again, also if the version is the same")
        )
        p.add_argument(
            "--latest",
            action="store_true",
            help="Newest version of the source, not tested (default: the tested version)",
        )
        p.add_argument(
            "--allow-unverified",
            action="store_true",
            help="Accept a file without a published checksum (only if you trust the source)",
        )
        p.add_argument("--json", action="store_true")
        p.set_defaults(
            func=cmd_install if name == "install" else (lambda a: cmd_install(a, update_only=True))
        )

    p = sub.add_parser("remove", help="Remove the tools that EmuPipeline installed")
    p.add_argument("tools", nargs="+", metavar="TOOL")
    p.add_argument("--prefix", default="auto", choices=["auto", "user", "system"])
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("doctor", help="Check FUSE, Vulkan, PATH, permissions, and disk space")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run `emupipeline tools …`. Return the exit code."""
    args = build_parser().parse_args(argv)
    if args.command == "install" and not args.tools and not args.missing:
        print("Give the tools to install, or use --missing.", file=sys.stderr)
        return 2
    try:
        return int(args.func(args))
    except KeyError as exc:
        print(f"✗ {exc.args[0]}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrompido.", file=sys.stderr)
        return 130


def tool_ids() -> list[str]:
    """IDs of the tools with a download (for the panel)."""
    return [t.id for t in TOOLS if t.installable]


def single_status(tool_id: str) -> dict[str, Any]:
    """Status of a tool as JSON."""
    return status_dict(tool_status(tool_id))
