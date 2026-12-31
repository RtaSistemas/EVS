"""
Step 2 — Organização de ROMs com IGIR.

O igir reconhece as ROMs pelo conteúdo e copia. O que vai ou não vai é decidido aqui
(core.romset, D30), e tudo que fica de fora sai no log e no relatório, com o motivo.
Simular e auditar rodam o `igir report`, que só lê.
"""

from __future__ import annotations

import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core import limits, romset
from emupipeline.core.dat_parser import DatParseError
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.tools.locate import binary_path

if TYPE_CHECKING:
    from emupipeline.core.romset import Game, ReportRow

_NAMES = 15  # nomes citados no log por motivo (o relatório tem todos)


@register
class RomManager(WholeRunStep):
    meta = StepMeta(
        id="rom_manager",
        menu_number=2,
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
        "skipped_not_in_dat": "fora do DAT",
        "skipped_duplicate": "repetidas",
    }
    default_skip_hints = {
        "skipped_clone": "para copiar todos: roms.exclude_clones=false",
        "skipped_blacklist": "a lista fica em roms.blacklist",
        "skipped_mismatch": "o nome está no DAT, mas a versão é outra ou falta arquivo no zip",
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
            with tempfile.TemporaryDirectory(prefix="emupipeline-igir-") as tmp:
                self._organize(games, Path(tmp))
        else:
            self.logger.error("Nenhum jogo nos DATs (paths.output_dats ou paths.dat_file).")
            self.update_stat("error")
        self._finish_step_metrics()

    # ── o que vai ──────────────────────────────────────────────────────────

    def _games(self) -> list[Game]:
        """Jogos dos DATs do step 1; sem eles, do DAT mestre."""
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
        if result is not None:
            self._tell(result, games, by_name, replaced)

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
        self.logger.info("IGIR: copiando…" if copy else "IGIR: lendo a pasta de ROMs…")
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
        left = {f: status for f, status in left.items() if f not in used}
        barred = self._blacklisted_names(games) if left else set()

        self.begin_files(len(going) + len(left))
        self._files_started = self._began  # o tempo é o do igir, não o de contar
        for row, game in going:
            self.record_file(row.files[0], self._going_status(row, game), detail=game.name)
        names: dict[str, list[str]] = {}
        for path in sorted(left):
            status, detail = "skipped_not_in_dat", ""
            if path in replaced:
                status, detail = "skipped_clone", replaced[path]
            elif left[path] == "DUPLICATE":
                status = "skipped_duplicate"
            elif path.stem in barred:
                status = "skipped_blacklist"
            elif path.stem in by_name:
                status = "skipped_mismatch"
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
        """Jogos barrados pela blacklist: o step 1 já os tirou dos DATs; o mestre os tem."""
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
