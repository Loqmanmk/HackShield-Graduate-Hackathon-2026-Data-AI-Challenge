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

    # --- pipeline: extraction agents, by registry name, in execution order
    extraction_agents: tuple[str, ...] = ("form_agent", "document_agent", "attachment_agent")

    # --- attachment agent: the file is there and hashed; nothing about its content is claimed
    attachment_confidence: float = Field(default=1.0, ge=0, le=1)

    # --- contract agent
    contract_top_k: int = Field(default=3, ge=1)
    """Clauses marked `retrieved` (all clauses are still stored, so all stay citable)."""
    contract_confidence: float = Field(default=1.0, ge=0, le=1)
    """Clause text is copied verbatim from the contract."""

    # --- coverage: declared incident type -> policy coverage key (unmapped type = not covered)
    incident_coverage_map: dict[str, str] = {
        "collision": "collision_damage",
        "theft": "theft",
        "glass_breakage": "glass",
    }

    # --- cross-checks shared by consistency and fraud (declared / estimate amount ratio)
    amount_ratio_mild: float = Field(default=1.5, gt=1)
    """At or above: amounts disagree enough to need a look (ambiguous / mild signal)."""
    amount_ratio_strong: float = Field(default=3.0, gt=1)
    """At or above: amounts contradict each other (inconsistent / strong signal)."""

    # --- fraud-risk signal weights (score = clipped sum); see ADR 0003 for the rationale
    fraud_weight_amount_mismatch_mild: float = Field(default=0.15, ge=0, le=1)
    fraud_weight_amount_mismatch_strong: float = Field(default=0.35, ge=0, le=1)
    fraud_weight_estimate_before_incident: float = Field(default=0.35, ge=0, le=1)
    fraud_weight_damage_location_mismatch: float = Field(default=0.25, ge=0, le=1)
    fraud_weight_vague_description: float = Field(default=0.15, ge=0, le=1)
    fraud_weight_recent_policy_start: float = Field(default=0.15, ge=0, le=1)
    fraud_weight_late_declaration: float = Field(default=0.10, ge=0, le=1)
    fraud_weight_duplicate_document: float = Field(default=0.15, ge=0, le=1)

    # --- fraud-signal triggers
    recent_policy_days: int = Field(default=30, ge=0)
    late_declaration_days: int = Field(default=30, ge=0)
    vague_min_words: int = Field(default=3, ge=0)
    hedge_words: tuple[str, ...] = (
        "alleged", "allegedly", "supposedly", "apparently", "presumably", "unclear",
        "unknown", "maybe", "pretendu", "pretendue", "pretendument", "suppose", "supposee",
        "soi-disant", "peut-etre",
    )  # fmt: skip
    """Accent-free, lower-case; matched on whole words of the normalized description."""

    # --- fraud-risk bands and review threshold
    fraud_band_medium: float = Field(default=0.30, ge=0, le=1)
    fraud_review_threshold: float = Field(default=0.60, ge=0, le=1)
    """Also the `high` band: one strong signal (0.35) alone is not enough for fraud review."""

    # --- arbiter (ADR 0004)
    arbiter_min_confidence: float = Field(default=0.7, ge=0, le=1)
    """Below this, the weakest evidence a decision rests on is too uncertain to automate."""
    fraud_medium_requires_review: bool = True
    """A medium fraud risk is never paid automatically: it goes to human review."""
