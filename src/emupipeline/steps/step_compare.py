"""Step compare_folders — comparison of two folders.

Two files are the same if they have the same name and the same contents (SHA-256; it reads only the
ones with an equal size). The same name with different contents is "different", not "in common"
(D32). The same contents with a different name are "different name", not "only in A" and "only in
B". The CSV report has each file and its result. The step only reads the folders (D34).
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

_NAMES = 15  # names in the log for each group (the report has all)


def _names(names: list[str]) -> str:
    more = f" and {len(names) - _NAMES} more" if len(names) > _NAMES else ""
    return ", ".join(names[:_NAMES]) + more


def _wrong_folders(a: Path, b: Path) -> str | None:
    """Why these two folders cannot be compared (None: they can)."""
    for path, key in ((a, "compare.source_a"), (b, "compare.source_b")):
        if not path.is_dir():
            return f"{path} does not exist or is not a folder ({key})."
    real_a, real_b = a.resolve(), b.resolve()
    if real_a == real_b:
        return f"compare.source_a and compare.source_b are the same folder: {real_a}"
    if real_a in real_b.parents or real_b in real_a.parents:
        return f"One folder is in the other, and the files would count two times: {a} and {b}"
    return None


@register
class FolderComparator(WholeRunStep):
    meta = StepMeta(
        id="compare_folders",
        label="Compare folders",
        group="ROMs & DATs",
        description="Lists what is the same, different, or only in one of two folders.",
        pipeline_order=999,
        needs=("compare.source_a", "compare.source_b"),
        position=30,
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
                "The two folders to compare are missing: set compare.source_a and "
                "compare.source_b (panel: Settings; terminal: emupipeline config set "
                "compare.source_a=<folder> compare.source_b=<folder>)."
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
            self.logger.warning("The two folders are empty.")
            return
        for key in ("only_a", "only_b", "common", "different"):
            self.update_stat(key, 0)
        self._digests = {}
        self._start_step_metrics()
        self._compare(*sides)
        self.end_files()

    def _files(self, folder: Path) -> list[Path]:
        """The files of the folder; what the scan leaves out goes to the summary."""
        skipped: list[Path] = []
        found = list(self.walk(folder, include_links=True, on_skip=skipped.append))
        files = [p for p in found if p.is_file()]
        self._note_ignored(folder, Counter(), skipped)
        broken = [p.name for p in found if p.is_symlink() and not p.exists()]
        self._note_names("Broken links, not compared", broken)
        return files

    def _digest(self, path: Path) -> str:
        """SHA-256, read one time for each file."""
        if path not in self._digests:
            self._digests[path] = file_sha256(path)
        return self._digests[path]

    def _same_content(self, in_a: list[Path], in_b: list[Path]) -> set[Path]:
        """
        The files (of the two sides) that have an equal one on the other side (by the SHA-256).

        Raises:
            OSError: one of them was not readable.
        """
        size = {p: p.stat().st_size for p in (*in_a, *in_b)}
        shared = {size[p] for p in in_a} & {size[p] for p in in_b}
        digest = {p: self._digest(p) for p in (*in_a, *in_b) if size[p] in shared}
        both = {digest[p] for p in in_a if p in digest} & {digest[p] for p in in_b if p in digest}
        return {p for p, d in digest.items() if d in both}

    def _compare(self, files_a: list[Path], files_b: list[Path]) -> None:
        """
        Record each file (in common, different, different name, only in A, only in B).

        It reads only the contents of files with one of the same size on the other side.
        """
        by_name: dict[str, tuple[list[Path], list[Path]]] = {}
        for side, files in enumerate((files_a, files_b)):
            for path in files:
                by_name.setdefault(path.name, ([], []))[side].append(path)
        # One line for each file of A and for each file that only B has.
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
                self.logger.error(f"{name}: cannot compare: {exc}")
                for path in in_a:
                    self.record_file(path, "error", detail=str(exc))
                continue
            self._compare_name(name, in_a, in_b, same, found["different"])
        paired = self._compare_alone(alone[0], files_b, "a", set(), tracker, found)
        self._compare_alone(alone[1], files_a, "b", paired, tracker, found)
        self._log_found(found)
        stats = self.get_stats()
        if stats["common"] == sum(stats.values()) and not self.cancelled:
            self.logger.info("The two folders have the same files.")

    def _compare_alone(  # noqa: PLR0913 — the two sides and where to write
        self,
        files: list[Path],
        others: list[Path],
        side: str,
        paired: set[Path],
        tracker: ProgressTracker,
        found: dict[str, list[str]],
    ) -> set[Path]:
        """
        Files with a name that only this side has: do the contents exist on the other, with another
        name?

        `paired`: the ones that are already the pair of a file of the other side. Return the ones of
        the other side that became a pair now.
        """
        by_size: dict[int, list[Path]] = {}
        for other in others:
            with contextlib.suppress(OSError):  # it went away now: it cannot be the pair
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
                self.logger.error(f"{path.name}: cannot compare: {exc}")
                self.record_file(path, "error", detail=str(exc))
                continue
            if not equal:
                self.record_file(path, f"only_{side}")
                found[f"only_{side}"].append(path.name)
                continue
            pairs.update(equal)
            where = "B" if side == "a" else "A"
            self.record_file(
                path, "renamed", detail=f"in {where}: {', '.join(str(p) for p in equal)}"
            )
            found["renamed"].append(f"{path.name} = {equal[0].name}")
        return pairs

    def _compare_name(  # noqa: PLR0913 — the two sides and the result of a name
        self,
        name: str,
        in_a: list[Path],
        in_b: list[Path],
        same: set[Path],
        different: list[str],
    ) -> None:
        """A name that exists on the two sides: what is equal (`same`) and what is not."""
        others = [p for p in in_b if p not in same]
        for path in in_a:
            told = others if path in same else others or in_b
            detail = f"in B, with different contents: {', '.join(map(str, told))}" if told else ""
            self.record_file(path, "common" if path in same else "different", detail=detail)
            if path not in same:
                different.append(name)
        if others and all(path in same for path in in_a):
            different += [name] * len(others)  # only side B has the different one
            self.update_stat("different", len(others))

    def _log_found(self, found: dict[str, list[str]]) -> None:
        titles = {
            "renamed": "Same contents, different name",
            "only_a": "Only in folder A",
            "only_b": "Only in folder B",
            "different": "Same name, different contents",
        }
        for key, names in found.items():
            if names:
                self.logger.info(f"{titles[key]} ({len(names)}): {_names(names)}")
