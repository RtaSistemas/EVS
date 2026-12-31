"""Step 4 — Comparação de dois diretórios.

Dois arquivos são o mesmo se têm o mesmo nome e o mesmo conteúdo (SHA-256; só lê os de
tamanho igual). O mesmo nome com outro conteúdo é "diferente", não "em comum" (D32).
O relatório CSV traz cada arquivo e o resultado.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from emupipeline.core.execution_mode import AuditReport, ExecutionMode
from emupipeline.core.hashing import file_sha256
from emupipeline.core.paths import ensure_within, resolve_user_path
from emupipeline.core.processor import WholeRunStep
from emupipeline.core.registry import register
from emupipeline.core.step_interface import StepMeta
from emupipeline.core.transaction import is_foreign_directory, replace_directory

_NAMES = 15  # nomes citados no log por grupo (o relatório tem todos)


def _same_content(in_a: list[Path], in_b: list[Path]) -> dict[Path, str]:
    """
    Os arquivos (dos dois lados) que têm um igual no outro lado → SHA-256 do conteúdo.

    Raises:
        OSError: um deles não pôde ser lido.
    """
    size = {p: p.stat().st_size for p in (*in_a, *in_b)}
    shared = {size[p] for p in in_a} & {size[p] for p in in_b}
    digest = {p: file_sha256(p) for p in (*in_a, *in_b) if size[p] in shared}
    both = {digest[p] for p in in_a if p in digest} & {digest[p] for p in in_b if p in digest}
    return {p: d for p, d in digest.items() if d in both}


@register
class FolderComparator(WholeRunStep):
    meta = StepMeta(
        id="compare_folders",
        menu_number=4,
        label="Comparar duas pastas",
        group="ROMs & DATs",
        description="Lista o que é igual, diferente ou só existe em uma das duas pastas.",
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
        to_copy = self._compare(pa, by_name)
        self.end_files()
        if self.stopped_by_cancel or self.aborted_by_breaker:
            return  # comparação pela metade: não troca a pasta de saída
        self._copy_common(pa, to_copy)

    def _compare(
        self, root_a: Path, by_name: dict[str, tuple[list[Path], list[Path]]]
    ) -> dict[str, Path]:
        """
        Registra cada arquivo (comum, diferente, só em A, só em B) pelo nome e conteúdo.

        Só lê o conteúdo de arquivos com o mesmo nome e o mesmo tamanho. Devolve os em
        comum: nome na pasta de saída → arquivo de A.
        """
        found: dict[str, list[str]] = {"only_a": [], "only_b": [], "different": []}
        to_copy: dict[str, Path] = {}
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
                self._compare_name(root_a, name, in_a, in_b, same, found["different"], to_copy)
                continue
            status = "only_a" if in_a else "only_b"
            for path in in_a or in_b:
                self.record_file(path, status)
                found[status].append(name)
        self._log_found(found)
        return to_copy

    def _compare_name(  # noqa: PLR0913 — os dois lados e os dois resultados de um nome
        self,
        root_a: Path,
        name: str,
        in_a: list[Path],
        in_b: list[Path],
        same: dict[Path, str],
        different: list[str],
        to_copy: dict[str, Path],
    ) -> None:
        """Um nome que existe dos dois lados: o que é igual (`same`) e o que não é."""
        others = [str(p) for p in in_b if p not in same]
        detail = f"em B, com outro conteúdo: {', '.join(others)}" if others else ""
        copied: set[str] = set()
        for path in in_a:
            digest = same.get(path)
            self.record_file(path, "common" if digest else "different", detail=detail)
            if digest is None:
                different.append(name)
            elif digest not in copied:
                copied.add(digest)
                # Outro conteúdo com o mesmo nome: vai com a subpasta que tem em A.
                key = name if name not in to_copy else path.relative_to(root_a).as_posix()
                to_copy[key] = path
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

    def _copy_common(self, pa: Path, to_copy: dict[str, Path]) -> None:
        """Copia os arquivos em comum para compare.output_dir (recriada a cada execução)."""
        cmp_cfg = self.config.get("compare")
        copy_com = getattr(cmp_cfg, "copy_common", False)
        out_raw = getattr(cmp_cfg, "output_dir", None)
        if copy_com and not out_raw:
            self.logger.warning("compare.output_dir está vazio: nada foi copiado.")

        if copy_com and out_raw and to_copy and self._mode != ExecutionMode.NORMAL:
            base = self.config.base_dir
            target = resolve_user_path(base, out_raw)
            refused = is_foreign_directory(target, adopt_names=set(to_copy))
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
                    else f"{len(to_copy)} arquivo(s) em comum copiados; a pasta é recriada",
                    would_delete=target.exists() and not refused,
                )
            elif refused:
                self.logger.warning(f"[DRY] {why}")
            else:
                self.logger.info(f"[DRY] Recriaria {target} com {len(to_copy)} arquivo(s) em comum")

        if copy_com and out_raw and to_copy and self._mode == ExecutionMode.NORMAL:
            # A pasta de saída é apagada e recriada: só dentro do base_dir (T1).
            base = self.config.base_dir
            out_dir = ensure_within(
                base, resolve_user_path(base, out_raw), key="compare.output_dir"
            )
            with replace_directory(out_dir, adopt_names=set(to_copy)) as staging:
                for name, path in to_copy.items():
                    (staging / name).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, staging / name)
            self.logger.info(f"Copiados {len(to_copy)} arquivos em comum para {out_dir}")
