"""
Pasta de originais: o único lugar que descarta arquivos do usuário
(EVS-WO-001 T2; lugar pela EVS-WO-004 T1, decisão D21).

- Por padrão (`safety.delete_mode: trash`) o arquivo é **movido**, nunca copiado,
  para `.emupipeline-original/` **na pasta do próprio arquivo**: mesma pasta,
  mesmo disco, a mudança é um rename (ex.: ISO de 4 GB num HD externo fica lá).
- A pasta ganha um `noload.txt` vazio: o ES-DE (≥ 3.1.0) não carrega subpasta
  com esse arquivo; sem ele, a pasta oculta apareceria no menu (D16).
- Dentro dela: `<run_id>/files/<nome>` e `<run_id>/manifest.jsonl`, uma linha
  por arquivo: source, trash_path, step, reason, sha256, size, time.
- Execuções antigas (`.emupipeline-trash/`, `$XDG_DATA_HOME/emupipeline/trash/`)
  continuam listáveis, restauráveis e apagáveis.
- O banco local (`core/state.py`) guarda onde ficou cada pasta de originais, para
  `emupipeline trash list|restore|purge` acharem todas.
- `safety.delete_mode: permanent` apaga, mas ainda grava a linha do manifesto.
- O espaço só volta com `emupipeline trash purge`.
"""

from __future__ import annotations

import errno
import json
import math
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from emupipeline.core import runlock, state
from emupipeline.core.hashing import file_sha256

if TYPE_CHECKING:
    from collections.abc import Iterator

ORIGINALS_DIRNAME = ".emupipeline-original"
NOLOAD = "noload.txt"  # o ES-DE pula a subpasta que tem este arquivo
# Pastas de execução que o purge aceita apagar: a atual e as da lixeira antiga.
RUN_PARENTS = (ORIGINALS_DIRNAME, ".emupipeline-trash", "trash")
MANIFEST = "manifest.jsonl"
FILES = "files"

_manifest_lock = threading.Lock()


class TrashError(RuntimeError):
    """O descarte não pôde ser feito; o arquivo de origem não foi alterado."""


@dataclass
class TrashSummary:
    """Totais de uma execução."""

    files: int = 0
    bytes: int = 0
    permanent: int = 0
    trash_dirs: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "files": self.files,
            "bytes": self.bytes,
            "permanent": self.permanent,
            "trash_dirs": sorted(self.trash_dirs),
        }


class Trash:
    """Lixeira de uma execução (um `run_id`)."""

    def __init__(self, base_dir: Path, run_id: str, *, delete_mode: str = "trash") -> None:
        if delete_mode not in ("trash", "permanent"):
            raise ValueError(f"safety.delete_mode inválido: {delete_mode!r}")
        self.base_dir = Path(base_dir).resolve()
        self.run_id = run_id
        self.delete_mode = delete_mode
        self.summary = TrashSummary()
        self._lock = threading.Lock()
        self._registered: set[str] = set()
        self._reserved: set[str] = set()

    # ── onde fica ─────────────────────────────────────────────────────────

    @staticmethod
    def root_for(path: Path) -> tuple[Path, Path]:
        """A pasta de originais de `path` e a âncora do caminho relativo (a pasta dele)."""
        folder = Path(path).absolute().parent
        return folder / ORIGINALS_DIRNAME, folder

    @staticmethod
    def _mark(root: Path) -> None:
        """Cria a pasta com o noload.txt (o ES-DE não a mostra). A pasta-mãe é a do arquivo."""
        root.mkdir(exist_ok=True)
        (root / NOLOAD).touch()

    # ── descarte ──────────────────────────────────────────────────────────

    def discard(self, path: Path, *, step: str, reason: str) -> Path | None:
        """
        Move `path` para a pasta de originais (ou apaga, em modo permanente) e registra.

        Devolve o caminho na pasta de originais (None em modo permanente).

        Raises:
            TrashError: o arquivo não pôde ser movido no mesmo disco; nada mudou.
        """
        path = Path(path).absolute()
        if not path.is_file() and not path.is_symlink():
            raise TrashError(f"Não é um arquivo: {path}")
        size = path.lstat().st_size
        digest = file_sha256(path) if path.is_file() else ""
        root, anchor = self.root_for(path)
        run_dir = root / self.run_id
        trash_path: Path | None = None
        self._mark(root)

        if self.delete_mode == "permanent":
            path.unlink()
        else:
            trash_path = self._free_name(run_dir / FILES / path.relative_to(anchor))
            trash_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                path.replace(trash_path)
            except OSError as exc:
                if exc.errno == errno.EXDEV:
                    raise TrashError(
                        f"{path} e a pasta de originais {root} estão em discos diferentes; "
                        "o arquivo não foi alterado."
                    ) from exc
                raise TrashError(
                    f"Não consegui mover {path} para a pasta de originais: {exc}"
                ) from exc

        self._write_manifest(
            run_dir,
            {
                "source": str(path),
                "trash_path": str(trash_path) if trash_path else None,
                "step": step,
                "reason": reason,
                "sha256": digest,
                "size": size,
                "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "mode": self.delete_mode,
            },
        )
        self._register(run_dir)
        with self._lock:
            self.summary.files += 1
            if trash_path is None:
                self.summary.permanent += 1
            else:
                self.summary.bytes += size
                self.summary.trash_dirs.add(str(run_dir))
        return trash_path

    def _free_name(self, wanted: Path) -> Path:
        """O mesmo arquivo descartado duas vezes na execução ganha sufixo .1, .2…"""
        with self._lock:
            candidate = wanted
            n = 1
            while candidate.exists() or str(candidate) in self._reserved:
                candidate = wanted.with_name(f"{wanted.name}.{n}")
                n += 1
            self._reserved.add(str(candidate))
            return candidate

    def _write_manifest(self, run_dir: Path, entry: dict[str, Any]) -> None:
        run_dir.mkdir(exist_ok=True)  # dentro da pasta de originais, já criada por _mark
        # None vale como False no json.dumps (mutante equivalente).
        line = json.dumps(entry, ensure_ascii=False)  # pragma: no mutate — ver acima
        with _manifest_lock, (run_dir / MANIFEST).open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def _register(self, run_dir: Path) -> None:
        key = str(run_dir)
        if key in self._registered:
            return
        with state.connect(self.base_dir) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO trash_dirs (run_id, trash_dir, created) VALUES (?, ?, ?)",
                (self.run_id, key, time.strftime("%Y-%m-%dT%H:%M:%S")),
            )
        self._registered.add(key)  # pragma: no mutate — cache: sem ele só registra de novo


