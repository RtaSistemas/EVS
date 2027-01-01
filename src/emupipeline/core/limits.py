"""
Limites de tempo dos programas externos (D32).

Cada limite é um campo do config em minutos (0 = sem limite). Passou do limite, o
programa é morto; a mensagem diz qual limite foi e como mudar.
"""

from __future__ import annotations


def seconds(minutes: int) -> float | None:
    """O `timeout` de core.exec para um limite em minutos (0 → None: sem limite)."""
    return minutes * 60 or None


def exceeded(minutes: int, key: str) -> str:
    """O motivo, para o log: que limite passou e onde mudar (`key`: o campo do config)."""
    return f"passou do limite de {minutes} min e foi parado. Para mudar: {key} (0 = sem limite)"
