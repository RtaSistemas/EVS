"""
Guarda de caminhos vindos do config.yaml (EVS-WO-001, T1).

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
    from collections.abc import Iterator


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


def ensure_not_root(target: Path, *, key: str = "caminho") -> Path:
    """Recusa `/` e a pasta home (depois de resolver links)."""
    resolved = Path(target).expanduser().resolve()
    if resolved == Path(resolved.anchor):
        raise UnsafePathError(key, str(target), "é a raiz do sistema de arquivos")
    if resolved == Path.home().resolve():
        raise UnsafePathError(key, str(target), "é a sua pasta home inteira")
    return resolved


def ensure_within(base: Path, target: Path, *, key: str = "caminho") -> Path:
    """Recusa `target` fora de `base` ou igual a `base` (depois de resolver links)."""
    resolved = ensure_not_root(target, key=key)
    base_resolved = Path(base).expanduser().resolve()
    if resolved == base_resolved:
        raise UnsafePathError(key, str(target), f"é a própria pasta base ({base_resolved})")
    if base_resolved not in resolved.parents:
        raise UnsafePathError(
            key, str(target), f"fica fora da pasta base ({base_resolved}); o step apaga esta pasta"
        )
    return resolved


def walk_files(
    root: Path, *, recursive: bool = True, max_depth: int | None = None
) -> Iterator[Path]:
    """
    Arquivos de uma pasta do usuário, em ordem (o varredor único, EVS-WO-004 T0).

    Pula todo nome que começa com `.` **abaixo** de `root` (pasta de originais,
    `.git`, arquivos ocultos); o caminho da própria `root` não conta (ex.:
    `~/.var/app/…`). Não entra em pasta que é link simbólico.

    `max_depth`: quantos níveis de subpasta abaixo de `root` (0 = só a pasta;
    None = sem limite). `recursive=False` é o mesmo que 0.
    """
    limit = 0 if not recursive else max_depth
    base_depth = len(Path(root).parts)
    for dirpath, dirnames, filenames in os.walk(root):
        depth = len(Path(dirpath).parts) - base_depth
        keep = limit is None or depth < limit
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".")) if keep else []
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if not name.startswith(".") and path.is_file():
                yield path


def output_problem(src: Path, out: Path, *, key: str) -> str | None:
    """
    O problema de uma pasta de saída que é a entrada ou fica acima dela, ou None.

    O step ignora tudo que está dentro da saída (para não reprocessar o próprio
    resultado); se a entrada fica dentro da saída, toda imagem seria ignorada.
    """
    src, out = Path(src).resolve(), Path(out).resolve()
    if not src.is_relative_to(out):
        return None
    return (
        f"{key} ({out}) contém a pasta de entrada ({src}): toda imagem "
        "seria tratada como saída e ignorada. Use uma pasta separada, ex.: "
        f"{src.parent / (src.name + '_saida')}"
    )
