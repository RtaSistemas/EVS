"""
Step organize_images — organize pictures with a close match against the DAT.

Responsibility: connect pictures with different names to their ROMs, with relative symlinks or
copies in the organized output folder.

Three phases (EVS-WO-001, T4 / decision D3):

1. **Plan**: match each picture with the DAT (writes nothing).
2. **Decide**: each game keeps one candidate (sf2.png and sf2.webp are the same destination). The
   picture of the game itself wins over any picture of a clone moved to the parent (the clone only
   stays if there is none). Then the name of the ROM wins over the exact title, which wins over the
   close (fuzzy) match; between close ones, the highest score wins. If equal, the region that comes
   first in `roms.filter_regions`; then, the source path. The result does not depend on the sequence
   of the threads (before, two pictures for the same destination raced).
3. **Place**: one writer for each destination; it makes the copy/link in a temporary file and
   replaces with a rename. What was there goes to the folder of kept files.

Against previous runs, the record `.emupipeline-placements.json` of each output folder is used, with
the same rules. Only a strictly better match replaces the placed one (the picture of the game itself
replaces the one of a clone; a close match replaces only one with a lower score). Nothing replaces a
file that the record does not know (this only with `images.overwrite: true` and an exact match, as
before).

The record also has the SHA-256 of the source: the same unchanged picture is not placed again, also
if the step convert_webp converted it (sf2.png → sf2.webp). A picture that was replaced in the inbox
replaces the previous one.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.hashing import file_sha256
from emupipeline.core.paths import walk_files
from emupipeline.core.processor import BaseProcessor
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.titles import MEDIA_KINDS, picture_name
from emupipeline.core.transaction import atomic_write
from emupipeline.core.verify import quick_problem

if TYPE_CHECKING:
    from emupipeline.core.config import AppConfig
    from emupipeline.core.dat_manager import DatMaster, GameInfo

SIDECAR = ".emupipeline-placements.json"

# Result of _place → statistic of the step
_STAT = {"copied": "matched", "linked": "matched", "no_match": "unmatched"}


# The codes of roms.filter_regions as they are in the names (No-Intro, FBNeo).
_REGION_WORDS = {
    "USA": r"\bUSA?\b", "EUR": r"\bEuro(pe)?\b", "JPN": r"\bJapan\b", "BRA": r"\bBrazil\b",
}  # fmt: skip

# Quality of the type of match: lowest = best. The name of the ROM is the strongest; the clean title
# can be the same for different games; the close one is the weakest.
_KIND_ORDER = {"exact_rom": 0, "exact_title": 1, "fuzzy": 2}


def _quality(match_type: str, score: float, clone: bool) -> tuple[bool, bool, int, float]:
    """Key of the quality (lowest = best): exact always wins over close; then the picture of the
    game itself before one of a clone moved to the parent; then the type of the match and the
    highest score.

    The picture of a clone stays only when there is none of the game itself with the same grade
    (exact or close). An unknown type counts as the weakest.
    """
    kind = _KIND_ORDER.get(match_type, len(_KIND_ORDER))
    return (kind >= _KIND_ORDER["fuzzy"], clone, kind, -score)


@dataclass(frozen=True)
class _Candidate:
    """A picture matched with a destination."""

    source: Path
    dest: Path
    match_type: str  # exact_rom | exact_title | fuzzy
    score: float
    rom_name: str
    clone: bool = False  # it matched a clone, moved to the name of the parent
    game: str = ""  # the game of the DAT that it matched
    region: int = 0  # position of the region of the name in roms.filter_regions (lowest = best)

    @property
    def exact(self) -> bool:
        return self.match_type != "fuzzy"

    @property
    def spot(self) -> Path:
        """The destination without the extension: a game has one picture only."""
        return self.dest.with_name(self.dest.name.removesuffix(self.dest.suffix))

    def quality(self) -> tuple[bool, bool, int, float]:
        """Key of the quality of this candidate (lowest = best)."""
        return _quality(self.match_type, self.score, self.clone)

    def beats(self, rec: dict[str, Any], rec_clone: bool | None) -> bool:
        """True if this candidate must replace the placement recorded in `rec`.

        Only a strictly better match replaces: it never changes back and forth between runs.
        `rec_clone` None (not known if the placed one was of a clone): the picture of the game
        itself wins; the one of a clone is compared as if the placed one was of the game.
        """
        if rec_clone is None:
            rec_clone = not self.clone
        return self.quality() < _quality(
            str(rec.get("match_type")), float(rec.get("score", 0.0)), rec_clone
        )

    def rank(self) -> tuple[bool, bool, int, float, int, str]:
        """Lowest = best: the quality; if equal, the region and the path (deterministic)."""
        return (*self.quality(), self.region, str(self.source))

    def describe(self) -> str:
        return f"{self.match_type} {self.score:.2f} → {self.dest.name}"


@register
class ImageOrganizer(BaseProcessor):
    meta = StepMeta(
        id="organize_images",
        label="Organize pictures",
        group="Pictures",
        description="Gives pictures to ROMs with the DAT. Makes symlinks or copies.",
        requires_dat=True,
        pipeline_order=50,
        destructive=True,
        needs=("paths.images_inbox", "paths.dat_file"),
    )
    default_stat_labels = {
        "placed_for_clones": "pictures for clones and copies in the library",
        "skipped_other_kind": "of a different type (logo, screenshot…)",
    }

    def __init__(
        self,
        dat: DatMaster | None = None,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("ImageOrganizer", mode=mode, audit=audit)
        self.skip_hints["skipped_exists"] = (
            "the picture is there already (a picture that EmuPipeline did not put there "
            "changes only with images.overwrite=true)"
        )
        self.skip_hints["skipped_other_kind"] = (
            "the name shows that it is not of the type of images.media_folder (example: "
            "sf2-marquee.png is a logo)"
        )
        self._dat = dat

        img_cfg = self.config.get("images")
        self._mode_img = getattr(img_cfg, "mode", "symlink")
        self._layout = ImageLayout(self.config)
        self._overwrite = getattr(img_cfg, "overwrite", False)
        self._fuzzy_threshold = getattr(img_cfg, "fuzzy_threshold", 0.80)
        self._valid_exts: set[str] = set(
            getattr(img_cfg, "valid_extensions", [".png", ".jpg", ".jpeg", ".gif", ".webp"])
        )
        # place: also places the close ones; report_only: only reports the close ones.
        self._fuzzy_action = getattr(img_cfg, "fuzzy_action", "place")

        folder = Path(str(getattr(img_cfg, "media_folder", ""))).name
        self._kind = folder if self._layout.by_rom and folder in MEDIA_KINDS else ""
        regions = str(getattr(self.config.get("roms"), "filter_regions", "")).split(",")
        self._regions = [re.compile(_REGION_WORDS.get(r, rf"\b{r}\b"), re.I) for r in regions if r]

        self._unmatched: list[str] = []
        self._bad: list[str] = []
        self._out_dir: Path = Path()
        self._sidecars: dict[Path, dict[str, dict[str, Any]]] = {}
        self._dirty: set[Path] = set()
        self._sidecar_lock = threading.Lock()

    def run(self, dat: DatMaster | None = None, **kwargs: Any) -> None:  # noqa: C901 — long function that existed; a split needs tests for each branch (pending)
        if not self._resolve_dat(dat):
            return

        src_dir = self._resolve_dir(
            self.config.get("paths", "images_inbox"),
            "Inbox of pictures (paths.images_inbox)",
        )
        if src_dir is None:
            return
        out_dir = self._out_dir = self._layout.folder
        self.logger.debug(
            f"ROMs in the library: {len(self._layout.library)}"
        )  # read before the threads
        files = self.scan(src_dir, extensions=self._valid_exts)
        if not files:
            self.logger.warning("There are no files to process.")
            return

        # 1) Plan (only reads)
        with ThreadPoolExecutor(max_workers=self.threads) as pool:
            plans = list(pool.map(lambda f: (f, self._plan(f, out_dir)), files))

        # 2) Decide: one candidate for each destination. What will only be reported does not
        #    compete: each close
        # one in report_only is reported, and does not prevent a placement.
        best: dict[Path, _Candidate] = {}
        for _, plan in plans:
            if isinstance(plan, _Candidate) and not self._report_only(plan):
                current = best.get(plan.spot)
                if current is None or plan.rank() < current.rank():
                    best[plan.spot] = plan
        close = [f"{c.source.name} → {c.rom_name}" for c in best.values() if not c.exact]
        self._note_names("Found by a similar name, examine them", close)
        self._note_names("Not complete pictures", sorted(self._bad))

        # 3) Place (one writer for each destination)
        self._start_step_metrics(len(files))
        tracker = self.begin_files(len(files))
        for f, plan in plans:
            if tracker.tripped is not None or self.cancelled:
                break  # breaker (WO-001 T8) or Cancel in the panel
            if not isinstance(plan, _Candidate):
                self.record_file(f, _STAT.get(plan, plan))
                continue
            winner = best.get(plan.spot, plan)
            if winner is not plan and not self._report_only(plan):
                self.record_file(
                    f, "skipped_better_match", detail=f"{winner.source.name}: {winner.describe()}"
                )
                continue
            tracker.start(str(f))
            status = self._place(plan)
            self.record_file(f, _STAT.get(status, status), detail=plan.describe())
        if tracker.tripped is None and not self.cancelled:
            self._place_for_clones([p for _, p in plans if isinstance(p, _Candidate)])
        self._flush_sidecars()
        self.end_files()
        self._save_unmatched_report()

    def _place_for_clones(self, plans: list[_Candidate]) -> None:
        """
        es-de: each clone that is in the folder of ROMs gets its own picture or the one of the
        family, and a ROM that is repeated in a different subfolder gets the same one.

        ES-DE searches for the picture by the name of the ROM: with sf2ce.zip, sf2.png is not shown.
        """
        clones = self._library_clones() if self._layout.by_rom else {}
        best: dict[Path, _Candidate] = {}
        for c in plans:
            if self._report_only(c):
                continue
            for stem, name in clones.get(c.rom_name.lower(), {}).items():
                dest = stem.with_name(f"{stem.name}{c.dest.suffix}")
                mine = replace(c, dest=dest, rom_name=name, clone=c.game != name)
                if stem not in best or mine.rank() < best[stem].rank():
                    best[stem] = mine
        for c in best.values():
            status = self._place(c)
            if status in ("copied", "linked", "dry_run", "audit_recorded"):
                self.update_stat("placed_for_clones")
            elif status == "error":
                self.update_stat("error")

    def _library_clones(self) -> dict[str, dict[Path, str]]:
        """
        The ROMs that do not use the main picture of the game: clones, and the same ROM in another
        folder.

        parent → {path of the picture, without the extension: name of the ROM}.
        """
        places: dict[str, dict[Path, str]] = {}
        for name, spots in self._layout.library.items():
            game = self.dat.get_game(name)
            if game is None:
                continue
            for spot in spots:
                stem = self._layout.folder / spot
                if stem != self._layout.stem(game):
                    places.setdefault(game.parent or name, {})[stem] = name
        return places

    def process_file(self, file_path: Path) -> str:
        result = self._match_and_place(file_path, self._out_dir)
        return _STAT.get(result, result)

    def _match_and_place(self, file_path: Path, out_dir: Path) -> str:
        """
        Match a picture and place it in out_dir (the three phases for one file only).

        Returns one of: "copied" | "linked" | "no_match" | "skipped_exists" |
                        "skipped_better_match" | "skipped_untracked" | "fuzzy_reported" |
                        "skipped_ext" | "dry_run" | "audit_recorded" | "error"
        """
        plan = self._plan(file_path, out_dir)
        if not isinstance(plan, _Candidate):
            return plan
        status = self._place(plan)
        self._flush_sidecars()
        return status

    # ── phase 1: plan ───────────────────────────────────────────────────

    def _plan(self, file_path: Path, out_dir: Path) -> _Candidate | str:
        """Candidate for the picture, or the reason why there is none."""
        if file_path.suffix.lower() not in self._valid_exts:
            return "skipped_ext"
        if self._dat is None:
            self.logger.error("DatMaster is not available in _match_and_place.")
            return "error"
        if refused := self._refuse_source(file_path):
            return refused
        game, match_type, score = self.dat.search_scored(file_path.name, self._fuzzy_threshold)
        if game is None or match_type is None:
            self._unmatched.append(file_path.name)
            return "no_match"
        self._layout.folder = out_dir
        stem = self._layout.stem(game)
        if stem is None:
            self.logger.warning(
                f"{file_path.name}: the DAT gives a name that would go out of the folder of "
                f"pictures ({game.parent or game.name!r}); it was not put there."
            )
            return "skipped_unsafe_name"
        dest = stem.with_name(f"{stem.name}{file_path.suffix.lower()}")
        clone = game.parent not in ("", game.name)
        return _Candidate(
            file_path, dest, match_type, score, stem.name, clone, game.name, self._region(file_path)
        )

    def _refuse_source(self, picture: Path) -> str | None:
        """The status of a picture that is not usable (damaged, other type), or None."""
        if problem := quick_problem(picture):
            self._bad.append(f"{picture.name} ({problem})")
            return "skipped_bad_picture"
        kind = picture_name(picture.stem)[1]
        return "skipped_other_kind" if kind and self._kind and kind != self._kind else None

    def _region(self, picture: Path) -> int:
        """Position of the region in parentheses in the name (without a known region: the last)."""
        tags = " ".join(re.findall(r"\(.*?\)", picture.stem))
        found = (i for i, region in enumerate(self._regions) if region.search(tags))
        return next(found, len(self._regions))

    # ── phase 3: place ────────────────────────────────────────────────────

    def _place(self, c: _Candidate) -> str:
        there = self._there(c)
        rec = self._placement(c)
        # With a record, it is valid also without the file: the step convert_webp can have converted
        # it.
        if there or rec is not None:
            refusal = self._refuse_replace(c, rec, c.dest in there)
            if refusal is not None:
                return refusal

        report_only = self._report_only(c)
        if self._mode == ExecutionMode.AUDIT:
            return self._audit_record(
                action="report_fuzzy" if report_only else f"create_{self._mode_img}",
                source=str(c.source),
                dest=str(c.dest),
                reason=f"match={c.match_type} score={c.score:.2f} game={c.rom_name}",
                would_delete=bool(there) and not report_only,
                match_type=c.match_type,
                score=c.score,
            )
        if report_only:
            self.logger.info(f"[fuzzy {c.score:.2f}] {c.source.name} → {c.dest.name} (report only)")
            return "fuzzy_reported"
        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.debug(f"[DRY] {c.match_type}: {c.source.name} → {c.dest.name}")
            return "dry_run"

        c.dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = c.dest.with_name(f".tmp-{os.getpid()}-{threading.get_ident()}-{c.dest.name}")
        try:
            if self._mode_img == "symlink":
                tmp.symlink_to(Path(os.path.relpath(c.source, c.dest.parent)))
                result = "linked"
            else:
                shutil.copy2(c.source, tmp)
                result = "copied"
            for old in there:
                self.discard(old, reason=f"replaced by {c.source.name} ({c.describe()})")
            tmp.replace(c.dest)
        except Exception as exc:  # noqa: BLE001 — the error of an item becomes the status 'error'; it never stops the batch
            if tmp.exists() or tmp.is_symlink():
                tmp.unlink()
            self.logger.error(f"Error in {c.source.name}: {exc}")
            return "error"
        self._remember(c, file_sha256(c.source))
        return result

    def _report_only(self, c: _Candidate) -> bool:
        """True if the candidate is only reported (close match with fuzzy_action report_only)."""
        return not c.exact and self._fuzzy_action == "report_only"

    def _refuse_replace(
        self, c: _Candidate, rec: dict[str, Any] | None, existing: bool
    ) -> str | None:
        """Reason to not replace the destination (or what was placed there), or None."""
        if rec is None:  # file that the record does not know
            if not self._overwrite:
                return "skipped_exists"
            return None if c.exact else "skipped_untracked"
        if rec.get("source") == str(c.source) and rec.get("match_type") == c.match_type:
            # The same source: it comes back only if the contents changed.
            return "skipped_exists" if self._unchanged(c, rec, existing) else None
        if c.beats(rec, self._recorded_clone(c, rec)):
            return None
        return "skipped_better_match"

    def _recorded_clone(self, c: _Candidate, rec: dict[str, Any]) -> bool | None:
        """Was the recorded placement of a clone? None if it is not known.

        The previous version did not write `clone`: the DAT answers from the recorded source, if it
        still matches a game that goes to this same destination.
        """
        if "clone" in rec:
            return bool(rec["clone"])
        game, match_type, _ = self.dat.search_scored(
            Path(str(rec.get("source", ""))).name, self._fuzzy_threshold
        )
        if game is None or match_type is None or (game.parent or game.name) != c.rom_name:
            return None
        return game.parent not in ("", game.name)

    def _unchanged(self, c: _Candidate, rec: dict[str, Any], existing: bool) -> bool:
        """Does the source have the contents that were placed the last time?"""
        digest = file_sha256(c.source)
        if "sha256" in rec:
            return bool(rec["sha256"] == digest)
        # Old record, without the hash: compare with the placed file (and keep the hash). If it
        # already became a different format (sf2.png → sf2.webp, possibly enlarged and with a
        # preset), there is nothing to compare: it counts as the same. To place the PNG again would
        # make the step convert_webp replace the finished WebP with a conversion of the original.
        if existing:
            if file_sha256(c.dest) != digest:
                return False
        elif not any(c.dest.with_suffix(ext).is_file() for ext in _PLACED_IMAGE_EXTS):
            return False
        if self._mode == ExecutionMode.NORMAL:
            self._remember(c, digest)
        return True

    # ── record of placements (.emupipeline-placements.json) ────────────────

    def _sidecar(self, folder: Path) -> dict[str, dict[str, Any]]:
        with self._sidecar_lock:
            if folder not in self._sidecars:
                data: dict[str, dict[str, Any]] = {}
                path = folder / SIDECAR
                if path.exists():
                    try:
                        raw = json.loads(path.read_text(encoding="utf-8"))
                        data = dict(raw.get("entries", {}))
                    except (OSError, ValueError, AttributeError):
                        self.logger.warning(f"Cannot read the record, ignored: {path}")
                self._sidecars[folder] = data
            return self._sidecars[folder]

    @staticmethod
    def _there(c: _Candidate) -> list[Path]:
        """The pictures that the game already has at the destination, in any format."""
        names = dict.fromkeys((c.dest.suffix, *_PLACED_IMAGE_EXTS))
        found = (c.spot.with_name(f"{c.spot.name}{ext}") for ext in names)
        return [p for p in found if p.exists() or p.is_symlink()]

    def _placement(self, c: _Candidate) -> dict[str, Any] | None:
        """What was placed for this game (the same name first; if not, a different format)."""
        entries = self._sidecar(c.dest.parent)
        names = (c.dest.name, *(f"{c.spot.name}{ext}" for ext in _PLACED_IMAGE_EXTS))
        return next((entries[n] for n in names if n in entries), None)

    def _remember(self, c: _Candidate, digest: str) -> None:
        entries = self._sidecar(c.dest.parent)
        with self._sidecar_lock:
            for ext in _PLACED_IMAGE_EXTS:
                entries.pop(f"{c.spot.name}{ext}", None)
            entries[c.dest.name] = {
                "source": str(c.source),
                "sha256": digest,
                "match_type": c.match_type,
                "score": c.score,
                "clone": c.clone,
                "run_id": self.context.run_id,
            }
            self._dirty.add(c.dest.parent)

    def _flush_sidecars(self) -> None:
        with self._sidecar_lock:
            dirty, self._dirty = self._dirty, set()
            for folder in dirty:
                payload = {"version": 1, "entries": self._sidecars[folder]}
                with atomic_write(folder / SIDECAR) as tmp:
                    # ASCII: a name that is not UTF-8 (surrogate \udce3 from an old disk) becomes an
                    # escape and comes back the same; with ensure_ascii=False the write raised an
                    # exception.
                    tmp.write_text(json.dumps(payload, ensure_ascii=True, indent=1), "ascii")

    def _save_unmatched_report(self) -> None:
        if not self._unmatched or self._mode != ExecutionMode.NORMAL:
            return
        reports_dir = self.config.get("paths", "output_reports")
        if reports_dir:
            Path(reports_dir).mkdir(parents=True, exist_ok=True)
            report = Path(reports_dir) / "unmatched_images.txt"
            # A name that is not UTF-8: the original bytes (the report does not stop).
            report.write_text(
                "\n".join(sorted(self._unmatched)), encoding="utf-8", errors="surrogateescape"
            )
            self.logger.info(f"Pictures without a match: {len(self._unmatched)} → {report}")


# Formats that a placed picture can have after the other steps (WebP of the step convert_webp).
_PLACED_IMAGE_EXTS = (".webp", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".avif")


# ROM of a game of an arcade DAT (the CHD is in a separate folder, with a different name).
_ROM_EXTS = frozenset({".zip", ".7z"})


def image_stem(
    images_dir: Path, game: GameInfo, organization_mode: str, *, own_name: bool = False
) -> Path | None:
    """
    Path (without the extension) of the picture of a game in `images_dir`, as organize_images places
    it.

    Clones use the name of the parent (one picture for each game), unless `own_name` is given. With
    `subfolders`, the folder is the driver. None if the DAT gives a name that would go out of the
    folder (the step generate_metadata uses the same function).
    """
    rom_name = game.parent if game.parent and not own_name else game.name
    subfolder = organization_mode == "subfolders"
    # Name and folder come from the DAT (downloaded from the internet): no "/", "\\", or "..".
    if not _safe_part(rom_name) or (subfolder and not _safe_part(game.driver)):
        return None
    return (images_dir / game.driver if subfolder else images_dir) / rom_name


class ImageLayout:
    """
    Where the picture of each game is, from the config (steps organize_images and
    generate_metadata).

    `es-de`: `<images>/<system>/<type>/`, with the same subfolder as the ROM. ES-DE ignores the
    `<image>` of the gamelist and searches for the picture by the path of the ROM; thus a clone that
    is in the library needs a picture with its own name. If the ROM is already in the library, its
    place is used (subfolder made by hand, KOF97.zip); if not, the one of the config.
    """

    def __init__(self, config: AppConfig) -> None:
        images = config.get("images")
        self.folder = Path(str(config.get("paths", "images")))
        self.by_rom = images.organization_mode == "es-de"
        self._roms = Path(str(config.get("paths", "output_roms")))
        self._mode = str(images.organization_mode)
        if self.by_rom:
            self.folder /= images.media_folder
            self._mode = "subfolders" if config.get("roms").organize_subfolders else "flat"

    @cached_property
    def library(self) -> dict[str, list[Path]]:
        """es-de: name of the ROM in lowercase → where it is, without the extension (the nearest to
        the root first)."""
        found: dict[str, list[Path]] = {}
        if self.by_rom and self._roms.is_dir():
            for rom in walk_files(self._roms):
                if rom.suffix.lower() in _ROM_EXTS:
                    place = rom.relative_to(self._roms).with_name(rom.stem)
                    found.setdefault(rom.stem.lower(), []).append(place)
        for places in found.values():
            places.sort(key=lambda p: len(p.parts))
        return found

    def stem(self, game: GameInfo, *, own_name: bool = False) -> Path | None:
        """Path without the extension (None: a name that would go out of the folder)."""
        name = game.parent if game.parent and not own_name else game.name
        if name in self.library:
            return self.folder / self.library[name][0]
        return image_stem(self.folder, game, self._mode, own_name=own_name)


def _safe_part(name: str) -> bool:
    """A name that becomes one path component only, in the output folder."""
    return bool(name) and name not in {".", ".."} and not any(c in name for c in "/\\\x00")
