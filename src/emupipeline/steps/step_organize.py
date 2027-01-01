"""
Step organize_images — Organização de imagens por fuzzy match contra o DAT.

Responsabilidade: associar imagens de nomes variados aos ROMs correspondentes,
criando symlinks relativos ou cópias na pasta de saída organizada.

Três fases (EVS-WO-001, T4 / decisão D3):

1. **Planejar**: casa cada imagem com o DAT (sem escrever nada).
2. **Decidir**: por jogo fica um candidato (sf2.png e sf2.webp são o mesmo destino) — a imagem do próprio jogo vence
   qualquer imagem de um clone levada ao parent (o clone só fica sem imagem
   própria); depois o nome da ROM vence o título exato, que vence o aproximado
   (fuzzy); entre aproximados vence a maior nota. No empate, a região que vem antes em
   `roms.filter_regions`; depois, o caminho de origem. O resultado não depende da ordem das
   threads (antes, duas imagens para o mesmo destino corriam uma contra a outra).
3. **Colocar**: um escritor por destino; cria a cópia/link num temporário e
   troca por rename. O que estava lá vai para a pasta de originais.

Contra execuções anteriores vale o registro `.emupipeline-placements.json` de
cada pasta de saída, com a mesma ordem: só um match estritamente melhor
substitui o colocado (a imagem do próprio jogo substitui a de um clone; um
aproximado só substitui outro de nota menor); nada substitui um
arquivo que o registro não conhece (este só com `images.overwrite: true` e
match exato, como antes).

O registro guarda também o SHA-256 da origem: a mesma imagem, sem mudança, não é
colocada de novo, mesmo que o step convert_webp já a tenha convertido (sf2.png → sf2.webp);
a imagem trocada na caixa de entrada substitui a anterior.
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

# Resultado de _place → estatística do step
_STAT = {"copied": "matched", "linked": "matched", "no_match": "unmatched"}


# Os códigos de roms.filter_regions como aparecem nos nomes (No-Intro, FBNeo).
_REGION_WORDS = {
    "USA": r"\bUSA?\b", "EUR": r"\bEuro(pe)?\b", "JPN": r"\bJapan\b", "BRA": r"\bBrazil\b",
}  # fmt: skip

# Qualidade do tipo de match: menor = melhor. O nome da ROM é o mais forte; o título
# limpo pode coincidir entre jogos; o aproximado é o mais fraco.
_KIND_ORDER = {"exact_rom": 0, "exact_title": 1, "fuzzy": 2}


def _quality(match_type: str, score: float, clone: bool) -> tuple[bool, bool, int, float]:
    """Chave de qualidade (menor = melhor): exato vence aproximado, sempre; depois a
    imagem do próprio jogo antes de uma de um clone levada ao parent; depois o tipo
    do match e a maior nota.

    A imagem de um clone só fica quando não há nenhuma do próprio jogo do mesmo grau
    (exata ou aproximada). Tipo desconhecido conta como o mais fraco.
    """
    kind = _KIND_ORDER.get(match_type, len(_KIND_ORDER))
    return (kind >= _KIND_ORDER["fuzzy"], clone, kind, -score)


@dataclass(frozen=True)
class _Candidate:
    """Uma imagem casada com um destino."""

    source: Path
    dest: Path
    match_type: str  # exact_rom | exact_title | fuzzy
    score: float
    rom_name: str
    clone: bool = False  # casou com um clone, levado ao nome do parent
    game: str = ""  # o jogo do DAT com que casou
    region: int = 0  # posição da região do nome em roms.filter_regions (menor = melhor)

    @property
    def exact(self) -> bool:
        return self.match_type != "fuzzy"

    @property
    def spot(self) -> Path:
        """O destino sem a extensão: um jogo tem uma imagem só."""
        return self.dest.with_name(self.dest.name.removesuffix(self.dest.suffix))

    def quality(self) -> tuple[bool, bool, int, float]:
        """Chave de qualidade deste candidato (menor = melhor)."""
        return _quality(self.match_type, self.score, self.clone)

    def beats(self, rec: dict[str, Any], rec_clone: bool | None) -> bool:
        """True se este candidato deve substituir a colocação registrada em `rec`.

        Só um match estritamente melhor substitui: nunca oscila entre execuções.
        `rec_clone` None (não se sabe se a colocada era de um clone): a imagem do
        próprio jogo vence; a de um clone compara como se a colocada fosse própria.
        """
        if rec_clone is None:
            rec_clone = not self.clone
        return self.quality() < _quality(
            str(rec.get("match_type")), float(rec.get("score", 0.0)), rec_clone
        )

    def rank(self) -> tuple[bool, bool, int, float, int, str]:
        """Menor = melhor: a qualidade; no empate, a região e o caminho (determinístico)."""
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
        # place: coloca também os aproximados; report_only: só relata os aproximados.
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

    def run(self, dat: DatMaster | None = None, **kwargs: Any) -> None:  # noqa: C901 — função longa já existente; dividir pede testes por ramo (pendente)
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
        )  # lê antes das threads
        files = self.scan(src_dir, extensions=self._valid_exts)
        if not files:
            self.logger.warning("There are no files to process.")
            return

        # 1) Planejar (só leitura)
        with ThreadPoolExecutor(max_workers=self.threads) as pool:
            plans = list(pool.map(lambda f: (f, self._plan(f, out_dir)), files))

        # 2) Decidir: um candidato por destino. O que só será relatado não disputa:
        # cada aproximado em report_only é relatado e não tira a vez de quem coloca.
        best: dict[Path, _Candidate] = {}
        for _, plan in plans:
            if isinstance(plan, _Candidate) and not self._report_only(plan):
                current = best.get(plan.spot)
                if current is None or plan.rank() < current.rank():
                    best[plan.spot] = plan
        close = [f"{c.source.name} → {c.rom_name}" for c in best.values() if not c.exact]
        self._note_names("Found by a similar name, examine them", close)
        self._note_names("Not complete pictures", sorted(self._bad))

        # 3) Colocar (um escritor por destino)
        self._start_step_metrics(len(files))
        tracker = self.begin_files(len(files))
        for f, plan in plans:
            if tracker.tripped is not None or self.cancelled:
                break  # disjuntor (WO-001 T8) ou Cancelar no painel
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
        es-de: cada clone que está na pasta das ROMs recebe a imagem dele ou a da família,
        e uma ROM repetida em outra subpasta recebe a mesma.

        O ES-DE procura a imagem pelo nome da ROM: com sf2ce.zip, a sf2.png não aparece.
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
        As ROMs que não usam a imagem principal do jogo: clones, e a mesma ROM noutra pasta.

        parent → {caminho da imagem, sem extensão: nome da ROM}.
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
        Casa uma imagem e a coloca em out_dir (as três fases para um arquivo só).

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

    # ── fase 1: planejar ───────────────────────────────────────────────────

    def _plan(self, file_path: Path, out_dir: Path) -> _Candidate | str:
        """Candidato para a imagem, ou o motivo de não haver um."""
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
        """O status de uma imagem que não serve (estragada, de outro tipo), ou None."""
        if problem := quick_problem(picture):
            self._bad.append(f"{picture.name} ({problem})")
            return "skipped_bad_picture"
        kind = picture_name(picture.stem)[1]
        return "skipped_other_kind" if kind and self._kind and kind != self._kind else None

    def _region(self, picture: Path) -> int:
        """Posição da região entre parênteses no nome (sem região conhecida: a última)."""
        tags = " ".join(re.findall(r"\(.*?\)", picture.stem))
        found = (i for i, region in enumerate(self._regions) if region.search(tags))
        return next(found, len(self._regions))

    # ── fase 3: colocar ────────────────────────────────────────────────────

    def _place(self, c: _Candidate) -> str:
        there = self._there(c)
        rec = self._placement(c)
        # Com registro, vale mesmo sem o arquivo: o step convert_webp pode tê-lo convertido.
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
                reason=f"match={c.match_type} nota={c.score:.2f} game={c.rom_name}",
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
        except Exception as exc:  # noqa: BLE001 — erro de um item vira estado 'error'; nunca derruba o lote
            if tmp.exists() or tmp.is_symlink():
                tmp.unlink()
            self.logger.error(f"Error in {c.source.name}: {exc}")
            return "error"
        self._remember(c, file_sha256(c.source))
        return result

    def _report_only(self, c: _Candidate) -> bool:
        """True se o candidato só é relatado (aproximado com fuzzy_action report_only)."""
        return not c.exact and self._fuzzy_action == "report_only"

    def _refuse_replace(
        self, c: _Candidate, rec: dict[str, Any] | None, existing: bool
    ) -> str | None:
        """Motivo para não substituir o destino (ou o que foi colocado lá), ou None."""
        if rec is None:  # arquivo que o registro não conhece
            if not self._overwrite:
                return "skipped_exists"
            return None if c.exact else "skipped_untracked"
        if rec.get("source") == str(c.source) and rec.get("match_type") == c.match_type:
            # A mesma origem: só volta se o conteúdo mudou.
            return "skipped_exists" if self._unchanged(c, rec, existing) else None
        if c.beats(rec, self._recorded_clone(c, rec)):
            return None
        return "skipped_better_match"

    def _recorded_clone(self, c: _Candidate, rec: dict[str, Any]) -> bool | None:
        """A colocação registrada era de um clone? None se não dá para saber.

        A versão anterior não gravava `clone`: o DAT responde pela origem registrada,
        se ela ainda casa com um jogo que vai para este mesmo destino.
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
        """A origem tem o conteúdo que foi colocado da última vez?"""
        digest = file_sha256(c.source)
        if "sha256" in rec:
            return bool(rec["sha256"] == digest)
        # Registro antigo, sem o hash: compara com o arquivo colocado (e guarda o hash).
        # Se ele já virou outro formato (sf2.png → sf2.webp, talvez ampliado e com
        # preset), não há o que comparar: conta como o mesmo — colocar o PNG de novo
        # faria o step convert_webp trocar o WebP pronto por uma conversão do original.
        if existing:
            if file_sha256(c.dest) != digest:
                return False
        elif not any(c.dest.with_suffix(ext).is_file() for ext in _PLACED_IMAGE_EXTS):
            return False
        if self._mode == ExecutionMode.NORMAL:
            self._remember(c, digest)
        return True

    # ── registro de colocações (.emupipeline-placements.json) ──────────────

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
        """As imagens que o jogo já tem no destino, em qualquer formato."""
        names = dict.fromkeys((c.dest.suffix, *_PLACED_IMAGE_EXTS))
        found = (c.spot.with_name(f"{c.spot.name}{ext}") for ext in names)
        return [p for p in found if p.exists() or p.is_symlink()]

    def _placement(self, c: _Candidate) -> dict[str, Any] | None:
        """O que foi colocado para este jogo (o mesmo nome primeiro; senão, outro formato)."""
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
                    # ASCII: nome que não é UTF-8 (surrogate \udce3 de um HD antigo) vira
                    # escape e volta igual; com ensure_ascii=False a gravação levantava.
                    tmp.write_text(json.dumps(payload, ensure_ascii=True, indent=1), "ascii")

    def _save_unmatched_report(self) -> None:
        if not self._unmatched or self._mode != ExecutionMode.NORMAL:
            return
        reports_dir = self.config.get("paths", "output_reports")
        if reports_dir:
            Path(reports_dir).mkdir(parents=True, exist_ok=True)
            report = Path(reports_dir) / "unmatched_images.txt"
            # Nome que não é UTF-8: os bytes originais (não derruba o relatório).
            report.write_text(
                "\n".join(sorted(self._unmatched)), encoding="utf-8", errors="surrogateescape"
            )
            self.logger.info(f"Pictures without a match: {len(self._unmatched)} → {report}")


