"""Money formatting shared by agents, arbiter and letter (no file access: arbiter-safe)."""

from __future__ import annotations


def format_eur(amount: float) -> str:
    """'1850' rather than '1850.0' in human-readable claims."""
    return str(int(amount)) if float(amount).is_integer() else f"{amount:.2f}"
