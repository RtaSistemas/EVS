"""Step 4 — Comparação de dois diretórios.
Herda BaseProcessor (arquitetura consistente).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.paths import ensure_within, resolve_user_path
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import is_foreign_directory, replace_directory


@register
class FolderComparator(WholeRunStep):
    meta = StepMeta(
        id="compare_folders",
        menu_number=4,
        label="Comparar duas pastas",
        group="ROMs & DATs",
        description="Lista arquivos comuns/exclusivos entre dois diretórios.",
        pipeline_order=999,
        destructive=True,
    )

    def __init__(
        self,
        mode: ExecutionMode = ExecutionMode.NORMAL,
        audit: AuditReport | None = None,
    ) -> None:
        super().__init__("FolderComparator", mode=mode, audit=audit)

    def run(self, dir_a: str = "", dir_b: str = "", **kwargs: Any) -> None:
        if not dir_a or not dir_b:
            cmp_cfg = self.config.get("compare")
            dir_a = dir_a or getattr(cmp_cfg, "source_a", "") or ""
            dir_b = dir_b or getattr(cmp_cfg, "source_b", "") or ""
        if not dir_a or not dir_b:
            self.logger.error(
                "Faltam as duas pastas a comparar: configure compare.source_a e "
                "compare.source_b (painel: Configurações; terminal: emupipeline config set "
                "compare.source_a=<pasta> compare.source_b=<pasta>)."
            )
            return

        pa, pb = Path(dir_a), Path(dir_b)
        if not pa.exists() or not pb.exists():
            self.logger.error("Um ou ambos os diretórios não existem.")
            return

        # Primeiro caminho de cada nome em A (a cópia dos em comum usa este; A é
        # percorrida uma vez só).
        first_in_a: dict[str, Path] = {}
        for p in self.walk(pa):
            first_in_a.setdefault(p.name, p)
        names_a = set(first_in_a)
        names_b = {p.name for p in self.walk(pb)}

        only_a = sorted(names_a - names_b)
        only_b = sorted(names_b - names_a)
        common = sorted(names_a & names_b)

        self.logger.info(f"Exclusivos em A : {len(only_a)}")
        self.logger.info(f"Exclusivos em B : {len(only_b)}")
        self.logger.info(f"Em comum        : {len(common)}")

        self.reset_stats()
        self.update_stat("only_a", len(only_a))
        self.update_stat("only_b", len(only_b))
        self.update_stat("common", len(common))

        cmp_cfg = self.config.get("compare")
        copy_com = getattr(cmp_cfg, "copy_common", False)
        out_raw = getattr(cmp_cfg, "output_dir", None)

        if copy_com and out_raw and common and self._mode != ExecutionMode.NORMAL:
            base = self.config.base_dir
            target = resolve_user_path(base, out_raw)
            refused = is_foreign_directory(target, adopt_names=set(common))
            why = (
                f"{target} seria recusada: já tem arquivos e não foi criada por este "
                "programa (esvazie a pasta ou escolha outra)"
            )
            if self._mode == ExecutionMode.AUDIT:
                self._audit_record(
                    action="refuse_dir" if refused else "replace_dir",
                    source=str(pa),
                    dest=str(target),
                    reason=why
                    if refused
                    else f"{len(common)} arquivo(s) em comum copiados; a pasta é recriada",
                    would_delete=target.exists() and not refused,
                )
            elif refused:
                self.logger.warning(f"[DRY] {why}")
            else:
                self.logger.info(f"[DRY] Recriaria {target} com {len(common)} arquivo(s) em comum")

        if copy_com and out_raw and common and self._mode == ExecutionMode.NORMAL:
            # A pasta de saída é apagada e recriada: só dentro do base_dir (T1).
            base = self.config.base_dir
            out_dir = ensure_within(
                base, resolve_user_path(base, out_raw), key="compare.output_dir"
            )
            with replace_directory(out_dir, adopt_names=set(common)) as staging:
                for name in common:
                    shutil.copy2(first_in_a[name], staging / name)
            self.logger.info(f"Copiados {len(common)} arquivos em comum para {out_dir}")