# Formatos em que uma imagem colocada pode estar depois dos outros steps (WebP do step convert_webp).
_PLACED_IMAGE_EXTS = (".webp", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".avif")


# ROM de um jogo de DAT de arcade (o CHD fica numa pasta à parte, com outro nome).
_ROM_EXTS = frozenset({".zip", ".7z"})


def image_stem(
    images_dir: Path, game: GameInfo, organization_mode: str, *, own_name: bool = False
) -> Path | None:
    """
    Caminho (sem extensão) da imagem de um jogo em `images_dir`, como o step organize_images coloca.

    Clones usam o nome do parent (uma imagem por jogo), a não ser com `own_name`; com
    `subfolders`, a pasta é o driver. None se o DAT der um nome que sairia da pasta (o
    step generate_metadata usa o mesmo).
    """
    rom_name = game.parent if game.parent and not own_name else game.name
    subfolder = organization_mode == "subfolders"
    # Nome e pasta vêm do DAT (baixado da internet): nada de "/", "\\" ou "..".
    if not _safe_part(rom_name) or (subfolder and not _safe_part(game.driver)):
        return None
    return (images_dir / game.driver if subfolder else images_dir) / rom_name


class ImageLayout:
    """
    Onde fica a imagem de cada jogo, pelo config (steps organize_images e generate_metadata).

    `es-de`: `<imagens>/<sistema>/<tipo>/`, com a mesma subpasta da ROM. O ES-DE ignora o
    `<image>` do gamelist e procura a imagem pelo caminho da ROM; por isso um clone que
    está na biblioteca precisa de uma imagem com o nome dele. Se a ROM já está na
    biblioteca, vale o lugar dela (subpasta feita à mão, KOF97.zip); senão, o do config.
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
        """es-de: nome da ROM em minúsculas → onde ela está, sem extensão (a mais rasa primeiro)."""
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
        """Caminho sem extensão (None: nome que sairia da pasta)."""
        name = game.parent if game.parent and not own_name else game.name
        if name in self.library:
            return self.folder / self.library[name][0]
        return image_stem(self.folder, game, self._mode, own_name=own_name)


def _safe_part(name: str) -> bool:
    """Um nome que vira um único componente de caminho, dentro da pasta de saída."""
    return bool(name) and name not in {".", ".."} and not any(c in name for c in "/\\\x00")
