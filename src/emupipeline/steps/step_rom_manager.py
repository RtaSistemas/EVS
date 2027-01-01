"""
Step rom_manager — organize ROMs with IGIR.

igir recognizes the ROMs by their contents and copies them. What goes or not is decided here
(core.romset, D30), and all that is left out goes to the log and to the report, with the reason.
Simulate and audit run `igir report`, which only reads.
"""

from __future__ import annotations

import re
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core import archives, limits, romset
from emupipeline.core.dat_parser import DatParseError
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.tools.locate import binary_path

if TYPE_CHECKING:
    from emupipeline.core.romset import Game, ReportRow

_NAMES = 15  # names in the log for each reason (the report has all)
_MANY = (
    100  # with fewer zips than this, the check is quick and the progress is only noise in the log
)
_PIECE = re.compile(r"(.+)\.zip\.([a-z0-9]{5,8})")
_SLOW = 3000  # from here igir needs minutes, without output: the log tells this


def _not_utf8(path: Path) -> bool:
    """Python keeps the bytes that are not UTF-8 as surrogates."""
    return any("\udc80" <= c <= "\udcff" for c in str(path))


def _names(paths: list[Path]) -> str:
    more = f" and {len(paths) - _NAMES} more" if len(paths) > _NAMES else ""
    return ", ".join(p.name for p in paths[:_NAMES]) + more


