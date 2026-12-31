"""Step 9 — Geração de gamelist.xml para EmulationStation.

- `<path>` e `<image>` são relativos à pasta das ROMs (`./sf2.zip`): todo EmulationStation
  resolve "./" pela pasta do sistema, onde quer que o gamelist esteja (o ES-DE o lê de
  ~/ES-DE/gamelists/<sistema>/ e ignora o que está na pasta das ROMs). Fora dela, o
  caminho completo.
- A imagem de cada jogo é procurada onde o step 5 a coloca (`step_organize.ImageLayout`):
  com o nome da ROM, depois com o do parent; em qualquer extensão de imagem.
- O ES-DE grava `<alternativeEmulator>` fora do `<gameList>`: o arquivo não tem uma raiz
  só. É lido e gravado assim (`_read_gamelist`).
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
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import atomic_write
from emupipeline.steps.step_organize import ImageLayout

if TYPE_CHECKING:
    from emupipeline.core.dat_manager import DatMaster

# Extensões procuradas, nesta ordem (o WebP do step 6 primeiro).
_IMAGE_EXTS = (".webp", ".png", ".jpg", ".jpeg", ".gif")


_OUR_DESC = "Driver: "  # começo da descrição que este step gera (não é texto do usuário)

_NAMES = 15  # nomes citados no aviso


@register
class MetadataGenerator(WholeRunStep):
    meta = StepMeta(
        id="generate_metadata",
        menu_number=9,
        label="Gerar gamelist.xml",
        group="Vídeo & Metadados",
        description="Gera gamelist.xml com metadados para EmulationStation.",
        requires_dat=True,
        pipeline_order=90,
        destructive=True,
        needs=("paths.dat_file",),
    )

    def __init__(
        self,
        dat: DatMaster | None = None,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("MetadataGenerator", mode=mode, audit=audit)
        self._dat = dat

    def _warn_unknown(self, unknown: list[str]) -> None:
        """Diz o que não entrou no gamelist: outros formatos e zips fora do DAT."""
        self._log_notes()
        if unknown:
            more = f" e mais {len(unknown) - _NAMES}" if len(unknown) > _NAMES else ""
            self.logger.warning(
                f"{len(unknown)} zip(s) fora do DAT não entram no gamelist.xml: "
                f"{', '.join(unknown[:_NAMES])}{more}"
            )

    def run(self, dat: DatMaster | None = None, **kwargs: Any) -> None:  # noqa: C901, PLR0915 — função longa já existente; dividir pede testes por ramo (pendente)
        if not self._resolve_dat(dat):
            return

        roms_dir = Path(str(self.config.get("paths", "output_roms")))
        xml_out = Path(str(self.config.get("paths", "output_xml")))
        catver_raw = self.config.get("paths", "catver_ini")
        layout = ImageLayout(self.config)

        genres = self._genres(Path(str(catver_raw)) if catver_raw else None)

        root = ET.Element("gameList")
        count = 0
        # <path> como versões antigas gravavam (relativo a outra pasta, ou completo) → o novo.
        legacy: dict[str, str] = {}

        unknown: list[str] = []
        for rom_path in self.scan(roms_dir, extensions={".zip"}):
            rom_name = rom_path.stem.lower()
            game = self.dat.get_game(rom_name)
            if game is None:
                unknown.append(rom_path.name)
                continue

            img_path = _find_image(layout.stem(game, own_name=True))
            img_path = img_path or _find_image(layout.stem(game))

            game_el = ET.SubElement(root, "game")
            entry = _gamelist_path(rom_path, roms_dir)
            for old_base in (roms_dir.parent, xml_out.parent):
                legacy[_gamelist_path(rom_path, old_base)] = entry
            legacy[str(rom_path)] = entry
            ET.SubElement(game_el, "path").text = entry
            ET.SubElement(game_el, "name").text = game.description
            ET.SubElement(game_el, "desc").text = f"{_OUR_DESC}{game.driver}"
            ET.SubElement(game_el, "genre").text = genres.get(rom_name, "")
            if img_path:
                ET.SubElement(game_el, "image").text = _gamelist_path(img_path, roms_dir)
            count += 1

        self._warn_unknown(unknown)

        if self._mode == ExecutionMode.AUDIT:
            if not self._require_audit():
                return
            self.audit.record(
                step=self.name,
                action="create_gamelist_xml",
                source=str(roms_dir),
                dest=str(xml_out),
                reason=f"{count} jogos",
            )
            return

        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.info(f"[DRY] Geraria gamelist.xml com {count} entradas em {xml_out}")
            return

        # NORMAL
        outside: list[ET.Element] = []
        if xml_out.exists():
            try:
                old_root, outside = _read_gamelist(xml_out.read_bytes())
            except (ET.ParseError, OSError) as exc:
                self.update_stat("error")
                self.logger.error(
                    f"{xml_out} não é um gamelist que dá para ler ({exc}). Não mexi nele: pode "
                    "ter os seus favoritos. Conserte o arquivo, ou tire-o da pasta, e rode de novo."
                )
                return
            self._merge_existing(root, old_root, (roms_dir, xml_out.parent), legacy)
        data = _gamelist_bytes([*outside, root])
        self.update_stat("entries", count)
        if xml_out.is_file() and xml_out.read_bytes() == data:
            # Nada mudou: não regrava nem guarda outra cópia igual nos originais.
            self.logger.info(f"gamelist.xml já atualizado: {count} jogos ({xml_out})")
            return
        with atomic_write(
            xml_out,
            discard_existing=lambda old: self.discard(old, reason="gamelist.xml gerado de novo"),
        ) as tmp:
            tmp.write_bytes(data)
        self.logger.info(f"gamelist.xml gerado: {count} jogos → {xml_out}")

    def _merge_existing(
        self,
        root: ET.Element,
        old_root: ET.Element,
        bases: tuple[Path, ...],
        legacy: dict[str, str],
    ) -> None:
        """
        Traz do gamelist anterior o que o usuário (ou o ES-DE) gravou nele.

        `legacy`: <path> antigo → novo; o jogo gravado com o caminho antigo é o mesmo jogo.
        `bases`: pastas a que um "./" gravado pode se referir (a das ROMs primeiro).
        """
        generated = {_entry_path(g): g for g in root.findall("game")}
        kept = 0
        for old in old_root:
            key = _entry_path(old)
            new = generated.get(legacy.get(key, key)) if old.tag == "game" else None
            if new is None:
                root.append(old)  # jogo (ou elemento) que este step não gera
                continue
            if _keep_user_fields(new, old, bases):
                kept += 1
        if kept:
            self.update_stat("kept_texts", kept)
            self.logger.info(
                f"{kept} jogo(s) com o nome, a descrição, o gênero ou a imagem que já estavam no "
                "gamelist.xml (diferentes dos do DAT). Para usar os do DAT, apague o campo."
            )

    def _genres(self, catver: Path | None) -> dict[str, str]:
        """Gêneros do catver.ini; configurado mas inútil, avisa (os gêneros sairiam vazios)."""
        if catver is None:
            return {}
        if not catver.is_file():
            self.logger.warning(f"catver.ini não existe: {catver}. Os jogos ficam sem gênero.")
            return {}
        genres = self._load_catver(catver)
        if not genres:
            self.logger.warning(
                f"{catver}: nenhum gênero na seção [Category]. Os jogos ficam sem gênero."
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
            raise ET.ParseError("não tem <gameList>") from None
        return root, []
    body = re.sub(r"^\s*<\?xml.*?\?>", "", text, count=1, flags=re.DOTALL)
    doc = ET.fromstring(f"<doc>{body}</doc>")  # noqa: S314 — arquivo local do usuário; o expat não resolve entidades externas (Python >= 3.7.1)
    games = doc.find("gameList")
    if games is None:
        raise ET.ParseError("não tem <gameList>")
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
