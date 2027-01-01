"""Step generate_metadata — makes the gamelist.xml for EmulationStation.

- `<path>` and `<image>` are relative to the folder of the ROMs (`./sf2.zip`): each EmulationStation
  resolves "./" from the folder of the system, in any place that the gamelist is (ES-DE reads it
  from ~/ES-DE/gamelists/<system>/ and ignores the one in the folder of the ROMs). Outside it, the
  full path.
- The picture of each game is searched where the step organize_images puts it
  (`step_organize.ImageLayout`): with the name of the ROM, then with the one of the parent; with any
  picture extension.
- ES-DE writes `<alternativeEmulator>` outside the `<gameList>`: the file has more than one root. It
  is read and written in this way (`_read_gamelist`).
- From the DAT: name, year, manufacturer (and the licensee); from the catver.ini, the genre (the one
  of the parent, if the clone has none). A field without a value is not written. A BIOS is not a
  game: it is left out.
- A gamelist.xml that exists: ES-DE writes favorites, play counts, and scraper descriptions in it.
  Each game (found by its `<path>`) keeps what it has: the name, the description, the genre, and the
  picture in the file win over the ones of the DAT (D32). The step fills only what is empty, the
  description that it made itself (`Driver: …`), and a picture that does not exist now (it became
  WebP). Games that the step does not make (CHD, other systems) stay in the file. The previous file
  goes to the folder of kept files, and the new one is written with an atomic operation. If the
  result is equal to what is there, nothing is written or kept.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import After, StepMeta
from emupipeline.core.transaction import atomic_write
from emupipeline.steps.step_organize import ImageLayout

if TYPE_CHECKING:
    from emupipeline.core.dat_manager import DatMaster

# Extensions to search, in this sequence (the WebP of the step convert_webp first).
_IMAGE_EXTS = (".webp", ".png", ".jpg", ".jpeg", ".gif")


_OUR_DESC = (
    "Driver: "  # start of the description that this step makes (it is not a text of the user)
)

_NAMES = 15  # names in the warning

_YEAR = re.compile(r"[12]\d{3}")  # "199?" and "1991-1993" do not become an invented date
_LICENSE = re.compile(r"(.+?) \((.+) license\)")  # "Capcom (Romstar license)"


@register
class MetadataGenerator(WholeRunStep):
    meta = StepMeta(
        id="generate_metadata",
        label="Make gamelist.xml",
        group="Videos & Metadata",
        description="Makes gamelist.xml with metadata for EmulationStation.",
        requires_dat=True,
        pipeline_order=90,
        destructive=True,
        needs=("paths.dat_file",),
        after=(
            After(
                "rom_manager", ("the game list shows the ROMs that this step puts in the folder")
            ),
            After(
                "organize_images",
                "the game list names the media files as they are when the step runs",
            ),
            After(
                "upscale_images",
                "the game list names the media files as they are when the step runs",
            ),
            After(
                "image_presets",
                "the game list names the media files as they are when the step runs",
            ),
            After(
                "image_normalize",
                "the game list names the media files as they are when the step runs",
            ),
            After(
                "convert_webp",
                "the game list names the media files as they are when the step runs",
            ),
            After(
                "optimize_videos",
                "the game list names the media files as they are when the step runs",
            ),
        ),
    )

    default_stat_labels = {
        "entries": "games in the list",
        "kept_texts": "with your texts kept",
    }

    def __init__(
        self,
        dat: DatMaster | None = None,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("MetadataGenerator", mode=mode, audit=audit)
        self._dat = dat

    def _warn_left_out(self, unknown: list[str], bios: list[str]) -> None:
        """Tell what did not go into the gamelist: other formats, zips that are not in the DAT, and
        BIOS."""
        self._log_notes()
        if unknown:
            self.logger.warning(
                f"{len(unknown)} zip(s) that are not in the DAT do not go into gamelist.xml: "
                f"{_few(unknown)}"
            )
        if bios:
            self.logger.info(f"{len(bios)} BIOS not in the list (they are not games): {_few(bios)}")

    def run(self, dat: DatMaster | None = None, **kwargs: Any) -> None:
        if not self._resolve_dat(dat) or (
            self._mode == ExecutionMode.AUDIT and not self._require_audit()
        ):
            return

        roms_dir = Path(str(self.config.get("paths", "output_roms")))
        xml_out = Path(str(self.config.get("paths", "output_xml")))
        if self._mode != ExecutionMode.NORMAL and not roms_dir.exists():
            # The first simulation of the pipeline: nothing exists yet, and this is not an error.
            self.logger.warning(
                f"{roms_dir} does not exist yet: “Organize ROMs” makes this folder in the "
                "real run. Only after that is it possible to know which games go into "
                "gamelist.xml."
            )
            return
        root, legacy = self._games(roms_dir, xml_out)
        count = len(root)

        # The simulation reads and joins the current gamelist as the run does: what it tells is what
        # occurs.
        outside: list[ET.Element] = []
        added = count
        if xml_out.exists():
            try:
                old_root, outside = _read_gamelist(xml_out.read_bytes())
            except (ET.ParseError, OSError) as exc:
                self.update_stat("error")
                self.logger.error(
                    f"{xml_out} is not a gamelist that can be read ({exc}). It was not "
                    "changed, because it can contain your favorites. Repair the file, or "
                    "move it out of the folder, then run again."
                )
                return
            added = self._merge_existing(root, old_root, (roms_dir, xml_out.parent), legacy)
        data = _gamelist_bytes([*outside, root])
        same = xml_out.is_file() and xml_out.read_bytes() == data
        summary = f"{count} games ({added} new)"

        if self._mode == ExecutionMode.AUDIT:
            if not same:
                self.audit.record(
                    step=self.name,
                    action="create_gamelist_xml",
                    source=str(roms_dir),
                    dest=str(xml_out),
                    reason=summary,
                )
            return

        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.info(
                f"[DRY] gamelist.xml is up to date: {count} games ({xml_out})"
                if same
                else f"[DRY] Would write gamelist.xml with {summary} → {xml_out}"
            )
            return

        # NORMAL
        self.update_stat("entries", count)
        if same:
            # Nothing changed: do not write it again and do not keep one more equal copy.
            self.logger.info(f"gamelist.xml is up to date: {count} games ({xml_out})")
            return
        with atomic_write(
            xml_out,
            discard_existing=lambda old: self.discard(old, reason="gamelist.xml was made again"),
        ) as tmp:
            tmp.write_bytes(data)
        self.logger.info(f"gamelist.xml made: {summary} → {xml_out}")

    def _games(self, roms_dir: Path, xml_out: Path) -> tuple[ET.Element, dict[str, str]]:
        """
        The `<gameList>` with one `<game>` for each ROM that is in the DAT.

        The second value connects the `<path>` as old versions wrote it (relative to a different
        folder, or full) to the current one.
        """
        catver_raw = self.config.get("paths", "catver_ini")
        genres = self._genres(Path(str(catver_raw)) if catver_raw else None)
        layout = ImageLayout(self.config)
        root = ET.Element("gameList")
        legacy: dict[str, str] = {}
        unknown: list[str] = []
        bios: list[str] = []
        for rom_path in self.scan(roms_dir, extensions={".zip"}):
            game = self.dat.get_game(rom_path.stem)
            if game is None:
                unknown.append(rom_path.name)
                continue
            if game.is_bios:
                bios.append(rom_path.name)
                continue
            entry = _gamelist_path(rom_path, roms_dir)
            if not _is_utf8(entry):
                self.update_stat("error")
                self.logger.error(
                    f"{entry!r}: the folder name is not in UTF-8 and cannot go into "
                    "gamelist.xml. Change the name of the folder and run again."
                )
                continue
            for old_base in (roms_dir.parent, xml_out.parent):
                legacy[_gamelist_path(rom_path, old_base)] = entry
            legacy[str(rom_path)] = entry

            image = _find_image(layout.stem(game, own_name=True)) or _find_image(layout.stem(game))
            maker, licensee = _makers(game.manufacturer)
            fields = {
                "path": entry,
                "name": game.description,
                "desc": f"{_OUR_DESC}{game.driver}",
                "releasedate": f"{game.year}0101T000000" if _YEAR.fullmatch(game.year) else "",
                "developer": maker,
                "publisher": licensee,
                "genre": genres.get(game.name) or genres.get(game.parent, ""),
                "image": _gamelist_path(image, roms_dir) if image else "",
            }
            game_el = ET.SubElement(root, "game")
            for tag, text in fields.items():
                if text:
                    ET.SubElement(game_el, tag).text = text
        self._warn_left_out(unknown, bios)
        return root, legacy

    def _merge_existing(
        self,
        root: ET.Element,
        old_root: ET.Element,
        bases: tuple[Path, ...],
        legacy: dict[str, str],
    ) -> int:
        """
        Bring from the previous gamelist what the user (or ES-DE) wrote in it.

        Return how many games were not there.

        `legacy`: old <path> → new; a game written with the old path is the same game.
        `bases`: folders that a written "./" can refer to (the one of the ROMs first).
        """
        generated = {_entry_path(g): g for g in root.findall("game")}
        kept = 0
        known: set[str] = set()
        for old in old_root:
            key = _entry_path(old)
            new = generated.get(legacy.get(key, key)) if old.tag == "game" else None
            if new is None:
                root.append(old)  # game (or element) that this step does not make
                continue
            known.add(_entry_path(new))
            if _keep_user_fields(new, old, bases):
                kept += 1
        if kept:
            self.update_stat("kept_texts", kept)
            self.logger.info(
                f"{kept} game(s) with texts or a picture that were in gamelist.xml already "
                "(different from the DAT). To use those of the DAT, delete the field."
            )
        return len(generated) - len(known)

    def _genres(self, catver: Path | None) -> dict[str, str]:
        """Genres of the catver.ini; if it is configured but not usable, a warning (the genres would
        be empty)."""
        if catver is None:
            return {}
        if not catver.is_file():
            self.logger.warning(f"catver.ini does not exist: {catver}. The games have no category.")
            return {}
        genres = self._load_catver(catver)
        if not genres:
            self.logger.warning(
                f"{catver}: there are no categories in the section [Category]. The games have "
                "no category."
            )
        return genres

    @staticmethod
    def _load_catver(path: Path) -> dict[str, str]:
        genres: dict[str, str] = {}
        in_section = False
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line == "[Category]":
                in_section = True
                continue
            if in_section and line.startswith("["):
                break
            if in_section and "=" in line:
                name, genre = line.split("=", 1)
                genres[name.strip().lower()] = genre.strip()
        return genres


def _few(names: list[str]) -> str:
    """The first names, and how many more there are."""
    more = f" and {len(names) - _NAMES} more" if len(names) > _NAMES else ""
    return f"{', '.join(names[:_NAMES])}{more}"


def _makers(manufacturer: str) -> tuple[str, str]:
    """Who made it and who published it with a license (empty if the DAT does not tell)."""
    match = _LICENSE.fullmatch(manufacturer)
    return (match[1], match[2]) if match else (manufacturer, "")


def _is_utf8(text: str) -> bool:
    """Can the text be written in UTF-8? (a file name in latin-1 cannot)"""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _keep_user_fields(new: ET.Element, old: ET.Element, bases: tuple[Path, ...]) -> bool:
    """
    Put in `new` what `old` has; True if a text of the user won over a different value.

    `bases`: the folders that the picture can be relative to.
    """
    kept = False
    for child in old:
        ours = new.find(child.tag)
        if ours is None:
            new.append(child)
            continue
        text = (child.text or "").strip()
        if child.tag == "path" or not _is_the_users(child.tag, text, ours.text or "", bases):
            continue
        if text != (ours.text or ""):
            kept = True
        ours.text = child.text
    return kept


def _is_the_users(tag: str, text: str, ours: str, bases: tuple[Path, ...]) -> bool:
    """Does the value in the gamelist stay? (empty, made by us, or a picture that went away: no)"""
    if not text or (tag == "desc" and text.startswith(_OUR_DESC)):
        return False
    if tag != "image":
        return True
    # The same picture, written with the old path, is ours.
    mine = (bases[0] / ours).resolve()
    found = [p for p in (base / Path(text).expanduser() for base in bases) if p.exists()]
    return bool(found) and all(p.resolve() != mine for p in found)


def _read_gamelist(data: bytes) -> tuple[ET.Element, list[ET.Element]]:
    """
    The `<gameList>` and what ES-DE writes next to it (`<alternativeEmulator>`).

    Raises:
        ET.ParseError: it is not XML, or it has no `<gameList>`.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:  # a different encoding, told in the declaration: expat reads it
        root = ET.fromstring(data)  # noqa: S314 — local file of the user; expat does not resolve external entities (Python >= 3.7.1)
        if root.tag != "gameList":
            raise ET.ParseError("has no <gameList>") from None
        return root, []
    body = re.sub(r"^\s*<\?xml.*?\?>", "", text, count=1, flags=re.DOTALL)
    doc = ET.fromstring(f"<doc>{body}</doc>")  # noqa: S314 — local file of the user; expat does not resolve external entities (Python >= 3.7.1)
    games = doc.find("gameList")
    if games is None:
        raise ET.ParseError("has no <gameList>")
    return games, [e for e in doc if e is not games]


def _gamelist_bytes(elements: list[ET.Element]) -> bytes:
    """The file: the declaration and each element of the first level."""
    parts = ['<?xml version="1.0" encoding="UTF-8"?>']
    for element in elements:
        ET.indent(element, space="  ")
        element.tail = None
        parts.append(ET.tostring(element, encoding="unicode"))
    return ("\n".join(parts) + "\n").encode("utf-8")


def _find_image(stem: Path | None) -> Path | None:
    """The first picture `stem.<ext>` that exists (None if the name is not safe)."""
    if stem is None:
        return None
    for ext in _IMAGE_EXTS:
        candidate = stem.with_name(f"{stem.name}{ext}")
        if candidate.exists():
            return candidate
    return None


def _entry_path(game: ET.Element) -> str:
    """The `<path>` of a game of the gamelist, as a key (without spaces at the ends)."""
    return (game.findtext("path") or "").strip()


def _gamelist_path(path: Path, base: Path) -> str:
    """`./relative` if it is below the folder of the gamelist; if not, the full path."""
    try:
        return f"./{path.relative_to(base)}"
    except ValueError:
        return str(path)
