"""
Isolamento transacional para operações de escrita.

Dois mecanismos:

  StagingTransaction  → múltiplos arquivos escritos em staging,
                        commit atômico move todos para destino.
                        Falha = rollback automático, destino intocado.

  atomic_write()      → context manager para arquivo único,
                        mais simples quando só um arquivo é gerado.

  replace_directory() → monta uma pasta nova ao lado da antiga e troca as
                        duas por rename. O conteúdo antigo só some depois que
                        a pasta nova está completa. O destino deve ter passado
                        por core.paths.ensure_within (o antigo é apagado).

Limitação: rename atômico só funciona no mesmo filesystem.
Cross-device (ex: staging em /tmp, destino em /mnt/externo) usa
cópia + verificação + deleção como fallback.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import stat
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core.hashing import file_sha256

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator, Iterable


# Começo do nome de todo arquivo parcial do programa (atomic_write, escrita em duas fases).
PARTIAL_PREFIX = ".emupipeline-partial-"
# Maior nome de arquivo (bytes) no Linux (ext4, btrfs, xfs…).
NAME_MAX = 255
_MAX_SUFFIX = 32

# Arquivo que replace_directory deixa na pasta que monta: só uma pasta com ele é trocada.
DIR_MARKER = ".emupipeline-folder"


class ForeignDirectoryError(RuntimeError):
    """A pasta a substituir tem conteúdo e não foi criada por replace_directory."""


class StagingTransaction:
    """
    Gerencia staging para um conjunto de arquivos.

    Uso:
        with StagingTransaction(dest_dir) as txn:
            tmp = txn.stage_path("video.mp4")
            # escreve em tmp
            txn.commit()
        # Se não chamar commit() ou ocorrer exceção → rollback automático
    """

    def __init__(
        self,
        dest_dir: Path,
        verify_nonempty: bool = True,
        *,
        discard_existing: Callable[[Path], object] | None = None,
    ) -> None:
        """`discard_existing`: guarda o arquivo diferente que já está no destino."""
        self._dest_dir = dest_dir
        self._discard = discard_existing
        self._verify = verify_nonempty
        self._staging: Path | None = None
        self._staged: list[tuple[Path, Path]] = []  # (staged, final)
        self._committed = False

    def __enter__(self) -> StagingTransaction:
        self._dest_dir.mkdir(parents=True, exist_ok=True)
        self._staging = Path(tempfile.mkdtemp(prefix=".txn_", dir=self._dest_dir))
        return self

    def __exit__(self, exc_type: type | None, *_: object) -> None:
        if not self._committed:
            self.rollback()
        # Retorna None: não suprime exceções.

    def stage_path(self, filename: str) -> Path:
        """Retorna caminho dentro do staging para escrita."""
        if self._staging is None:
            raise RuntimeError("estado interno inválido: self._staging é None")
        staged = self._staging / filename
        final = self._dest_dir / filename
        self._staged.append((staged, final))
        return staged

    def commit(self) -> None:
        """Move todos arquivos staged para destino final."""
        if self._staging is None:
            raise RuntimeError("estado interno inválido: self._staging é None")

        for staged, final in self._staged:
            if not staged.exists():
                continue
            if self._verify and staged.stat().st_size == 0:
                raise ValueError(f"Arquivo staged vazio, abortando commit: {staged.name}")
            if self._discard is not None and final.is_file():
                if file_sha256(final) == file_sha256(staged):
                    continue
                self._discard(final)
            try:
                staged.replace(final)  # atômico no mesmo fs
            except OSError:
                shutil.copy2(staged, final)  # cross-device fallback
                staged.unlink()

        self._committed = True
        self._cleanup()

    def rollback(self) -> None:
        self._cleanup()

    def _cleanup(self) -> None:
        if self._staging and self._staging.exists():
            shutil.rmtree(self._staging, ignore_errors=True)
        self._staging = None


def partial_path(dest: Path, tag: str = "") -> Path:
    """
    Arquivo parcial deste programa para `dest`, na mesma pasta.

    Oculto e com um prefixo que só o programa usa (`PARTIAL_PREFIX`): só esses nomes
    são apagados por remove_stale_partials. A extensão final fica no fim (as
    ferramentas escolhem o formato por ela); `tag` entra antes dela.

    O nome cabe em NAME_MAX bytes: se preciso, o começo do nome original é cortado
    (em bytes, sem partir um caractere). Extensão com mais de `_MAX_SUFFIX` bytes
    não é extensão: vira parte do nome. `%` vira `_` (o ImageMagick expande `%d`
    num nome: o parcial de `50%d off.png` iria para `500 off.png`).
    """
    stem, suffix = dest.stem, dest.suffix
    if len(os.fsencode(suffix)) > _MAX_SUFFIX:
        stem, suffix = dest.name, ""
    stem, suffix = stem.replace("%", "_"), suffix.replace("%", "_")
    budget = NAME_MAX - len(os.fsencode(f"{PARTIAL_PREFIX}{tag}{suffix}"))
    while len(os.fsencode(stem)) > budget:
        stem = stem[:-1]
    return dest.with_name(f"{PARTIAL_PREFIX}{stem}{tag}{suffix}")


def _create_temp(dest_path: Path) -> Path:
    """Cria o temporário ao lado de `dest_path` com o modo do umask (mkstemp daria 0600)."""
    while True:
        tmp = partial_path(dest_path, f"-{secrets.token_hex(4)}")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except FileExistsError:  # pragma: no cover — 2^32 nomes: só por colisão
            continue
        os.close(fd)
        return tmp


@contextmanager
def atomic_write(
    dest_path: Path, *, discard_existing: Callable[[Path], object] | None = None
) -> Generator[Path, None, None]:
    """
    Context manager para escrita atômica de arquivo único.

    Uso:
        with atomic_write(output / "result.mp4") as tmp:
            run_ffmpeg(..., output=str(tmp))
        # dest_path só existe após saída sem exceção

    Substituir um arquivo do usuário é um descarte (WO-001 T2): passe
    `discard_existing` (ex.: `self.discard` do step) e o arquivo antigo vai
    para a pasta de originais logo antes da troca. Sem isso, o antigo é sobrescrito.
    """
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _create_temp(dest_path)
    try:
        yield tmp
        # Conteúdo no disco antes da troca: o anterior já saiu (pasta de originais), e
        # sem isso uma queda de energia deixaria um arquivo de 0 byte no lugar.
        with tmp.open("rb") as fh:
            os.fsync(fh.fileno())
        # Substituir não muda as permissões do arquivo (o novo nasce com as do umask).
        with suppress(FileNotFoundError):
            tmp.chmod(stat.S_IMODE(dest_path.stat().st_mode))
        if discard_existing is not None and (dest_path.exists() or dest_path.is_symlink()):
            discard_existing(dest_path)
        tmp.replace(dest_path)  # atômico no mesmo fs
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _files_of(folder: Path) -> dict[str, list[int]]:
    """Caminho relativo → [tamanho, data] de cada arquivo ou link (pasta: vazio), sem a marca."""
    found: dict[str, list[int]] = {}
    for entry in os.scandir(folder):
        if entry.is_dir(follow_symlinks=False):
            found[f"{entry.name}/"] = []
            inside = _files_of(Path(entry.path))
            found.update({f"{entry.name}/{name}": state for name, state in inside.items()})
        elif entry.name != DIR_MARKER:
            st = entry.stat(follow_symlinks=False)
            found[entry.name] = [st.st_size, st.st_mtime_ns]
    return found


def foreign_files(dest_dir: Path, *, adopt_names: Collection[str] = ()) -> list[str]:
    """
    Os arquivos de `dest_dir` que replace_directory não pode apagar (vazio: pode trocar).

    A marca (`DIR_MARKER`) lista o que o programa gravou, com tamanho e data: o que não
    está nela, ou mudou, é do usuário. Pasta de uma versão anterior (sem marca, ou com a
    marca sem lista): só passam nomes de `adopt_names`, que esta execução grava de novo.
    """
    if not dest_dir.is_dir():
        return []
    try:
        ours = json.loads((dest_dir / DIR_MARKER).read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError, TypeError):
        ours = None
    now = _files_of(dest_dir)
    if not isinstance(ours, dict):
        links = [n for n in now if (dest_dir / n).is_symlink()]
        return sorted({n for n in now if n not in adopt_names} | set(links))
    return [name for name, state in now.items() if ours.get(name) != state]


def is_foreign_directory(dest_dir: Path, *, adopt_names: Collection[str] = ()) -> bool:
    """replace_directory recusaria `dest_dir` (tem arquivo que não é do programa)?"""
    return bool(foreign_files(dest_dir, adopt_names=adopt_names))


@contextmanager
def replace_directory(
    dest_dir: Path, *, adopt_names: Collection[str] = ()
) -> Generator[Path, None, None]:
    """
    Substitui a pasta `dest_dir` inteira (EVS-WO-001, T1).

    Uso:
        safe = ensure_within(base_dir, out_dir, key="compare.output_dir")
        with replace_directory(safe) as staging:
            shutil.copy2(src, staging / src.name)
        # só aqui `safe` passa a ter o conteúdo novo; o antigo foi removido

    Exceção dentro do `with` → a pasta nova é descartada e a antiga fica intacta.

    Só troca uma pasta que ela mesma criou (tem `DIR_MARKER`), uma pasta vazia ou uma
    da versão anterior só com arquivos que serão regravados (`adopt_names`, ver
    `is_foreign_directory`): uma pasta com arquivos de outra origem levanta
    ForeignDirectoryError antes de qualquer escrita (o antigo seria apagado sem ir
    para a pasta de originais).
    """
    foreign = foreign_files(dest_dir, adopt_names=adopt_names)
    if foreign:
        raise ForeignDirectoryError(
            f"{dest_dir} tem arquivos que este programa não gravou, ou que mudaram depois "
            f"({', '.join(foreign[:5])}{'…' if len(foreign) > 5 else ''}); nada "
            "foi apagado. Tire-os da pasta ou escolha outra (ela é apagada e recriada)."
        )
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".txn_{dest_dir.name}_", dir=dest_dir.parent))
    try:
        yield staging
        note = "Pasta criada pelo EmuPipeline: é apagada e recriada a cada execução."
        marker = json.dumps({"note": note, "files": _files_of(staging)}, ensure_ascii=True)
        (staging / DIR_MARKER).write_text(marker + "\n", encoding="utf-8")
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    old: Path | None = None
    if dest_dir.exists():
        old = Path(tempfile.mkdtemp(prefix=f".old_{dest_dir.name}_", dir=dest_dir.parent))
        old.rmdir()
        dest_dir.rename(old)
    try:
        staging.rename(dest_dir)
    except OSError:
        if old is not None:
            old.rename(dest_dir)  # devolve a pasta antiga
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if old is not None:
        shutil.rmtree(old, ignore_errors=True)


def _legacy_partial(name: str, dests: Iterable[Path]) -> bool:
    """
    `name` é um parcial da versão anterior para um destes destinos?

    Só por uma versão (5.x; tirar depois): antes do PARTIAL_PREFIX, atomic_write usava
    `.tmp_<stem>_<8 do mkstemp><ext>` e o step 6 (compress) `<stem>.partial<ext>`. Um
    kill deixava esses arquivos para sempre (e `game.partial.chd` aparecia no ES-DE).
    Só o nome exato de um destino que o step vai gravar agora: um arquivo do usuário
    parecido (`Outro.partial.sav`) fica.
    """
    for dest in dests:
        if name == f"{dest.stem}.partial{dest.suffix}":
            return True
        head, tail = f".tmp_{dest.stem}_", dest.suffix
        middle = name[len(head) : len(name) - len(tail)]
        if (
            name.startswith(head)
            and name.endswith(tail)
            and len(name) == len(head) + 8 + len(tail)
            and all(c in _MKSTEMP_CHARS for c in middle)
        ):
            return True
    return False


# Letras do nome aleatório do tempfile.mkstemp (atomic_write da versão anterior).
_MKSTEMP_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_")


def remove_stale_partials(
    folder: Path, *, max_age_s: float = 3600.0, legacy_dests: Iterable[Path] = ()
) -> int:
    """
    Apaga arquivos parciais deste programa que sobraram de um processo morto.

    Só nomes que começam com `PARTIAL_PREFIX` (atomic_write e escrita em duas
    fases) e só em `folder`, sem entrar em subpastas: o step passa as pastas em que
    grava. Um arquivo modificado há menos de `max_age_s` pode ser de outra execução
    em andamento e fica. Link simbólico e pasta ficam.

    `legacy_dests`: os arquivos que o step grava em `folder`; os parciais deles com o
    nome da versão anterior também saem (ver `_legacy_partial`).
    """
    import time

    try:
        entries = list(os.scandir(folder))
    except (FileNotFoundError, NotADirectoryError):
        return 0
    dests = [d for d in legacy_dests if d.parent == folder]
    now = time.time()
    removed = 0
    for entry in entries:
        if not entry.name.startswith(PARTIAL_PREFIX) and not _legacy_partial(entry.name, dests):
            continue
        try:
            if (
                entry.is_file(follow_symlinks=False)
                and now - entry.stat(follow_symlinks=False).st_mtime > max_age_s
            ):
                Path(entry.path).unlink()
                removed += 1
        except OSError:
            continue
    return removed
