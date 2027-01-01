"""
Guarda de caminhos vindos da configuração (EVS-WO-001, T1).

Três funções, usadas por todo caminho que o usuário escreve:

- `resolve_user_path(base, raw)`: expande `~` e `$VAR`, junta caminhos relativos
  com `base` e resolve links simbólicos. Um caminho só tem um significado.
- `ensure_not_root(target)`: recusa `/` e a pasta home. Vale para qualquer pasta
  de entrada ou saída: elas podem ficar fora do `base_dir` (ex.: vídeos ou ROMs
  num HD externo), mas nunca podem ser a raiz do sistema ou a home inteira.
- `ensure_within(base, target)`: recusa um destino fora de `base` ou igual a
  `base`. Vale para pastas que um step apaga, esvazia ou recria.
- `walk_files(root)`: o único jeito de percorrer uma pasta do usuário (pula
  nomes ocultos abaixo da raiz, como a pasta de originais).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


class UnsafePathError(ValueError):
    """Um caminho do config aponta para um lugar que o programa não pode alterar."""

    def __init__(self, key: str, value: object, reason: str) -> None:
        self.key = key
        self.value = value
        self.reason = reason
        super().__init__(f"{key} = {value!r}: {reason}")


def resolve_user_path(base: Path, raw: str | Path) -> Path:
    """`~` e `$VAR` expandidos; relativo vira `base/raw`; links resolvidos."""
    p = Path(os.path.expandvars(str(raw))).expanduser()
    if not p.is_absolute():
        p = Path(base).expanduser() / p
    return p.resolve()


def ensure_not_root(target: Path, *, key: str = "path") -> Path:
    """Recusa `/` e a pasta home (depois de resolver links)."""
    resolved = Path(target).expanduser().resolve()
    if resolved == Path(resolved.anchor):
        raise UnsafePathError(key, str(target), "is the root of the file system")
    if resolved == Path.home().resolve():
        raise UnsafePathError(key, str(target), "is your full home folder")
    return resolved


def ensure_within(base: Path, target: Path, *, key: str = "path") -> Path:
    """Recusa `target` fora de `base` ou igual a `base` (depois de resolver links)."""
    resolved = ensure_not_root(target, key=key)
    base_resolved = Path(base).expanduser().resolve()
    if resolved == base_resolved:
        raise UnsafePathError(key, str(target), f"is the base folder ({base_resolved})")
    if base_resolved not in resolved.parents:
        raise UnsafePathError(
            key,
            str(target),
            (f"is not in the base folder ({base_resolved}); the step deletes this folder"),
        )
    return resolved


def walk_files(
    root: Path,
    *,
    recursive: bool = True,
    max_depth: int | None = None,
    include_hidden: bool = False,
    include_links: bool = False,
    on_skip: Callable[[Path], None] | None = None,
) -> Iterator[Path]:
    """
    Arquivos de uma pasta do usuário, em ordem (o varredor único, EVS-WO-004 T0).

    Pula todo nome que começa com `.` **abaixo** de `root` (pasta de originais,
    `.git`, arquivos ocultos); o caminho da própria `root` não conta (ex.:
    `~/.var/app/…`). Não entra em pasta que é link simbólico.

    `max_depth`: quantos níveis de subpasta abaixo de `root` (0 = só a pasta;
    None = sem limite). `recursive=False` é o mesmo que 0.

    Para conferir uma pasta inteira (ex.: um pacote): `include_hidden=True` não
    pula os nomes com `.`; `include_links=True` devolve também todo link simbólico
    (para arquivo, para pasta ou quebrado), sem segui-lo, para quem vai recusá-lo.

    `on_skip` recebe cada pasta em que a varredura não entra (oculta, link, abaixo de
    `max_depth` ou que não se consegue ler), para quem quer dizer ao usuário o que ficou de fora.
    """
    limit = 0 if not recursive else max_depth
    base_depth = len(Path(root).parts)

    def unreadable(exc: OSError) -> None:
        if on_skip is not None:
            on_skip(Path(exc.filename))

    for dirpath, dirnames, filenames in os.walk(root, onerror=unreadable):
        here = Path(dirpath)
        depth = len(here.parts) - base_depth
        keep = limit is None or depth < limit
        names = sorted([*filenames, *dirnames])  # link para pasta vem em dirnames
        shown = [d for d in dirnames if include_hidden or not d.startswith(".")]
        entered = sorted(shown) if keep else []
        if on_skip is not None:
            for name in sorted(dirnames):
                if name not in entered or (here / name).is_symlink():
                    on_skip(here / name)
        dirnames[:] = entered
        for name in names:
            path = here / name
            visible = include_hidden or not name.startswith(".")
            if visible and (path.is_file() or (include_links and path.is_symlink())):
                yield path
