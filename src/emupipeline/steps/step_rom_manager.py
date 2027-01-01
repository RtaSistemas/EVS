"""
Step rom_manager — Organização de ROMs com IGIR.

O igir reconhece as ROMs pelo conteúdo e copia. O que vai ou não vai é decidido aqui
(core.romset, D30), e tudo que fica de fora sai no log e no relatório, com o motivo.
Simular e auditar rodam o `igir report`, que só lê.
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

_NAMES = 15  # nomes citados no log por motivo (o relatório tem todos)
_MANY = 100  # com menos zips que isto, conferir é rápido e o andamento só polui o log
_PIECE = re.compile(r"(.+)\.zip\.([a-z0-9]{5,8})")
_SLOW = 3000  # a partir daqui o igir leva minutos, calado: o log avisa


def _not_utf8(path: Path) -> bool:
    """O Python guarda os bytes que não são UTF-8 como surrogates."""
    return any("\udc80" <= c <= "\udcff" for c in str(path))


def _names(paths: list[Path]) -> str:
    more = f" e mais {len(paths) - _NAMES}" if len(paths) > _NAMES else ""
    return ", ".join(p.name for p in paths[:_NAMES]) + more


@register
class RomManager(WholeRunStep):
    meta = StepMeta(
        id="rom_manager",
        label="Organizar ROMs (IGIR)",
        group="ROMs & DATs",
        description="Usa IGIR para organizar, verificar e renomear ROMs.",
        pipeline_order=20,
        destructive=True,
        needs=("paths.input_roms", "paths.dat_file"),
    )
    default_stat_labels = {
        "in_library": "na pasta de saída",
        "skipped_clone": "clones de jogos que já vão",
        "skipped_blacklist": "com palavra proibida",
        "skipped_mismatch": "com conteúdo diferente do DAT",
        "skipped_no_disk": "sem o disco (CHD)",
        "skipped_corrupt": "estragadas",
        "skipped_name": "com nome que o igir não abre",
        "replaced": "trocadas na saída",
        "skipped_not_in_dat": "fora do DAT",
        "skipped_duplicate": "repetidas",
    }
    default_skip_hints = {
        "skipped_clone": "para copiar todos: roms.exclude_clones=false",
        "skipped_blacklist": "a lista fica em roms.blacklist",
        "skipped_mismatch": "a versão é outra, falta arquivo no zip ou os nomes dentro dele mudaram",
        "skipped_no_disk": "o zip está certo, mas o jogo precisa do CHD: ponha em <jogo>/<disco>.chd",
        "skipped_name": "o acento está num formato antigo (latin-1): renomeie o arquivo",
        "skipped_corrupt": "o zip não abre inteiro: baixe de novo",
        "skipped_not_in_dat": "o igir só copia o que o DAT tem (homebrew e hack: copie à mão)",
        "skipped_duplicate": "o mesmo jogo já foi achado em outro arquivo",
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
        self._found = 0  # zips na entrada
        self._odd_names: list[Path] = []  # nome em latin-1: o igir não consegue abrir
        self._bad: dict[Path, str] = {}  # arquivos da entrada que não abrem inteiros

    def run(self, **kwargs: Any) -> None:
        self._start_step_metrics()
        self._began = time.monotonic()
        if not self._roms.enable_igir:
            self.logger.info("IGIR desabilitado no config (roms.enable_igir=false). Pulando.")
            return
        igir = binary_path("igir")
        if igir is None:
            self.logger.error("igir não encontrado. Instale com: emupipeline tools install igir")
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
            self.logger.error("Nenhum jogo nos DATs (paths.output_dats ou paths.dat_file).")
            self.update_stat("error")
        self._finish_step_metrics()

    # ── o que vai ──────────────────────────────────────────────────────────

    def _games(self) -> list[Game]:
        """Jogos dos DATs do step dat_split; sem eles, do DAT mestre."""
        folder = Path(self.config.get("paths", "output_dats"))
        paths = sorted(folder.glob("*.dat")) or [Path(self.config.get("paths", "dat_file"))]
        games: list[Game] = []
        for path in paths:
            try:
                games += romset.read_games(path)[0]
            except (OSError, DatParseError) as exc:
                self.logger.error(f"DAT ilegível: {path}: {exc}")
        return games

    def _organize(self, games: list[Game], tmp: Path) -> None:
        by_name = {g.name: g for g in reversed(games)}
        wanted = [g for g in games if not romset.blacklisted(g, self._roms.blacklist)]
        one_per_family = self._roms.exclude_clones and any(g.parent for g in wanted)
        replaced: dict[Path, str] = {}
        if one_per_family:
            # Primeiro só lê: quais o usuário tem, para nunca trocar um clone por nada.
            plan = self._run_igir(wanted, by_name, tmp / "plano", alone=True, copy=False)
            if plan is None:
                return
            owned = {g: row for row, g in plan if g is not None and row.complete}
            regions = self._roms.filter_regions.split(",")
            wanted, instead = romset.choose_one_per_family(wanted, owned.keys(), regions)
            replaced = {
                f: f"{g.name}: vai {instead[g].name}"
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
            result = self._replace(wrong, wanted, by_name, tmp / "troca", alone=one_per_family)
            if result is None:
                return
        elif wrong:
            self.logger.info(f"Seriam trocadas na saída (conteúdo errado): {_names(wrong)}")
        self._tell(result, games, by_name, replaced)

    # ── o conteúdo confere? ────────────────────────────────────────────────

    def _check_input(self) -> None:
        """Lê os zips da entrada: os estragados não entram (o igir os copiaria como bons)."""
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
                f"{len(found) - len(files)} arquivo(s) .7z não conferidos por dentro. "
                "Para conferir: emupipeline tools install 7zip"
            )
        self._bad = self._problems(files)

    def _problems(self, files: list[Path]) -> dict[Path, str]:
        """Os que não abrem inteiros, com o andamento a cada 10%."""
        shown = 0

        def tell(done: int, total: int) -> None:
            nonlocal shown
            if total >= _MANY and done * 10 // total > shown:
                shown = done * 10 // total
                self.logger.info(f"Conferindo o conteúdo dos zips: {done} de {total}")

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
        """Zips da saída sem o que o jogo precisa, ou estragados: o igir não os troca."""
        out = Path(self.config.get("paths", "output_roms"))
        needs: dict[Path, set[str]] = {}
        for row, game in result:
            path = next((f for f in row.files if f.suffix.lower() == ".zip"), None)
            if game is None or not row.complete or path is None:
                continue
            if self._mode != ExecutionMode.NORMAL:  # o relatório ainda aponta para a entrada
                folder = out / row.dat if self._roms.organize_subfolders else out
                path = folder / f"{game.name}.zip"
            if path.is_file():
                split = self._roms.merge_mode == "split" and not self._roms.exclude_clones
                needs.setdefault(path, set()).update(romset.needed_crcs(game, by_name, split=split))
        wrong = {p for p, need in needs.items() if not need <= (archives.crcs(p) or frozenset())}
        return sorted(wrong | self._problems([p for p in needs if p not in wrong]).keys())

    def _clean_pieces(self, by_name: dict[str, Game]) -> None:
        """Tira os pedaços que o igir deixa quando é morto no meio (sf2.zip.1eu7o97)."""
        for path in list(self.walk(Path(self.config.get("paths", "output_roms")))):
            found = _PIECE.fullmatch(path.name)
            if not found or found[1] not in by_name:
                continue
            # Morto entre copiar e renomear: inteiro, igual ao zip final e com o sufixo sorteado.
            done = archives.crcs(path.with_name(f"{found[1]}.zip"))
            copied = any(c.isdigit() for c in found[2]) and archives.crcs(path) == done
            if copied or archives.problem(path):
                self.discard(path, reason="pedaço de uma cópia interrompida")
                self.logger.info(f"Pedaço de uma cópia interrompida, tirado da saída: {path.name}")

    def _tell_damaged(self, going: set[Path]) -> None:
        """Zips estragados na saída que esta execução não tinha com que trocar."""
        out = Path(self.config.get("paths", "output_roms"))
        if not out.is_dir():
            return
        others = [p for p in self.walk(out) if p.suffix.lower() == ".zip" and p not in going]
        damaged = sorted(self._problems(others))
        if damaged:
            self.logger.warning(
                f"Estragadas na saída, sem outra para pôr no lugar: {_names(damaged)}"
            )

    def _replace(
        self,
        wrong: list[Path],
        wanted: list[Game],
        by_name: dict[str, Game],
        work: Path,
        *,
        alone: bool,
    ) -> list[tuple[ReportRow, Game | None]] | None:
        """Guarda os errados nos originais e copia os certos no lugar."""
        for path in wrong:
            self.discard(path, reason="conteúdo diferente do DAT ou estragado")
        result = self._run_igir(wanted, by_name, work, alone=alone, copy=True)
        if result is None:
            return None
        still = self._wrong_outputs(result, by_name)
        if still:
            self.logger.error(f"A cópia não confere com o DAT: {_names(still)}")
            self.update_stat("error", len(still))
        self.update_stat("replaced", len(wrong) - len(still))
        self.logger.info(f"Trocadas na saída (o conteúdo não era o do DAT): {_names(wrong)}")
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
        """Roda o igir com estes jogos; devolve as linhas do relatório dele (None: falhou)."""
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
        # Pastas ocultas: os originais que outros steps guardaram não são da biblioteca.
        cmd += ["--input", source, "--input-exclude", f"{source}/**/.*/**"]
        cmd += ["--merge-roms", "nonmerged" if alone else self._roms.merge_mode]
        # Um arquivo a mais no zip (a BIOS, um leia-me) não é motivo para recusar o jogo.
        cmd += ["--allow-excess-sets", "--reader-threads", threads, "--writer-threads", threads]
        cmd += ["--report-output", str(report), *self._cache_options()]
        if copy:
            cmd += ["--output", str(self.config.get("paths", "output_roms"))]
            if subfolders:
                cmd.append("--dir-dat-name")
        slow = f" {self._found} zips: leva alguns minutos." if self._found >= _SLOW else ""
        self.logger.info(("IGIR: copiando…" if copy else "IGIR: lendo a pasta de ROMs…") + slow)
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
            self.logger.error(f"O igir não gravou o relatório que diz o que foi feito: {exc!r}")
            self.update_stat("error")
            return None
        return [(row, groups.get(row.dat, {}).get(row.game)) for row in rows]

    def _cache_options(self) -> list[str]:
        """O cache do igir fica com os do programa (ele o gravava na pasta atual)."""
        if self._mode != ExecutionMode.NORMAL:
            return ["--disable-cache"]
        folder = Path(self.config.base_dir) / ".cache"
        folder.mkdir(parents=True, exist_ok=True)
        return ["--cache-path", str(folder / "igir.cache")]

    # ── o que ficou de fora ────────────────────────────────────────────────

    def _tell(
        self,
        result: list[tuple[ReportRow, Game | None]],
        games: list[Game],
        by_name: dict[str, Game],
        replaced: dict[Path, str],
    ) -> None:
        """Registra cada jogo que vai e cada arquivo que ficou de fora, com o motivo."""
        going = [(row, g) for row, g in result if g is not None and row.complete]
        used = {f for row, _ in going for f in row.files}
        left = {f: row.status for row, _ in result if not row.complete for f in row.files}
        # O igir lê também a saída, e nela os originais guardados: só a entrada "fica de fora".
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
        self._files_started = self._began  # o tempo é o do igir, não o de contar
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
            more = f" e mais {len(files) - _NAMES}" if len(files) > _NAMES else ""
            self.notes.append(
                f"Ficaram de fora, {self.stat_label(status)}: {', '.join(files[:_NAMES])}{more}"
            )
        self.end_files()
        if not result or not (going or left):
            self.logger.warning(f"Nenhuma ROM em {self.config.get('paths', 'input_roms')}.")
        self._warn_missing_bios([g for _, g in going], by_name)
        self._warn_loose(going)
        if self._mode == ExecutionMode.NORMAL:
            self._tell_damaged(used)

    def _warn_loose(self, going: list[tuple[ReportRow, Game]]) -> None:
        """O emulador de arcade só abre a ROM dentro de um zip (um console abre a solta)."""
        loose = [
            g.name
            for row, g in going
            if g.element.get("sourcefile")
            and any(f.suffix.lower() not in {*archives.EXTENSIONS, ".chd"} for f in row.files)
        ]
        if loose:
            more = f" e mais {len(loose) - _NAMES}" if len(loose) > _NAMES else ""
            self.logger.warning(
                f"ROMs soltas, sem zip (o emulador de arcade não abre): "
                f"{', '.join(loose[:_NAMES])}{more}"
            )

    def _why_left(  # noqa: PLR0913 — tudo o que decide o motivo
        self,
        path: Path,
        igir_status: str,
        barred: set[str],
        by_name: dict[str, Game],
        going_crcs: set[str],
        dat_crcs: set[str],
    ) -> str:
        """Por que o arquivo ficou de fora (não é um clone trocado)."""
        inside = archives.crcs(path) or frozenset()
        known = {"CORRUPT": "skipped_corrupt", "ODD_NAME": "skipped_name"}
        if igir_status in known:
            return known[igir_status]
        if path.stem in barred:
            return "skipped_blacklist"
        # O igir chama de "sem uso" a cópia com outro nome: o conteúdo diz a verdade.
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
        """Jogos barrados pela blacklist: o step dat_split já os tirou dos DATs; o mestre os tem."""
        words = self._roms.blacklist
        if not words:
            return set()
        try:
            games = games + romset.read_games(Path(self.config.get("paths", "dat_file")))[0]
        except (OSError, DatParseError):
            self.logger.warning("DAT mestre ilegível: não sei quais ROMs a blacklist barrou.")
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
                f"Falta a BIOS {name}.zip na pasta de ROMs: {count} jogo(s) não abrem sem ela."
            )
