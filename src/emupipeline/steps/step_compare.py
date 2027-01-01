"""Step 4 — Comparação de dois diretórios.

Dois arquivos são o mesmo se têm o mesmo nome e o mesmo conteúdo (SHA-256; só lê os de
tamanho igual). O mesmo nome com outro conteúdo é "diferente", não "em comum" (D32), e o
mesmo conteúdo com outro nome é "outro nome", não "só em A" e "só em B".
O relatório CSV traz cada arquivo e o resultado. O step só lê as pastas (D34).
"""

from __future__ import annotations

import contextlib
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.hashing import file_sha256
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta

if TYPE_CHECKING:
    from emupipeline.core.progress import ProgressTracker

_NAMES = 15  # nomes citados no log por grupo (o relatório tem todos)


def _names(names: list[str]) -> str:
    more = f" e mais {len(names) - _NAMES}" if len(names) > _NAMES else ""
    return ", ".join(names[:_NAMES]) + more


def _wrong_folders(a: Path, b: Path) -> str | None:
    """Por que estas duas pastas não podem ser comparadas (None: podem)."""
    for path, key in ((a, "compare.source_a"), (b, "compare.source_b")):
        if not path.is_dir():
            return f"{path} não existe ou não é uma pasta ({key})."
    real_a, real_b = a.resolve(), b.resolve()
    if real_a == real_b:
        return f"compare.source_a e compare.source_b são a mesma pasta: {real_a}"
    if real_a in real_b.parents or real_b in real_a.parents:
        return f"Uma pasta está dentro da outra, e os arquivos contariam duas vezes: {a} e {b}"
    return None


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
        self._digests: dict[Path, str] = {}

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
        if problem := _wrong_folders(pa, pb):
            self.logger.error(problem)
            return

        self.reset_stats()
        sides = (self._files(pa), self._files(pb))
        if not any(sides):
            self._log_notes()
            self.logger.warning("As duas pastas estão vazias.")
            return
        for key in ("only_a", "only_b", "common", "different"):
            self.update_stat(key, 0)
        self._digests = {}
        self._start_step_metrics()
        self._compare(*sides)
        self.end_files()

    def _files(self, folder: Path) -> list[Path]:
        """Os arquivos da pasta; o que a varredura deixa de fora vai para o resumo."""
        skipped: list[Path] = []
        found = list(self.walk(folder, include_links=True, on_skip=skipped.append))
        files = [p for p in found if p.is_file()]
        self._note_ignored(folder, Counter(), skipped)
        broken = [p.name for p in found if p.is_symlink() and not p.exists()]
        if broken:
            self.notes.append(f"Links quebrados, não comparados: {_names(broken)}")
        return files

    def _digest(self, path: Path) -> str:
        """SHA-256, lido uma vez por arquivo."""
        if path not in self._digests:
            self._digests[path] = file_sha256(path)
        return self._digests[path]

    def _same_content(self, in_a: list[Path], in_b: list[Path]) -> set[Path]:
        """
        Os arquivos (dos dois lados) que têm um igual no outro lado (pelo SHA-256).

        Raises:
            OSError: um deles não pôde ser lido.
        """
        size = {p: p.stat().st_size for p in (*in_a, *in_b)}
        shared = {size[p] for p in in_a} & {size[p] for p in in_b}
        digest = {p: self._digest(p) for p in (*in_a, *in_b) if size[p] in shared}
        both = {digest[p] for p in in_a if p in digest} & {digest[p] for p in in_b if p in digest}
        return {p for p, d in digest.items() if d in both}

    def _compare(self, files_a: list[Path], files_b: list[Path]) -> None:
        """
        Registra cada arquivo (comum, diferente, outro nome, só em A, só em B).

        Só lê o conteúdo de arquivos que têm outro do mesmo tamanho do outro lado.
        """
        by_name: dict[str, tuple[list[Path], list[Path]]] = {}
        for side, files in enumerate((files_a, files_b)):
            for path in files:
                by_name.setdefault(path.name, ([], []))[side].append(path)
        # Uma linha por arquivo de A e por arquivo que só B tem.
        tracker = self.begin_files(sum(len(a or b) for a, b in by_name.values()))
        found: dict[str, list[str]] = {"renamed": [], "only_a": [], "only_b": [], "different": []}
        alone: tuple[list[Path], list[Path]] = ([], [])
        for name, (in_a, in_b) in sorted(by_name.items()):
            if self.cancelled or self.breaker_tripped:
                break
            if not (in_a and in_b):
                alone[0].extend(in_a)
                alone[1].extend(in_b)
                continue
            try:
                same = self._same_content(in_a, in_b)
            except OSError as exc:
                self.logger.error(f"{name}: não consegui comparar: {exc}")
                for path in in_a:
                    self.record_file(path, "error", detail=str(exc))
                continue
            self._compare_name(name, in_a, in_b, same, found["different"])
        paired = self._compare_alone(alone[0], files_b, "a", set(), tracker, found)
        self._compare_alone(alone[1], files_a, "b", paired, tracker, found)
        self._log_found(found)
        stats = self.get_stats()
        if stats["common"] == sum(stats.values()) and not self.cancelled:
            self.logger.info("As duas pastas têm os mesmos arquivos.")

    def _compare_alone(  # noqa: PLR0913 — os dois lados e onde anotar
        self,
        files: list[Path],
        others: list[Path],
        side: str,
        paired: set[Path],
        tracker: ProgressTracker,
        found: dict[str, list[str]],
    ) -> set[Path]:
        """
        Arquivos cujo nome só este lado tem: o conteúdo existe no outro, com outro nome?

        `paired`: os que já entraram como par de um arquivo do outro lado. Devolve os do
        outro lado que formaram par agora.
        """
        by_size: dict[int, list[Path]] = {}
        for other in others:
            with contextlib.suppress(OSError):  # sumiu agora: não pode ser o par
                by_size.setdefault(other.stat().st_size, []).append(other)
        pairs: set[Path] = set()
        for path in files:
            if self.cancelled or self.breaker_tripped:
                break
            if path in paired:
                tracker.total -= 1
                continue
            try:
                near = by_size.get(path.stat().st_size, [])
                equal = [o for o in near if self._digest(o) == self._digest(path)]
            except OSError as exc:
                self.logger.error(f"{path.name}: não consegui comparar: {exc}")
                self.record_file(path, "error", detail=str(exc))
                continue
            if not equal:
                self.record_file(path, f"only_{side}")
                found[f"only_{side}"].append(path.name)
                continue
            pairs.update(equal)
            where = "B" if side == "a" else "A"
            self.record_file(
                path, "renamed", detail=f"em {where}: {', '.join(str(p) for p in equal)}"
            )
            found["renamed"].append(f"{path.name} = {equal[0].name}")
        return pairs

    def _compare_name(  # noqa: PLR0913 — os dois lados e o resultado de um nome
        self,
        name: str,
        in_a: list[Path],
        in_b: list[Path],
        same: set[Path],
        different: list[str],
    ) -> None:
        """Um nome que existe dos dois lados: o que é igual (`same`) e o que não é."""
        others = [p for p in in_b if p not in same]
        for path in in_a:
            told = others if path in same else others or in_b
            detail = f"em B, com outro conteúdo: {', '.join(map(str, told))}" if told else ""
            self.record_file(path, "common" if path in same else "different", detail=detail)
            if path not in same:
                different.append(name)
        if others and all(path in same for path in in_a):
            different += [name] * len(others)  # só o lado B tem o diferente
            self.update_stat("different", len(others))

    def _log_found(self, found: dict[str, list[str]]) -> None:
        titles = {
            "renamed": "Mesmo conteúdo, outro nome",
            "only_a": "Só na pasta A",
            "only_b": "Só na pasta B",
            "different": "Mesmo nome, conteúdo diferente",
        }
        for key, names in found.items():
            if names:
                self.logger.info(f"{titles[key]} ({len(names)}): {_names(names)}")
