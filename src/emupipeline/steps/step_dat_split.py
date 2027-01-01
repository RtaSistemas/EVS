"""
Step dat_split — divide the DAT by driver.

Divides the master DAT into one file for each driver (cps1, neogeo…) and applies the blacklist. The
BIOS always stays; the step rom_manager selects the clones (D30).

Differences from v4:
  - @register + StepMeta (automatic discovery)
  - StagingTransaction: clean and atomic output
  - The folder has only the DATs of this run. What is left from a previous one goes to the folder of
    kept files (driver without games, DATs for each driver after split_by_driver is off, BIOS off):
    the step rom_manager gives all the *.dat to igir. Only what the step made before goes out
    (manifest `.emupipeline-dat-split.json` in the folder). Without a manifest nothing goes out, and
    the master DAT (paths.dat_file) never does.
  - ExecutionMode: dry_run and audit
  - Inherits from BaseProcessor (consistent architecture)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from emupipeline.core.dat_manager import resolve_driver
from emupipeline.core.dat_parser import DatParseError
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.romset import DatStream, DatWriter, blacklisted
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import StagingTransaction, atomic_write

# Names that the step wrote in the last run: only these can go out of the folder later.
MANIFEST_NAME = ".emupipeline-dat-split.json"
# How many games that were left out the log shows (the report has all).
_SHOWN = 10


class _NothingLeft(Exception):
    """The list of words removed all the games."""


@register
class DatSplitter(WholeRunStep):
    meta = StepMeta(
        id="dat_split",
        label="Split DAT",
        group="ROMs & DATs",
        description="Splits the master DAT into one file for each driver, with a blacklist.",
        pipeline_order=10,
        destructive=True,
        needs=("paths.dat_file",),
    )
    default_stat_labels = {
        "stale_dats_removed": "DATs of other runs, kept",
    }

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("DatSplitter", mode=mode, audit=audit)

    def run(self, **kwargs: Any) -> None:
        self._start_step_metrics()
        dat_path = Path(self.config.get("paths", "dat_file"))
        out_dir = Path(self.config.get("paths", "output_dats"))
        if not dat_path.exists():
            self.logger.error(f"Cannot find the DAT: {dat_path}")
            return
        if dat_path.is_dir():
            self.logger.error(f"{dat_path} is a folder: select the DAT file (paths.dat_file)")
            return

        self.logger.info(f"Reading the DAT: {dat_path.name}")
        normal = self._mode == ExecutionMode.NORMAL
        try:
            counts = self._write(dat_path, out_dir) if normal else self._split(dat_path, None)
        except (DatParseError, _NothingLeft, OSError) as exc:
            # Nothing was replaced: the DATs of the last run are still there.
            self.logger.error(str(exc))
            return

        if self._mode == ExecutionMode.AUDIT:
            if self._require_audit():
                for fname, games in counts.items():
                    self.audit.record(
                        step=self.name,
                        action="create_dat",
                        source=str(dat_path),
                        dest=str(out_dir / fname),
                        reason=f"{games} games",
                    )
        elif self._mode == ExecutionMode.DRY_RUN:
            self.logger.info(f"[DRY] Would make {len(counts)} DAT(s) in {out_dir}")
        else:
            self.update_stat("dats_created", len(counts))
            self.logger.info(f"{len(counts)} DAT(s) in: {out_dir}")
            self._finish_step_metrics()

    def _split(self, dat_path: Path, writer: DatWriter | None) -> dict[str, int]:
        """
        Name of each DAT → how many games; with `writer`, write them. The same in all the modes.

        Raises:
            DatParseError: the master DAT is not good.
            _NothingLeft: the list of words removes all the games.
        """
        roms = self.config.get("roms")
        counts: dict[str, int] = {}
        barred: list[tuple[str, str]] = []
        total = clones = 0
        stream = DatStream(dat_path)
        for game in stream:
            total += 1
            # The BIOS always goes: without it the games of the system do not start (D30).
            if game.is_bios and roms.generate_bios_file:
                fname = roms.bios_filename
            elif blacklisted(game, roms.blacklist):
                barred.append((game.name, game.description))
                continue
            elif roms.split_by_driver:
                fname = f"{resolve_driver(game.element.get('sourcefile', ''))}.dat"
            else:
                fname = roms.combined_filename
            clones += bool(game.parent)
            counts[fname] = counts.get(fname, 0) + 1
            if writer is not None:
                writer.add(fname, game.element, stream.header)

        if not counts:
            raise _NothingLeft(
                f"The list roms.blacklist removes all the {total} games of {dat_path.name}. "
                "Nothing was written."
            )
        self.logger.info(f"Total: {total} | Kept: {total - len(barred)} | Removed: {len(barred)}")
        self._tell_barred(barred)
        if roms.exclude_clones and clones:
            self.logger.info(
                f"  → {clones} clones stay in the DAT: “Organize ROMs” does not copy the "
                "clones of games that you have (roms.exclude_clones)"
            )
        return counts

    def _tell_barred(self, barred: list[tuple[str, str]]) -> None:
        """Tell which games the list removed: some in the log, all in the report."""
        if not barred:
            return
        self.update_stat("blacklisted", len(barred))
        some = "; ".join(title for _, title in barred[:_SHOWN])
        more = f"; and {len(barred) - _SHOWN} more" if len(barred) > _SHOWN else ""
        self.logger.info(
            f"  → {len(barred)} with a word of roms.blacklist in the title: {some}{more}"
        )
        reports = self.config.get("paths", "output_reports")
        if reports and self._mode == ExecutionMode.NORMAL:
            report = Path(reports) / "blacklisted_games.txt"
            report.parent.mkdir(parents=True, exist_ok=True)
            lines = "".join(f"{name}\t{title}\n" for name, title in barred)
            report.write_text(lines, encoding="utf-8")
            self.logger.info(f"  → the full list: {report}")

    def _write(self, dat_path: Path, out_dir: Path) -> dict[str, int]:
        """Write the DATs at once (StagingTransaction) and remove the ones of previous runs."""
        previous = self._read_manifest(out_dir)

        # A different DAT with the same name (possibly of the user) goes to the kept files.
        def keep(old: Path) -> None:
            if old.name != MANIFEST_NAME:
                self.discard(old, reason="the DAT was made again")

        with StagingTransaction(out_dir, discard_existing=keep) as txn:
            writer = DatWriter(txn.stage_path)
            counts = self._split(dat_path, writer)
            writer.close()
            written = set(counts)
            # Until the old ones go out, they are still ours (power failure in the middle).
            txn.stage_path(MANIFEST_NAME).write_text(
                self._manifest_text(written | previous), encoding="utf-8"
            )
            txn.commit()

        # What this run did not make must not get to igir (step rom_manager). Only what the step
        # made before goes out: a DAT of the user in the folder, and the master DAT, stay.
        master = dat_path.resolve()
        for name in sorted(previous - written):
            stale = out_dir / name
            if stale.is_file() and stale.resolve() != master:
                self.discard(stale, reason="is not a part of the division of this run")
                self.update_stat("stale_dats_removed")
        self._write_manifest(out_dir, written)
        return counts

    @staticmethod
    def _manifest_text(names: set[str]) -> str:
        """Contents of the manifest: the names of the DATs that the step wrote."""
        return json.dumps({"written": sorted(names)}, ensure_ascii=True, indent=1) + "\n"

    @staticmethod
    def _read_manifest(out_dir: Path) -> set[str]:
        """Names of the previous manifest; without a manifest (or with an unreadable one), none."""
        try:
            data = json.loads((out_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return set()
        names = data.get("written") if isinstance(data, dict) else None
        if not isinstance(names, list):
            return set()
        return {
            n
            for n in names
            if isinstance(n, str)
            and n.endswith(".dat")
            and not n.startswith(".")
            and Path(n).name == n
        }

    def _write_manifest(self, out_dir: Path, names: set[str]) -> None:
        """Write the manifest again with the names of this run (a file of the step itself)."""
        with atomic_write(out_dir / MANIFEST_NAME) as tmp:
            tmp.write_text(self._manifest_text(names), encoding="utf-8")
