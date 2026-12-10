"""Shared damage-zone vocabulary (FR/EN) and text normalization.

One place maps free-text zone wording to canonical tags, so the document agent, the image
agent and the consistency checks compare like with like.
"""

from __future__ import annotations

import re
import unicodedata

# Canonical tag -> keywords (already accent-free, lower-case). Word-boundary matched.
ZONE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "front": ("avant", "front", "capot", "hood", "bonnet"),
    "rear": ("arriere", "rear", "back", "coffre", "trunk", "hayon"),
    "left": ("gauche", "left"),
    "right": ("droite", "droit", "right"),
    "side": ("lateral", "laterale", "side", "portiere", "door", "aile", "wing", "fender"),
}

_KEYWORD_RES: dict[str, re.Pattern[str]] = {
    tag: re.compile(r"\b(?:" + "|".join(re.escape(k) for k in words) + r")\b")
    for tag, words in ZONE_KEYWORDS.items()
}


def normalize_text(text: str) -> str:
    """Strip accents and case-fold, so 'Arrière' and 'arriere' match the same rule."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.casefold()


def zone_tags(text: str) -> list[str]:
    """Canonical zone tags mentioned in `text`, in a stable (vocabulary) order."""
    normalized = normalize_text(text)
    return [tag for tag, pattern in _KEYWORD_RES.items() if pattern.search(normalized)]
