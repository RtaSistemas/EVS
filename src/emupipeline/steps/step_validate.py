"""
Step validate_roms — compare the ROMs with the DAT, by the contents (core/romcheck.py).

It only reads the ROMs. It writes two reports: a CSV with each file of the folder, and the
`validation_report.txt`, with the missing games.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core import archives, romcheck, romset
from emupipeline.core.dat_parser import DatParseError
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta

if TYPE_CHECKING:
    from emupipeline.core.romcheck import Check
    from emupipeline.core.romset import Game

REPORT = "validation_report.txt"
_NAMES = 15  # names in the log for each reason (the reports have all)
_MANY = (
    100  # with fewer zips than this, the check is quick and the progress is only noise in the log
)


@register
class RomValidator(WholeRunStep):
    meta = StepMeta(
        id="validate_roms",
        label="Validate ROMs",
        group="ROMs & DATs",
        description="Reads each zip and shows what is good, damaged, incomplete, or missing.",
        pipeline_order=999,
        needs=("paths.input_roms", "paths.dat_file"),
        position=15,
    )
    default_stat_labels = {
        "rom_ok": "complete",
        "rom_renamed": "complete, with a different name",
        "rom_split": "complete with the zip of the parent",
        "rom_inner_names": "complete, with different names in the zip",
        "rom_unchecked": "in .7z (only the name was checked)",
        "rom_incomplete": "incomplete or of a different version",
        "rom_no_disk": "without the disc (CHD)",
        "rom_corrupt": "damaged",
        "rom_duplicate": "duplicates",
        "rom_piece": "parts of a game",
        "rom_not_in_dat": "not in the DAT",
        "missing": "games of the DAT that are missing",
    }

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("RomValidator", mode=mode, audit=audit)

    def run(self, **kwargs: Any) -> None:
        began = time.monotonic()
        folder = self._resolve_dir(self.config.get("paths", "input_roms"), "Folder of ROMs")
        if folder is None or (self._mode == ExecutionMode.AUDIT and not self._require_audit()):
            return
        dat = Path(self.config.get("paths", "dat_file"))
        if not dat.is_file():
            self.logger.error(f"Cannot find the master DAT (paths.dat_file): {dat}")
            return
        try:
            games = romset.read_games(dat)[0]
        except (OSError, DatParseError) as exc:
            self.logger.error(f"Cannot read the DAT: {exc}")
            return
        files = self.scan(folder, extensions={*archives.EXTENSIONS, ".chd"})
        zips = [f for f in files if f.suffix.lower() != ".chd"]
        bad = self._problems([f for f in zips if archives.can_check(f)])
        if self.cancelled:
            return
        disks = {f.stem.lower() for f in files if f.suffix.lower() == ".chd"}
        check = romcheck.compare(zips, games, bad=bad, disks=disks)

        self.begin_files(len(check.files))
        self._files_started = began
        self._tell_files(check)
        self._tell_missing(check, games)
        self.end_files()
        for bios, count in sorted(check.bios_missing.items()):
            self.logger.warning(
                f"The BIOS {bios}.zip is missing: {count} game(s) do not open without it."
            )
        self._write(check, folder)

    def _tell_files(self, check: Check) -> None:
        """One record for each file; in the log, the names of all that is not perfect."""
        names: dict[str, list[str]] = {}
        for found in check.files:
            name = found.game.name if found.game else ""
            self.record_file(
                found.path, found.status, detail=" — ".join(t for t in (name, found.detail) if t)
            )
            why = f"is {name}" if found.status == "rom_renamed" else found.detail
            names.setdefault(found.status, []).append(
                found.path.name + (f" ({why})" if why else "")
            )
        for status in self.default_stat_labels:  # from the best to the worst
            told = names.get(status)
            if told and status != "rom_ok":
                more = f" and {len(told) - _NAMES} more" if len(told) > _NAMES else ""
                label = self.stat_label(status)
                self.notes.append(
                    f"{label[0].upper()}{label[1:]}: {'; '.join(told[:_NAMES])}{more}"
                )

    def _problems(self, zips: list[Path]) -> dict[Path, str]:
        """The ones that are not fully readable, with the progress at each 10%."""
        shown = 0

        def tell(done: int, total: int) -> None:
            nonlocal shown
            if total >= _MANY and done * 10 // total > shown:
                shown = done * 10 // total
                self.logger.info(f"Reading the zips: {done} of {total}")

        return archives.problems(
            zips,
            Path(self.config.base_dir),
            threads=self.threads,
            remember=self._mode == ExecutionMode.NORMAL,
            cancelled=lambda: self.cancelled,
            on_file=tell,
        )

    def _wanted(self, missing: list[Game]) -> list[Game]:
        """Without the ones that the exclusion list removes: the user told that they are not
        necessary."""
        words = self.config.get("roms").blacklist
        return [g for g in missing if not romset.blacklisted(g, words)]

    def _tell_missing(self, check: Check, games: list[Game]) -> None:
        missing = self._wanted(check.missing)
        clones = sum(bool(g.parent) for g in missing)
        total = len({g.name for g in games})
        have = len(check.have)
        self.logger.info(f"Games of the DAT: {total}. You have {have} ({have * 100 // total}%).")
        if missing:
            self.update_stat("missing", len(missing))
            families = {g.parent or g.name for g in check.have}
            none = {g.parent or g.name for g in missing if not g.is_bios} - families
            self.notes.append(
                f"{len(missing)} are missing ({clones} are clones). Games with no version in "
                f"the folder: {len(none)}"
            )
        barred = len(check.missing) - len(missing)
        if barred:
            self.notes.append(
                f"{barred} that the list roms.blacklist removes are not in this count."
            )

    def _write(self, check: Check, folder: Path) -> None:
        report = Path(self.config.get("paths", "output_reports")) / REPORT
        if self._mode == ExecutionMode.AUDIT:
            self.audit.record(
                step=self.name,
                action="write_validation_report",
                source=str(folder),
                dest=str(report),
                reason=f"{len(check.missing)} games are missing",
            )
        elif self._mode == ExecutionMode.DRY_RUN:
            self.logger.info(f"[DRY] Would write {report}")
        else:
            report.parent.mkdir(parents=True, exist_ok=True)
            here = {f.game: self.stat_label(f.status) for f in check.files if f.game}
            lines = [
                ("Games of the DAT that are missing (name, title, parent, what is in the folder):"),
                "",
            ]
            lines += [
                "\t".join((g.name, g.description, g.parent, here.get(g, "")))
                for g in sorted(self._wanted(check.missing), key=lambda g: g.name)
            ]
            # A latin-1 name goes with the bytes of the disk (as the unmatched_images.txt of
            # organize).
            report.write_text("\n".join(lines) + "\n", "utf-8", errors="surrogateescape")
            self.logger.info(f"Missing games: {report}")