# ---------------------------------------------------------------------------
# list / restore / purge
# ---------------------------------------------------------------------------


@dataclass
class RunInfo:
    """Uma execução com originais guardados."""

    run_id: str
    created: str
    trash_dirs: list[Path]
    files: int = 0
    bytes: int = 0
    permanent: int = 0
    missing_dirs: list[Path] = field(default_factory=list)


def _entries(run_dir: Path) -> Iterator[dict[str, Any]]:
    manifest = run_dir / MANIFEST
    if not manifest.exists():
        return
    with manifest.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def list_runs(base_dir: Path) -> list[RunInfo]:
    """Execuções registradas nesta máquina, da mais nova para a mais velha."""
    runs: dict[str, RunInfo] = {}
    with state.connect(base_dir) as conn:
        rows = conn.execute(
            "SELECT run_id, trash_dir, created FROM trash_dirs ORDER BY run_id DESC"
        ).fetchall()
    for run_id, trash_dir, created in rows:
        info = runs.setdefault(run_id, RunInfo(run_id, created, []))
        d = Path(trash_dir)
        if not d.exists():
            info.missing_dirs.append(d)  # ex.: HD externo desligado
            continue
        info.trash_dirs.append(d)
        for e in _entries(d):
            if e.get("trash_path") is None:
                info.permanent += 1
            elif Path(e["trash_path"]).exists():
                info.files += 1
                info.bytes += int(e.get("size", 0))
    return sorted(runs.values(), key=lambda r: r.run_id, reverse=True)


@dataclass
class RestoreResult:
    """O que `restore` fez (ou faria, com dry_run)."""

    restored: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    permanent: list[str] = field(default_factory=list)
    corrupt: list[str] = field(default_factory=list)
    superseded: list[str] = field(default_factory=list)
    """Versões intermediárias (o mesmo arquivo guardado de novo na execução): ficam."""
    missing_dirs: list[str] = field(default_factory=list)


def restore(
    base_dir: Path,
    run_id: str,
    *,
    dry_run: bool = False,
    replace_existing: bool = False,
) -> RestoreResult:
    """Devolve os arquivos de `run_id` aos lugares de origem (ver `_restore`).

    Restaurar de verdade muda arquivos: segura o lock da biblioteca (core.runlock) e
    recusa com `RunInProgress` se uma execução está mudando os mesmos arquivos.
    """
    if dry_run:
        return _restore(base_dir, run_id, dry_run=True, replace_existing=replace_existing)
    with runlock.hold(base_dir, f"restaurar {run_id}"):
        return _restore(base_dir, run_id, dry_run=False, replace_existing=replace_existing)


