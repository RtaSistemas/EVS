"""Step generate_metadata — Geração de gamelist.xml para EmulationStation.

- `<path>` e `<image>` são relativos à pasta das ROMs (`./sf2.zip`): todo EmulationStation
  resolve "./" pela pasta do sistema, onde quer que o gamelist esteja (o ES-DE o lê de
  ~/ES-DE/gamelists/<sistema>/ e ignora o que está na pasta das ROMs). Fora dela, o
  caminho completo.
- A imagem de cada jogo é procurada onde o step organize_images a coloca (`step_organize.ImageLayout`):
  com o nome da ROM, depois com o do parent; em qualquer extensão de imagem.
- O ES-DE grava `<alternativeEmulator>` fora do `<gameList>`: o arquivo não tem uma raiz
  só. É lido e gravado assim (`_read_gamelist`).
- Do DAT: nome, ano, fabricante (e quem licenciou); do catver.ini, o gênero (o do original,
  se o clone não tem). Campo sem valor não é gravado. BIOS não é jogo: fica de fora.
- gamelist.xml que já existe: o ES-DE grava nele favoritos, contagem de partidas,
  descrições do scraper… Cada jogo (casado por `<path>`) mantém o que já tem: o nome,
  a descrição, o gênero e a imagem que estão lá vencem os do DAT (D32). O step só
  preenche o que está vazio, a descrição que ele mesmo gerou (`Driver: …`) e a imagem
  que não existe mais (virou WebP). Jogos que o step não gera
  (CHD, outros sistemas) continuam no arquivo. O anterior vai para a pasta de
  originais e o novo é gravado de forma atômica; se o resultado é igual ao que já
  está lá, nada é gravado nem guardado.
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

# Extensões procuradas, nesta ordem (o WebP do step convert_webp primeiro).
_IMAGE_EXTS = (".webp", ".png", ".jpg", ".jpeg", ".gif")


_OUR_DESC = "Driver: "  # começo da descrição que este step gera (não é texto do usuário)

_NAMES = 15  # nomes citados no aviso

_YEAR = re.compile(r"[12]\d{3}")  # "199?" e "1991-1993" não viram data inventada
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
        """Diz o que não entrou no gamelist: outros formatos, zips fora do DAT e BIOS."""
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
            # A primeira simulação do pipeline: nada foi criado ainda, e isso não é erro.
            self.logger.warning(
                f"{roms_dir} does not exist yet: “Organize ROMs” makes this folder in the "
                "real run. Only after that is it possible to know which games go into "
                "gamelist.xml."
            )
            return
        root, legacy = self._games(roms_dir, xml_out)
        count = len(root)

        # A simulação lê e junta o gamelist atual como a execução: o que ela diz é o que acontece.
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
            # Nada mudou: não regrava nem guarda outra cópia igual nos originais.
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
        O `<gameList>` com um `<game>` por ROM que está no DAT.

        O segundo valor liga o `<path>` como versões antigas gravavam (relativo a outra
        pasta, ou completo) ao de agora.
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
        Traz do gamelist anterior o que o usuário (ou o ES-DE) gravou nele.

        Devolve quantos jogos não estavam lá.

        `legacy`: <path> antigo → novo; o jogo gravado com o caminho antigo é o mesmo jogo.
        `bases`: pastas a que um "./" gravado pode se referir (a das ROMs primeiro).
        """
        generated = {_entry_path(g): g for g in root.findall("game")}
        kept = 0
        known: set[str] = set()
        for old in old_root:
            key = _entry_path(old)
            new = generated.get(legacy.get(key, key)) if old.tag == "game" else None
            if new is None:
                root.append(old)  # jogo (ou elemento) que este step não gera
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
        """Gêneros do catver.ini; configurado mas inútil, avisa (os gêneros sairiam vazios)."""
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
    """Os primeiros nomes e quantos faltam."""
    more = f" and {len(names) - _NAMES} more" if len(names) > _NAMES else ""
    return f"{', '.join(names[:_NAMES])}{more}"


def _makers(manufacturer: str) -> tuple[str, str]:
    """Quem fez e quem publicou sob licença (vazio se o DAT não diz)."""
    match = _LICENSE.fullmatch(manufacturer)
    return (match[1], match[2]) if match else (manufacturer, "")


def _is_utf8(text: str) -> bool:
    """O texto pode ser gravado em UTF-8? (um nome de arquivo em latin-1 não pode)"""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _keep_user_fields(new: ET.Element, old: ET.Element, bases: tuple[Path, ...]) -> bool:
    """
    Põe em `new` o que `old` tem; True se um texto do usuário venceu um valor diferente.

    `bases`: as pastas a que a imagem pode ser relativa.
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
    """O valor que já estava no gamelist fica? (vazio, gerado por nós ou imagem que sumiu: não)"""
    if not text or (tag == "desc" and text.startswith(_OUR_DESC)):
        return False
    if tag != "image":
        return True
    # A mesma imagem, escrita com o caminho antigo, é a nossa.
    mine = (bases[0] / ours).resolve()
    found = [p for p in (base / Path(text).expanduser() for base in bases) if p.exists()]
    return bool(found) and all(p.resolve() != mine for p in found)


def _read_gamelist(data: bytes) -> tuple[ET.Element, list[ET.Element]]:
    """
    O `<gameList>` e o que o ES-DE grava ao lado dele (`<alternativeEmulator>`).

    Raises:
        ET.ParseError: não é XML, ou não tem `<gameList>`.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:  # outra codificação, dita na declaração: o expat a lê
        root = ET.fromstring(data)  # noqa: S314 — arquivo local do usuário; o expat não resolve entidades externas (Python >= 3.7.1)
        if root.tag != "gameList":
            raise ET.ParseError("has no <gameList>") from None
        return root, []
    body = re.sub(r"^\s*<\?xml.*?\?>", "", text, count=1, flags=re.DOTALL)
    doc = ET.fromstring(f"<doc>{body}</doc>")  # noqa: S314 — arquivo local do usuário; o expat não resolve entidades externas (Python >= 3.7.1)
    games = doc.find("gameList")
    if games is None:
        raise ET.ParseError("has no <gameList>")
    return games, [e for e in doc if e is not games]


def _gamelist_bytes(elements: list[ET.Element]) -> bytes:
    """O arquivo: a declaração e cada elemento do primeiro nível."""
    parts = ['<?xml version="1.0" encoding="UTF-8"?>']
    for element in elements:
        ET.indent(element, space="  ")
        element.tail = None
        parts.append(ET.tostring(element, encoding="unicode"))
    return ("\n".join(parts) + "\n").encode("utf-8")


def _find_image(stem: Path | None) -> Path | None:
    """A primeira imagem `stem.<ext>` que existe (None se o nome não é seguro)."""
    if stem is None:
        return None
    for ext in _IMAGE_EXTS:
        candidate = stem.with_name(f"{stem.name}{ext}")
        if candidate.exists():
            return candidate
    return None


def _entry_path(game: ET.Element) -> str:
    """O `<path>` de um jogo do gamelist, como chave (sem espaços nas pontas)."""
    return (game.findtext("path") or "").strip()


def _gamelist_path(path: Path, base: Path) -> str:
    """`./relativo` se está abaixo da pasta do gamelist; senão o caminho completo."""
    try:
        return f"./{path.relative_to(base)}"
    except ValueError:
        return str(path)
