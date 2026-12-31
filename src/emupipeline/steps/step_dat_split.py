"""
Step 1 — Split DAT por driver.

Divide o DAT Mestre em arquivos por driver (cps1, neogeo…)
aplicando a blacklist. A BIOS fica sempre; os clones, quem escolhe é o step 2 (D30).

Mudanças v5:
  - @register + StepMeta (autodiscovery)
  - StagingTransaction: output limpo e atômico
  - A pasta fica só com os DATs desta execução: o que sobrou de uma anterior (driver
    sem jogos, DATs por driver depois de desligar split_by_driver, BIOS desligado)
    vai para a pasta de originais — o step 2 passa todos os *.dat ao igir. Só sai o
    que o step gerou antes (manifesto `.emupipeline-dat-split.json` na pasta); sem
    manifesto nada sai, e o DAT mestre (paths.dat_file) nunca sai.
  - ExecutionMode: suporte a dry_run e audit
  - Herda BaseProcessor (arquitetura consistente)
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from emupipeline.core.dat_manager import resolve_driver
from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.romset import blacklisted, read_games, write_dat
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import StagingTransaction, atomic_write

# Nomes que o step gravou na última execução: só esses podem sair da pasta depois.
MANIFEST_NAME = ".emupipeline-dat-split.json"


@register
class DatSplitter(WholeRunStep):
    meta = StepMeta(
        id="dat_split",
        menu_number=1,
        label="Dividir o DAT por sistema",
        group="ROMs & DATs",
        description="Divide o DAT Mestre em arquivos por driver com blacklist.",
        pipeline_order=10,
        destructive=True,
        needs=("paths.dat_file",),
    )
    default_stat_labels = {"stale_dats_removed": "DATs de execuções anteriores guardados"}

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("DatSplitter", mode=mode, audit=audit)

    def run(self, **kwargs: Any) -> None:  # noqa: C901, PLR0912, PLR0915 — função longa já existente; dividir pede testes por ramo (pendente)
        self._start_step_metrics()
        dat_path = self.config.get("paths", "dat_file")
        out_dir = self.config.get("paths", "output_dats")
        roms_cfg = self.config.get("roms")

        if not Path(dat_path).exists():
            self.logger.error(f"DAT não encontrado: {dat_path}")
            return

        blacklist = getattr(roms_cfg, "blacklist", [])
        exclude_clones = getattr(roms_cfg, "exclude_clones", True)
        split = getattr(roms_cfg, "split_by_driver", True)
        gen_bios = getattr(roms_cfg, "generate_bios_file", False)
        combined_name = getattr(roms_cfg, "combined_filename", "FBNeo_Optimized.dat")
        bios_name = getattr(roms_cfg, "bios_filename", "00_BIOS_Global.dat")

        self.logger.info(f"Lendo DAT: {Path(dat_path).name}")
        try:
            machines_in, header_el = read_games(Path(dat_path))
        except ET.ParseError as exc:
            self.logger.error(f"Erro de parse: {exc}")
            return

        groups: dict[str, list[ET.Element]] = {}
        bios_list: list[ET.Element] = []
        total = len(machines_in)
        clones = 0

        for game in machines_in:
            # A BIOS vai sempre: sem ela os jogos do sistema não abrem (D30).
            if game.is_bios and gen_bios:
                bios_list.append(game.element)
                continue
            if blacklisted(game, blacklist):
                self.update_stat("blacklisted")
                continue
            clones += bool(game.parent)
            driver = resolve_driver(game.element.get("sourcefile", ""))
            groups.setdefault(driver, []).append(game.element)

        barred = self.get_stats().get("blacklisted", 0)
        self.logger.info(f"Total: {total} | Mantidos: {total - barred} | Excluídos: {barred}")
        if barred:
            self.logger.info(f"  → {barred} com palavra de roms.blacklist no título")
        if exclude_clones and clones:
            self.logger.info(
                f"  → {clones} clones continuam no DAT: o step 2 deixa de fora os de jogos "
                "que você tem (roms.exclude_clones)"
            )

        if self._mode == ExecutionMode.AUDIT:
            if not self._require_audit():
                return
            records = (
                groups.items()
                if split
                else [("combined", [m for ms in groups.values() for m in ms])]
            )
            for driver, machines in records:
                fname = f"{driver}.dat" if split else combined_name
                self.audit.record(
                    step=self.name,
                    action="create_dat",
                    source=str(dat_path),
                    dest=str(Path(out_dir) / fname),
                    reason=f"{len(machines)} jogos",
                )
            return

        if self._mode == ExecutionMode.DRY_RUN:
            self.logger.info(f"[DRY] Geraria {len(groups)} DATs em {out_dir}")
            return

        # Escrita atômica via StagingTransaction
        previous = self._read_manifest(Path(out_dir))
        written: set[str] = set()

        # Um DAT diferente com o mesmo nome (talvez do usuário) vai para os originais.
        def keep(old: Path) -> None:
            if old.name != MANIFEST_NAME:
                self.discard(old, reason="DAT gerado de novo")

        with StagingTransaction(Path(out_dir), discard_existing=keep) as txn:
            if split:
                for driver, machines in groups.items():
                    fname = f"{driver}.dat"
                    dest = txn.stage_path(fname)
                    write_dat(dest, machines, header_el)
                    written.add(fname)
                    self.update_stat("dats_created")
            else:
                all_machines = [m for ms in groups.values() for m in ms]
                dest = txn.stage_path(combined_name)
                write_dat(dest, all_machines, header_el)
                written.add(combined_name)
                self.update_stat("dats_created")

            if gen_bios and bios_list:
                dest = txn.stage_path(bios_name)
                write_dat(dest, bios_list, header_el)
                written.add(bios_name)
                self.update_stat("dats_created")

            # Até os antigos saírem, eles continuam sendo nossos (queda no meio).
            txn.stage_path(MANIFEST_NAME).write_text(
                self._manifest_text(written | previous), encoding="utf-8"
            )
            txn.commit()

        # O que esta execução não gerou não pode chegar ao igir (step 2). Só sai o que o
        # step gerou antes: um DAT do usuário na pasta, e o DAT mestre, ficam.
        master = Path(dat_path).resolve()
        for name in sorted(previous - written):
            stale = Path(out_dir) / name
            if stale.is_file() and stale.resolve() != master:
                self.discard(stale, reason="não faz parte da divisão desta execução")
                self.update_stat("stale_dats_removed")
        self._write_manifest(Path(out_dir), written)

        self.logger.info(f"DATs gerados em: {out_dir}")
        self._finish_step_metrics()

    @staticmethod
    def _manifest_text(names: set[str]) -> str:
        """Conteúdo do manifesto: os nomes de DAT que o step gravou."""
        return json.dumps({"written": sorted(names)}, ensure_ascii=True, indent=1) + "\n"

    @staticmethod
    def _read_manifest(out_dir: Path) -> set[str]:
        """Nomes do manifesto anterior; sem manifesto (ou ilegível), nenhum."""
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
        """Regrava o manifesto com os nomes desta execução (arquivo do próprio step)."""
        with atomic_write(out_dir / MANIFEST_NAME) as tmp:
            tmp.write_text(self._manifest_text(names), encoding="utf-8")
