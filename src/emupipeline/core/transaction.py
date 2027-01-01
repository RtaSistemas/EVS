"""
Isolamento transacional para operações de escrita.

Dois mecanismos:

  StagingTransaction  → múltiplos arquivos escritos em staging,
                        commit atômico move todos para destino.
                        Falha = rollback automático, destino intocado.

  atomic_write()      → context manager para arquivo único,
                        mais simples quando só um arquivo é gerado.

Limitação: rename atômico só funciona no mesmo filesystem.
Cross-device (ex: staging em /tmp, destino em /mnt/externo) usa
cópia + verificação + deleção como fallback.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import stat
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from emupipeline.core.hashing import file_sha256

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable


# Começo do nome de todo arquivo parcial do programa (atomic_write, escrita em duas fases).
PARTIAL_PREFIX = ".emupipeline-partial-"
# Maior nome de arquivo (bytes) no Linux (ext4, btrfs, xfs…).
NAME_MAX = 255
_MAX_SUFFIX = 32


# Pasta de preparo (mkdtemp: 8 caracteres). ".txn_": o nome até a 5.0.
_STAGING_NAME = re.compile(r"\.(?:emupipeline-txn-|txn_)[a-z0-9_]{8}")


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
        # O que uma execução morta (kill, queda de energia) deixou: só há uma por vez (runlock).
        for old in self._dest_dir.iterdir():
            if _STAGING_NAME.fullmatch(old.name) and old.is_dir() and not old.is_symlink():
                shutil.rmtree(old, ignore_errors=True)
        self._staging = Path(tempfile.mkdtemp(prefix=".emupipeline-txn-", dir=self._dest_dir))
        return self

    def __exit__(self, exc_type: type | None, *_: object) -> None:
        if not self._committed:
            self.rollback()
        # Retorna None: não suprime exceções.

    def stage_path(self, filename: str) -> Path:
        """Retorna caminho dentro do staging para escrita."""
        if self._staging is None:
            raise RuntimeError("invalid internal state: self._staging is None")
        staged = self._staging / filename
        final = self._dest_dir / filename
        self._staged.append((staged, final))
        return staged

    def commit(self) -> None:
        """Move todos arquivos staged para destino final."""
        if self._staging is None:
            raise RuntimeError("invalid internal state: self._staging is None")

        for staged, final in self._staged:
            if not staged.exists():
                continue
            if self._verify and staged.stat().st_size == 0:
                raise ValueError(f"The staged file is empty, the commit stops: {staged.name}")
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


def _legacy_partial(name: str, dests: Iterable[Path]) -> bool:
    """
    `name` é um parcial da versão anterior para um destes destinos?

    Só por uma versão (5.x; tirar depois): antes do PARTIAL_PREFIX, atomic_write usava
    `.tmp_<stem>_<8 do mkstemp><ext>` e o step convert_webp (compress) `<stem>.partial<ext>`. Um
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
