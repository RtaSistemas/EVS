"""
Zips e 7z de ROMs: o que há dentro e se o conteúdo está inteiro.

O igir confia no CRC escrito no índice do zip e copia um arquivo estragado como bom (o DAT
do FBNeo só tem CRC). Aqui o conteúdo é lido e conferido, uma vez por arquivo: os bons
ficam registrados no banco de estado e só são lidos de novo se o tamanho ou a data mudar.
"""

from __future__ import annotations

import os
import subprocess
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from emupipeline.core import state
from emupipeline.core.exec import run as run_program
from emupipeline.tools.locate import binary_path

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

EXTENSIONS = frozenset({".zip", ".7z"})

_BAD_ZIP = (zipfile.BadZipFile, zlib.error, EOFError)


def entries(path: Path) -> frozenset[tuple[str, str]] | None:
    """Nome e CRC32 de cada arquivo dentro do zip, pelo índice (None: não é um zip legível)."""
    try:
        with zipfile.ZipFile(path) as zf:
            return frozenset((i.filename, f"{i.CRC:08x}") for i in zf.infolist() if not i.is_dir())
    except (*_BAD_ZIP, OSError):
        return None


def crcs(path: Path) -> frozenset[str] | None:
    """Só os CRC32 (ver `entries`)."""
    inside = entries(path)
    return None if inside is None else frozenset(crc for _, crc in inside)


def problem(path: Path) -> str | None:
    """Lê o conteúdo inteiro: o que há de errado, ou None se está bom."""
    try:
        if path.suffix.lower() == ".7z":
            return _problem_7z(path)
        with zipfile.ZipFile(path) as zf:
            if not zf.infolist():
                return "empty"
            broken = zf.testzip()
    except NotImplementedError:
        return None  # compressão que o Python não lê (ex.: zstd): não dá para dizer que é ruim
    except _BAD_ZIP:
        return "damaged: it does not open fully"
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:  # RuntimeError: com senha
        return f"cannot read it: {exc}"
    return f"damaged: {broken} is not correct" if broken else None


def _problem_7z(path: Path) -> str | None:
    result = run_program([str(binary_path("7zz")), "t", "-p", "-bd", str(path)], timeout=None)
    return "damaged: it does not open fully" if result.returncode else None


def can_check(path: Path) -> bool:
    """Dá para ler este arquivo aqui? (7z precisa do 7-Zip)."""
    suffix = path.suffix.lower()
    return suffix == ".zip" or (suffix == ".7z" and binary_path("7zz") is not None)


def problems(  # noqa: PLR0913 — opções nomeadas
    paths: Iterable[Path],
    base_dir: Path,
    *,
    threads: int,
    remember: bool,
    cancelled: Callable[[], bool] = lambda: False,
    on_file: Callable[[int, int], None] = lambda done, total: None,
) -> dict[Path, str]:
    """
    Os arquivos com problema, com o motivo.

    `remember`: registra os bons, para não ler de novo (desligado ao simular). `on_file`:
    quantos já foram lidos, de quantos. Cancelado, devolve o que achou até ali.
    """
    stamps = {p: _stamp(p) for p in paths}
    known = _known(base_dir)
    todo = [p for p, stamp in stamps.items() if known.get(os.fsencode(p)) != stamp]
    bad: dict[Path, str] = {}
    good: list[tuple[bytes, int, int]] = []  # bytes: um nome latin-1 não cabe em texto

    def check(path: Path) -> tuple[Path, str | None] | None:
        return None if cancelled() else (path, problem(path))

    with ThreadPoolExecutor(threads) as pool:
        for i, result in enumerate(pool.map(check, todo), 1):
            if result is None:
                break
            path, why = result
            if why is not None:
                bad[path] = why
            else:
                good.append((os.fsencode(path), *stamps[path]))
            on_file(i, len(todo))
    if remember and good:
        with state.connect(base_dir) as conn:
            conn.executemany("INSERT OR REPLACE INTO archives_ok VALUES (?, ?, ?)", good)
    return bad


def _stamp(path: Path) -> tuple[int, int]:
    try:
        info = path.stat()
    except OSError:
        return (-1, -1)  # pragma: no mutate — sumiu: só precisa ser um valor impossível
    return (info.st_size, info.st_mtime_ns)


def _known(base_dir: Path) -> dict[bytes, tuple[int, int]]:
    """O que já foi lido e estava bom. Não cria o banco."""
    if not state.state_path(base_dir).exists():
        return {}
    with state.read_only(base_dir) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'archives_ok'").fetchall():
            return {}  # banco de antes desta tabela
        rows = conn.execute("SELECT path, size, mtime_ns FROM archives_ok").fetchall()
    return {path: (size, mtime) for path, size, mtime in rows}
