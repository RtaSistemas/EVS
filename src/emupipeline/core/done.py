"""
O que cada step já produziu (EVS-WO-005 T2).

Com o trabalho feito no lugar (uma pasta por mídia), a próxima execução acha o
resultado da anterior e o processaria de novo (uma ampliação 2× viraria 4×).
Aqui fica, por step, o SHA-256 de cada arquivo produzido e a chave das
configurações usadas. Arquivo com o mesmo conteúdo e as mesmas configurações é
pulado; arquivo mudado (pelo usuário) ou configuração nova roda de novo.

A chave é o conteúdo, não o caminho: mover ou renomear não faz reprocessar.
Perguntar nunca cria o banco (simular e auditar não gravam nada).

Linhagem: quando outro step grava o arquivo no lugar (preset depois do upscale,
WebP depois do normalize), o conteúdo novo herda os registros do anterior
(`inherit`, chamado por `BaseProcessor.replace_in_place`). Sem isso, o upscale via
uma imagem "nova" e a ampliava outra vez. Sem chave, `is_done` pergunta se o
arquivo descende de um resultado do step com qualquer configuração.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from emupipeline.core import state
from emupipeline.core.hashing import file_sha256, text_sha256

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


def settings_key(settings: Mapping[str, Any]) -> str:
    """Chave curta das configurações que mudam o resultado (ordem não importa; Path vira texto)."""
    return text_sha256(json.dumps(settings, sort_keys=True, default=str))[:16]


def is_done(base_dir: Path, step: str, path: Path, key: str | None) -> bool:
    """
    `path` é um resultado de `step` com estas configurações? Não cria o banco.

    `key=None`: com qualquer configuração (o upscale nunca amplia o que já ampliou).
    """
    if not path.is_file() or not state.state_path(base_dir).exists():
        return False
    digest = file_sha256(path)  # fora da conexão: hashear é o lento
    with state.peek(base_dir) as conn:
        if conn is None:
            return False
        if key is None:
            row = conn.execute(
                "SELECT 1 FROM produced WHERE step = ? AND sha256 = ?", (step, digest)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT 1 FROM produced WHERE step = ? AND sha256 = ? AND settings = ?",
                (step, digest, key),
            ).fetchone()
    return row is not None


def mark_done(base_dir: Path, step: str, path: Path, key: str) -> None:
    """Registra `path` como resultado de `step` com estas configurações."""
    if not step.strip():
        raise ValueError("step vazio: diga qual step produziu o arquivo")
    digest = file_sha256(path)  # fora da trava: as outras threads seguem enquanto hasheia
    with state.connect(base_dir) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO produced (step, sha256, settings) VALUES (?, ?, ?)",
            (step, digest, key),
        )


def tracked_sha256(base_dir: Path, path: Path) -> str | None:
    """SHA-256 de `path` se pode haver registros dele; senão None, sem ler.

    Sem banco, ou com um banco sem registro nenhum (a lixeira o cria no primeiro
    descarte; o optimize nunca registra), não há o que herdar: um vídeo de GBs não é
    lido só para não achar nada. A consulta é um `SELECT 1 … LIMIT 1`.
    """
    if not state.state_path(base_dir).exists():
        return None
    with state.peek(base_dir) as conn:
        if conn is None or conn.execute("SELECT 1 FROM produced LIMIT 1").fetchone() is None:
            return None
    return file_sha256(path)


def has_records(base_dir: Path, sha256: str) -> bool:
    """O conteúdo `sha256` tem registro de algum step? Não lê arquivo nem cria o banco."""
    if not state.state_path(base_dir).exists():
        return False
    with state.peek(base_dir) as conn:
        if conn is None:
            return False
        row = conn.execute("SELECT 1 FROM produced WHERE sha256 = ? LIMIT 1", (sha256,)).fetchone()
    return row is not None


def inherit(base_dir: Path, parent_sha256: str, child: Path) -> None:
    """
    `child` (o conteúdo novo de um arquivo gravado no lugar) herda os registros do anterior.

    Todos os steps e configurações do conteúdo `parent_sha256` passam a valer para
    `child`. Sem banco, não há o que herdar e nada é criado.
    """
    if not state.state_path(base_dir).exists():
        return
    digest = file_sha256(child)  # fora da trava
    with state.connect(base_dir) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO produced (step, sha256, settings) "
            "SELECT step, ?, settings FROM produced WHERE sha256 = ?",
            (digest, parent_sha256),
        )