def _restore(  # noqa: C901 — função longa já existente; dividir pede testes por ramo (pendente)
    base_dir: Path,
    run_id: str,
    *,
    dry_run: bool,
    replace_existing: bool,
) -> RestoreResult:
    """
    Devolve os arquivos de `run_id` aos lugares de origem.

    Um arquivo que já existe na origem não é sobrescrito (vai para `conflicts`),
    a não ser com `replace_existing`: aí o arquivo atual vai para a pasta de originais de
    uma nova execução `restore-<run_id>-…` e o original volta. O SHA-256 é
    conferido antes de mover; um arquivo diferente do registrado não volta.

    O mesmo arquivo guardado mais de uma vez na execução (preset e depois upscale):
    só a primeira entrada é o original. As outras são versões intermediárias; ficam
    guardadas e vão para `superseded`, senão sobrescreveriam o original recém-voltado.
    """
    from emupipeline.core.run_context import new_run_id

    result = RestoreResult()
    runs = {r.run_id: r for r in list_runs(base_dir)}
    info = runs.get(run_id)
    if info is None:
        raise TrashError(f"Execução {run_id} não encontrada nos originais guardados desta máquina.")
    result.missing_dirs = [str(d) for d in info.missing_dirs]
    swap: Trash | None = None
    seen: set[str] = set()
    for run_dir in info.trash_dirs:
        for e in _entries(run_dir):
            source = Path(e["source"])
            if str(source) in seen:
                result.superseded.append(str(source))
                continue
            seen.add(str(source))
            if e.get("trash_path") is None:
                result.permanent.append(str(source))
                continue
            held = Path(e["trash_path"])
            if not held.exists():
                result.already.append(str(source))
                continue
            if e.get("sha256") and file_sha256(held) != e["sha256"]:
                result.corrupt.append(str(source))
                continue
            if source.exists() or source.is_symlink():
                if not replace_existing:
                    result.conflicts.append(str(source))
                    continue
                if not dry_run:
                    if swap is None:
                        swap = Trash(base_dir, f"restore-{run_id}-{new_run_id()}")
                    swap.discard(source, step="trash restore", reason=f"restaurar {run_id}")
                result.replaced.append(str(source))
            if not dry_run:
                source.parent.mkdir(parents=True, exist_ok=True)
                held.replace(source)
            result.restored.append(str(source))
    return result


def _drop_if_empty(root: Path) -> None:
    """Apaga a pasta de originais que só tem o noload.txt (a última execução saiu)."""
    if root.name == ORIGINALS_DIRNAME and {p.name for p in root.iterdir()} <= {NOLOAD}:
        (root / NOLOAD).unlink(missing_ok=True)
        root.rmdir()


def purge(base_dir: Path, *, older_than_days: float, dry_run: bool = False) -> list[RunInfo]:
    """Apaga de vez as execuções com mais de `older_than_days` dias. Devolve as apagadas.

    Apagar de verdade segura o lock da biblioteca (core.runlock), como `restore`.

    Raises:
        TrashError: idade negativa ou que não é número (`nan` apagaria tudo).
    """
    if not math.isfinite(older_than_days) or older_than_days < 0:
        raise TrashError(
            f"Idade inválida: {older_than_days} dias. "
            "Use um número de dias igual ou maior que 0."
        )
    if dry_run:
        return _purge(base_dir, older_than_days=older_than_days, dry_run=True)
    with runlock.hold(base_dir, "apagar originais"):
        return _purge(base_dir, older_than_days=older_than_days, dry_run=False)


def _purge(base_dir: Path, *, older_than_days: float, dry_run: bool) -> list[RunInfo]:
    limit = time.time() - older_than_days * 86400
    purged: list[RunInfo] = []
    for info in list_runs(base_dir):
        created = time.mktime(time.strptime(info.created, "%Y-%m-%dT%H:%M:%S"))
        if created >= limit:
            continue
        if not dry_run:
            for d in info.trash_dirs:
                # Só apaga o que tem cara de pasta de execução de originais.
                if d.name != info.run_id or d.parent.name not in RUN_PARENTS:
                    raise TrashError(f"Recusei apagar {d}: não parece uma pasta de originais.")
                shutil.rmtree(d)
                _drop_if_empty(d.parent)
                with state.connect(base_dir) as conn:
                    conn.execute(
                        "DELETE FROM trash_dirs WHERE run_id = ? AND trash_dir = ?",
                        (info.run_id, str(d)),
                    )
            # Lixeiras em discos desligados continuam no índice para depois.
        purged.append(info)
    return purged
