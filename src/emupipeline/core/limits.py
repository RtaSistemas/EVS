"""
Time limits of the external programs (D32).

Each limit is a field of the config in minutes (0 = no limit). After the limit, the program is
killed; the message tells which limit it was and how to change it.
"""

from __future__ import annotations


def seconds(minutes: int) -> float | None:
    """The `timeout` of core.exec for a limit in minutes (0 → None: no limit)."""
    return minutes * 60 or None


def exceeded(minutes: int, key: str) -> str:
    """The reason, for the log: which limit it was and where to change it (`key`: the field of the
    config)."""
    return (
        f"it took more than the limit of {minutes} min and was stopped. To change the "
        f"limit: {key} (0 = no limit)"
    )
