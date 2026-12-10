"""Settings loaded from the environment (pydantic-settings).

All thresholds and weights live here so that no logic module carries magic numbers.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Tunable knobs, overridable with `VERICLAIM_<FIELD>` env vars.

    Injected through constructors (never read globally) so tests can pass their own values.
    """

    model_config = SettingsConfigDict(
        env_prefix="VERICLAIM_", env_file=".env", extra="ignore", frozen=True
    )

    # --- intake: attachment classification by file extension (lower-case, with dot)
    image_extensions: frozenset[str] = frozenset({".svg", ".png", ".jpg", ".jpeg", ".webp", ".bmp"})
    document_extensions: frozenset[str] = frozenset({".txt", ".pdf"})

    # --- form agent: values copied from the structured form are certain
    form_confidence: float = Field(default=1.0, ge=0, le=1)

    # --- document agent
    doc_confidence_labelled: float = Field(default=0.95, ge=0, le=1)
    """A field found next to an explicit label ("Montant total TTC: ...")."""
    doc_confidence_no_currency: float = Field(default=0.6, ge=0, le=1)
    """An amount found without a currency: the number is right, its unit is a guess."""
    doc_confidence_read: float = Field(default=1.0, ge=0, le=1)
    """The document itself was opened and has a usable text layer."""
    doc_confidence_unreadable: float = Field(default=0.05, ge=0, le=1)
    """Placeholder evidence for a document that could not be read: present, but useless."""
    doc_min_text_chars: int = Field(default=20, ge=0)
    """Below this many non-blank characters a document is treated as low quality."""

    # --- contract agent
    contract_top_k: int = Field(default=3, ge=1)
    """Clauses marked `retrieved` (all clauses are still stored, so all stay citable)."""
    contract_confidence: float = Field(default=1.0, ge=0, le=1)
    """Clause text is copied verbatim from the contract."""