@register
class RomManager(WholeRunStep):
    meta = StepMeta(
        id="rom_manager",
        label="Organize ROMs (IGIR)",
        group="ROMs & DATs",
        description="Uses IGIR to organize, check, and rename ROMs.",
        pipeline_order=20,
        destructive=True,
        needs=("paths.input_roms", "paths.dat_file"),
    )
    default_stat_labels = {
        "in_library": "in the output folder",
        "skipped_clone": "clones of games that are copied",
        "skipped_blacklist": "with a forbidden word",
        "skipped_mismatch": "with contents different from the DAT",
        "skipped_no_disk": "without the disc (CHD)",
        "skipped_corrupt": "damaged",
        "skipped_name": "with a name that igir cannot open",
        "replaced": "replaced in the output",
        "skipped_not_in_dat": "not in the DAT",
        "skipped_duplicate": "duplicates",
    }
    default_skip_hints = {
        "skipped_clone": "to copy all of them: roms.exclude_clones=false",
        "skipped_blacklist": "the list is in roms.blacklist",
        "skipped_mismatch": (
            "it is a different version, a file is missing in the zip, or the names in it changed"
        ),
        "skipped_no_disk": (
            "the zip is correct, but the game needs the CHD: put it in <game>/<disc>.chd"
        ),
        "skipped_name": "the accent is in an old format (latin-1): change the name of the file",
        "skipped_corrupt": "the zip does not open fully: download it again",
        "skipped_not_in_dat": (
            "igir copies only the games of the DAT (homebrew and hacks: copy them yourself)"
        ),
        "skipped_duplicate": "the same game was found in a different file already",
    }

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("RomManager", mode=mode, audit=audit)
        self._roms = self.config.get("roms")
        self._timeout = limits.seconds(self._roms.igir_timeout_min)
        self._igir = ""
        self._began = 0.0
        self._found = 0  # zips in the input
        self._odd_names: list[Path] = []  # name in latin-1: igir cannot open it
        self._bad: dict[Path, str] = {}  # input files that are not fully readable

    def run(self, **kwargs: Any) -> None:
        self._start_step_metrics()
        self._began = time.monotonic()
        if not self._roms.enable_igir:
            self.logger.info("IGIR is off in the configuration (roms.enable_igir=false). Skipped.")
            return
        igir = binary_path("igir")
        if igir is None:
            self.logger.error("Cannot find igir. Install it with: emupipeline tools install igir")
            return
        self._igir = str(igir)
        if self._mode == ExecutionMode.AUDIT and not self._require_audit():
            return
        games = self._games()
        if games:
            self._check_input()
            if self.cancelled:
                return
            with tempfile.TemporaryDirectory(prefix="emupipeline-igir-") as tmp:
                self._organize(games, Path(tmp))
        else:
            self.logger.error(
                "There are no games in the DATs (paths.output_dats or paths.dat_file)."
            )
            self.update_stat("error")
        self._finish_step_metrics()

    # ── what goes ──────────────────────────────────────────────────────────

    def _games(self) -> list[Game]:
        """Games of the DATs of the step dat_split; without them, of the master DAT."""
        folder = Path(self.config.get("paths", "output_dats"))
        paths = sorted(folder.glob("*.dat")) or [Path(self.config.get("paths", "dat_file"))]
        games: list[Game] = []
        for path in paths:
            try:
                games += romset.read_games(path)[0]
            except (OSError, DatParseError) as exc:
                self.logger.error(f"Cannot read the DAT: {path}: {exc}")
        return games

    def _organize(self, games: list[Game], tmp: Path) -> None:
        by_name = {g.name: g for g in reversed(games)}
        wanted = [g for g in games if not romset.blacklisted(g, self._roms.blacklist)]
        one_per_family = self._roms.exclude_clones and any(g.parent for g in wanted)
        replaced: dict[Path, str] = {}
        if one_per_family:
            # First it only reads: which ones the user has, to never replace a clone with nothing.
            plan = self._run_igir(wanted, by_name, tmp / "plan", alone=True, copy=False)
            if plan is None:
                return
            owned = {g: row for row, g in plan if g is not None and row.complete}
            regions = self._roms.filter_regions.split(",")
            wanted, instead = romset.choose_one_per_family(wanted, owned.keys(), regions)
            replaced = {
                f: f"{g.name}: {instead[g].name} goes"
                for g, row in owned.items()
                if g in instead
                for f in row.files
            }
        copy = self._mode == ExecutionMode.NORMAL
        result = self._run_igir(wanted, by_name, tmp / "copia", alone=one_per_family, copy=copy)
        if result is None:
            return
        if copy:
            self._clean_pieces(by_name)
        wrong = self._wrong_outputs(result, by_name)
        if wrong and copy:
            result = self._replace(
                wrong, wanted, by_name, tmp / "replacement", alone=one_per_family
            )
            if result is None:
                return
        elif wrong:
            self.logger.info(
                f"Would be replaced in the output (incorrect contents): {_names(wrong)}"
            )
        self._tell(result, games, by_name, replaced)

    # ── are the contents correct? ─────────────────────────────────────────

    def _check_input(self) -> None:
        """Read the zips of the input: the damaged ones do not go in (igir would copy them as good
        ones)."""
        found = [
            p
            for p in self.walk(Path(self.config.get("paths", "input_roms")))
            if p.suffix.lower() in archives.EXTENSIONS
        ]
        self._found = len(found)
        self._odd_names = [p for p in found if _not_utf8(p)]
        files = [p for p in found if archives.can_check(p)]
        if len(files) < len(found):
            self.logger.warning(
                f"{len(found) - len(files)} .7z file(s), contents not checked. To check them: "
                "emupipeline tools install 7zip"
            )
        self._bad = self._problems(files)

    def _problems(self, files: list[Path]) -> dict[Path, str]:
        """The ones that are not fully readable, with the progress at each 10%."""
        shown = 0

        def tell(done: int, total: int) -> None:
            nonlocal shown
            if total >= _MANY and done * 10 // total > shown:
                shown = done * 10 // total
                self.logger.info(f"Checking the contents of the zips: {done} of {total}")

        return archives.problems(
            files,
            Path(self.config.base_dir),
            threads=self._roms.threads_io,
            remember=self._mode == ExecutionMode.NORMAL,
            cancelled=lambda: self.cancelled,
            on_file=tell,
        )

    def _wrong_outputs(
        self, result: list[tuple[ReportRow, Game | None]], by_name: dict[str, Game]
    ) -> list[Path]:
        """Zips of the output without what the game needs, or damaged: igir does not replace them."""
        out = Path(self.config.get("paths", "output_roms"))
        needs: dict[Path, set[str]] = {}
        for row, game in result:
            path = next((f for f in row.files if f.suffix.lower() == ".zip"), None)
            if game is None or not row.complete or path is None:
                continue
            if self._mode != ExecutionMode.NORMAL:  # the report still points to the input
                folder = out / row.dat if self._roms.organize_subfolders else out
                path = folder / f"{game.name}.zip"
            if path.is_file():
                split = self._roms.merge_mode == "split" and not self._roms.exclude_clones
                needs.setdefault(path, set()).update(romset.needed_crcs(game, by_name, split=split))
        wrong = {p for p, need in needs.items() if not need <= (archives.crcs(p) or frozenset())}
        return sorted(wrong | self._problems([p for p in needs if p not in wrong]).keys())

    def _clean_pieces(self, by_name: dict[str, Game]) -> None:
        """Remove the partial files that igir leaves when it is killed (sf2.zip.1eu7o97)."""
        for path in list(self.walk(Path(self.config.get("paths", "output_roms")))):
            found = _PIECE.fullmatch(path.name)
            if not found or found[1] not in by_name:
                continue
            # Killed between the copy and the rename: complete, equal to the final zip, with the
            # random suffix.
            done = archives.crcs(path.with_name(f"{found[1]}.zip"))
            copied = any(c.isdigit() for c in found[2]) and archives.crcs(path) == done
            if copied or archives.problem(path):
                self.discard(path, reason="part of an interrupted copy")
                self.logger.info(
                    f"Part of an interrupted copy, removed from the output: {path.name}"
                )

    def _tell_damaged(self, going: set[Path]) -> None:
        """Damaged zips in the output that this run could not replace."""
        out = Path(self.config.get("paths", "output_roms"))
        if not out.is_dir():
            return
        others = [p for p in self.walk(out) if p.suffix.lower() == ".zip" and p not in going]
        damaged = sorted(self._problems(others))
        if damaged:
            self.logger.warning(f"Damaged in the output, with no replacement: {_names(damaged)}")

    def _replace(
        self,
        wrong: list[Path],
        wanted: list[Game],
        by_name: dict[str, Game],
        work: Path,
        *,
        alone: bool,
    ) -> list[tuple[ReportRow, Game | None]] | None:
        """Keep the incorrect ones and copy the correct ones in their place."""
        for path in wrong:
            self.discard(path, reason="contents different from the DAT, or damaged")
        result = self._run_igir(wanted, by_name, work, alone=alone, copy=True)
        if result is None:
            return None
        still = self._wrong_outputs(result, by_name)
        if still:
            self.logger.error(f"The copy does not agree with the DAT: {_names(still)}")
            self.update_stat("error", len(still))
        self.update_stat("replaced", len(wrong) - len(still))
        self.logger.info(
            f"Replaced in the output (the contents were not those of the DAT): {_names(wrong)}"
        )
        return result

    def _run_igir(
        self,
        games: list[Game],
        by_name: dict[str, Game],
        work: Path,
        *,
        alone: bool,
        copy: bool,
    ) -> list[tuple[ReportRow, Game | None]] | None:
        """Run igir with these games; return the lines of its report (None: it failed)."""
        subfolders = self._roms.organize_subfolders
        groups: dict[str, dict[str, Game]] = {}
        for g in games:
            groups.setdefault(g.driver() if subfolders else g.dat, {}).setdefault(g.name, g)
        work.mkdir()
        for i, (group, members) in enumerate(groups.items()):
            header = ET.Element("header")
            ET.SubElement(header, "name").text = group
            machines = (
                romset.for_igir(g, romset.bios_of(g, by_name), alone=alone)
                for g in members.values()
            )
            romset.write_dat(work / f"{i:04}.dat", machines, header)

        source = str(self.config.get("paths", "input_roms"))
        report = work / "igir.csv"
        threads = str(self._roms.threads_io)
        cmd = [self._igir, *(["copy"] if copy else []), "report", "--dat", str(work / "*.dat")]
        cmd += [part for path in self._bad for part in ("--input-exclude", str(path))]
        # Hidden folders: the files that other steps kept are not a part of the library.
        cmd += ["--input", source, "--input-exclude", f"{source}/**/.*/**"]
        cmd += ["--merge-roms", "nonmerged" if alone else self._roms.merge_mode]
        # One more file in the zip (the BIOS, a readme) is not a reason to refuse the game.
        cmd += ["--allow-excess-sets", "--reader-threads", threads, "--writer-threads", threads]
        cmd += ["--report-output", str(report), *self._cache_options()]
        if copy:
            cmd += ["--output", str(self.config.get("paths", "output_roms"))]
            if subfolders:
                cmd.append("--dir-dat-name")
        slow = f" {self._found} zips: this takes some minutes." if self._found >= _SLOW else ""
        self.logger.info(("IGIR: copying…" if copy else "IGIR: reading the folder of ROMs…") + slow)
        if not self.run_subprocess(
            cmd,
            timeout=self._timeout,
            limit_key="roms.igir_timeout_min",
            src_name="igir",
            stderr_tail=500,
        ):
            self.update_stat("error")
            return None
        try:
            rows = romset.read_report(report)
        except (OSError, KeyError) as exc:
            self.logger.error(f"igir did not write the report that shows what it did: {exc!r}")
            self.update_stat("error")
            return None
        return [(row, groups.get(row.dat, {}).get(row.game)) for row in rows]

    def _cache_options(self) -> list[str]:
        """The cache of igir is with the ones of the program (it wrote it to the current folder)."""
        if self._mode != ExecutionMode.NORMAL:
            return ["--disable-cache"]
        folder = Path(self.config.base_dir) / ".cache"
        folder.mkdir(parents=True, exist_ok=True)
        return ["--cache-path", str(folder / "igir.cache")]

    # ── what was left out ─────────────────────────────────────────────────

    def _tell(
        self,
        result: list[tuple[ReportRow, Game | None]],
        games: list[Game],
        by_name: dict[str, Game],
        replaced: dict[Path, str],
    ) -> None:
        """Record each game that goes and each file that was left out, with the reason."""
        going = [(row, g) for row, g in result if g is not None and row.complete]
        used = {f for row, _ in going for f in row.files}
        left = {f: row.status for row, _ in result if not row.complete for f in row.files}
        # igir also reads the output, and the kept files in it: only the input is "left out".
        source = Path(self.config.get("paths", "input_roms"))
        left = {
            f: status
            for f, status in left.items()
            if f not in used and f not in self._bad and f.is_relative_to(source)
        }
        left.update(dict.fromkeys(self._odd_names, "ODD_NAME"))
        left.update(dict.fromkeys(self._bad, "CORRUPT"))
        barred = self._blacklisted_names(games) if left else set()

        self.begin_files(len(going) + len(left))
        self._files_started = self._began  # the time is the one of igir, not the one of the count
        for row, game in going:
            self.record_file(row.files[0], self._going_status(row, game), detail=game.name)
        names: dict[str, list[str]] = {}
        going_crcs = {c for _, g in going for c in romset.needed_crcs(g, by_name)}
        dat_crcs = {c for g in by_name.values() for c in romset.crcs_of(g)} if left else set()
        for path in sorted(left):
            if path in replaced:
                status, detail = "skipped_clone", replaced[path]
            else:
                status = self._why_left(path, left[path], barred, by_name, going_crcs, dat_crcs)
                detail = self._bad.get(path, "")
            self.record_file(path, status, detail=detail)
            names.setdefault(status, []).append(path.name)
        for status, files in sorted(names.items()):
            more = f" and {len(files) - _NAMES} more" if len(files) > _NAMES else ""
            self.notes.append(
                f"Not copied, {self.stat_label(status)}: {', '.join(files[:_NAMES])}{more}"
            )
        self.end_files()
        if not result or not (going or left):
            self.logger.warning(f"There are no ROMs in {self.config.get('paths', 'input_roms')}.")
        self._warn_missing_bios([g for _, g in going], by_name)
        self._warn_loose(going)
        if self._mode == ExecutionMode.NORMAL:
            self._tell_damaged(used)

    def _warn_loose(self, going: list[tuple[ReportRow, Game]]) -> None:
        """The arcade emulator opens a ROM only in a zip (a console opens the loose one)."""
        loose = [
            g.name
            for row, g in going
            if g.element.get("sourcefile")
            and any(f.suffix.lower() not in {*archives.EXTENSIONS, ".chd"} for f in row.files)
        ]
        if loose:
            more = f" and {len(loose) - _NAMES} more" if len(loose) > _NAMES else ""
            self.logger.warning(
                "Loose ROMs, without a zip (the arcade emulator does not open them): "
                f"{', '.join(loose[:_NAMES])}{more}"
            )

    def _why_left(  # noqa: PLR0913 — all that decides the reason
        self,
        path: Path,
        igir_status: str,
        barred: set[str],
        by_name: dict[str, Game],
        going_crcs: set[str],
        dat_crcs: set[str],
    ) -> str:
        """Why the file was left out (it is not a replaced clone)."""
        inside = archives.crcs(path) or frozenset()
        known = {"CORRUPT": "skipped_corrupt", "ODD_NAME": "skipped_name"}
        if igir_status in known:
            return known[igir_status]
        if path.stem in barred:
            return "skipped_blacklist"
        # igir calls a copy with a different name "unused": the contents tell what it is.
        if igir_status == "DUPLICATE" or (inside and inside <= going_crcs):
            return "skipped_duplicate"
        game = by_name.get(path.stem)
        if game is not None and game.element.find("disk") is not None:
            need = romset.needed_crcs(game, by_name)
            if need and need <= inside:
                return "skipped_no_disk"
        if game is not None or inside & dat_crcs:
            return "skipped_mismatch"
        return "skipped_not_in_dat"

    def _going_status(self, row: ReportRow, game: Game) -> str:
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="copy_rom",
                source=str(row.files[0]),
                dest=str(self.config.get("paths", "output_roms")),
                reason=game.name,
            )
        return "dry_run" if self._mode == ExecutionMode.DRY_RUN else "in_library"

    def _blacklisted_names(self, games: list[Game]) -> set[str]:
        """Games that the blacklist leaves out: dat_split removed them from the DATs; the master has
        them."""
        words = self._roms.blacklist
        if not words:
            return set()
        try:
            games = games + romset.read_games(Path(self.config.get("paths", "dat_file")))[0]
        except (OSError, DatParseError):
            self.logger.warning(
                "Cannot read the master DAT: the ROMs that the blacklist removed are not known."
            )
        return {g.name for g in games if romset.blacklisted(g, words)}

    def _warn_missing_bios(self, going: list[Game], by_name: dict[str, Game]) -> None:
        have = {g.name for g in going}
        needed: dict[str, int] = {}
        for g in going:
            bios = romset.bios_of(g, by_name)
            if bios is not None and bios.name not in have:
                needed[bios.name] = needed.get(bios.name, 0) + 1
        for name, count in sorted(needed.items()):
            self.logger.warning(
                f"The BIOS {name}.zip is not in the folder of ROMs: {count} game(s) do not "
                "open without it."
            )
