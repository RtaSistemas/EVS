"""Step 4 — Comparação de dois diretórios.

Dois arquivos são o mesmo se têm o mesmo nome e o mesmo conteúdo (SHA-256; só lê os de
tamanho igual). O mesmo nome com outro conteúdo é "diferente", não "em comum" (D32).
O relatório CSV traz cada arquivo e o resultado. O step só lê as pastas (D34).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.hashing import file_sha256
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta

_NAMES = 15  # nomes citados no log por grupo (o relatório tem todos)


def _same_content(in_a: list[Path], in_b: list[Path]) -> set[Path]:
    """
    Os arquivos (dos dois lados) que têm um igual no outro lado (pelo SHA-256).

    Raises:
        OSError: um deles não pôde ser lido.
    """
    size = {p: p.stat().st_size for p in (*in_a, *in_b)}
    shared = {size[p] for p in in_a} & {size[p] for p in in_b}
    digest = {p: file_sha256(p) for p in (*in_a, *in_b) if size[p] in shared}
    both = {digest[p] for p in in_a if p in digest} & {digest[p] for p in in_b if p in digest}
    return {p for p, d in digest.items() if d in both}


@register
class FolderComparator(WholeRunStep):
    meta = StepMeta(
        id="compare_folders",
        menu_number=4,
        label="Comparar duas pastas",
        group="ROMs & DATs",
        description="Lista o que é igual, diferente ou só existe em uma das duas pastas.",
        pipeline_order=999,
        needs=("compare.source_a", "compare.source_b"),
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

        by_name: dict[str, tuple[list[Path], list[Path]]] = {}
        for side, folder in enumerate((pa, pb)):
            for path in self.walk(folder):
                by_name.setdefault(path.name, ([], []))[side].append(path)
        self.reset_stats()
        for key in ("only_a", "only_b", "common", "different"):
            self.update_stat(key, 0)
        self._start_step_metrics()
        # Uma linha por arquivo de A e por arquivo que só B tem.
        self.begin_files(sum(len(a or b) for a, b in by_name.values()))
        self._compare(by_name)
        self.end_files()

    def _compare(self, by_name: dict[str, tuple[list[Path], list[Path]]]) -> None:
        """
        Registra cada arquivo (comum, diferente, só em A, só em B) pelo nome e conteúdo.

        Só lê o conteúdo de arquivos com o mesmo nome e o mesmo tamanho.
        """
        found: dict[str, list[str]] = {"only_a": [], "only_b": [], "different": []}
        for name, (in_a, in_b) in sorted(by_name.items()):
            if self.cancelled or self.breaker_tripped:
                break
            if in_a and in_b:
                try:
                    same = _same_content(in_a, in_b)
                except OSError as exc:
                    self.logger.error(f"{name}: não consegui comparar: {exc}")
                    for path in in_a:
                        self.record_file(path, "error", detail=str(exc))
                    continue
                self._compare_name(name, in_a, in_b, same, found["different"])
                continue
            status = "only_a" if in_a else "only_b"
            for path in in_a or in_b:
                self.record_file(path, status)
                found[status].append(name)
        self._log_found(found)

    def _compare_name(  # noqa: PLR0913 — os dois lados e o resultado de um nome
        self,
        name: str,
        in_a: list[Path],
        in_b: list[Path],
        same: set[Path],
        different: list[str],
    ) -> None:
        """Um nome que existe dos dois lados: o que é igual (`same`) e o que não é."""
        others = [str(p) for p in in_b if p not in same]
        detail = f"em B, com outro conteúdo: {', '.join(others)}" if others else ""
        for path in in_a:
            self.record_file(path, "common" if path in same else "different", detail=detail)
            if path not in same:
                different.append(name)
        if others and all(path in same for path in in_a):
            different += [name] * len(others)  # só o lado B tem o diferente
            self.update_stat("different", len(others))

    def _log_found(self, found: dict[str, list[str]]) -> None:
        titles = {
            "only_a": "Só na pasta A",
            "only_b": "Só na pasta B",
            "different": "Mesmo nome, conteúdo diferente",
        }
        for key, names in found.items():
            if names:
                more = f" e mais {len(names) - _NAMES}" if len(names) > _NAMES else ""
                self.logger.info(f"{titles[key]} ({len(names)}): {', '.join(names[:_NAMES])}{more}")
