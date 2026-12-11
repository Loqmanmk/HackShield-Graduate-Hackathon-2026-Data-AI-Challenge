"""Settings loaded from the environment (pydantic-settings).

All thresholds and weights live here so that no logic module carries magic numbers.
"""

from __future__ import annotations

from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, model_validator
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
    doc_confidence_llm: float = Field(default=0.8, ge=0, le=1)
    """A field located by the LLM extractor (the value itself is re-parsed by our rules)."""

    # --- pipeline: extraction agents, by registry name, in execution order
    extraction_agents: tuple[str, ...] = (
        "form_agent",
        "document_agent",
        "attachment_agent",
        "image_agent",
    )

    # --- attachment agent: the file is there and hashed; nothing about its content is claimed
    attachment_confidence: float = Field(default=1.0, ge=0, le=1)

    # --- image agent: backend selection (ADR 0005)
    image_backend: Literal["heuristic", "yolo", "vlm"] = "heuristic"
    """`yolo` needs the trained weights; a backend that cannot load falls back to heuristic."""
    image_yolo_weights: str = "models/vehide-best.pt"
    """VehiDE-trained YOLO-seg weights (never committed), relative to the working directory.
    A str, not a Path: config is imported by the blind arbiter, which must not reach pathlib."""
    image_yolo_imgsz: int = Field(default=640, ge=32)
    image_yolo_min_conf: float = Field(default=0.25, ge=0, le=1)
    """Detections below this score are ignored."""
    image_yolo_no_detection_confidence: float = Field(default=0.6, ge=0, le=1)
    """Confidence in "no damage" when YOLO finds nothing: misses are common on small damage."""
    vehide_class_labels: dict[str, str] = {
        "mat_bo_phan": "missing_part",
        "rach": "tear",
        "mop_lom": "dent",
        "thung": "puncture",
        "vo_kinh": "broken_glass",
        "be_den": "broken_lamp",
        "tray_son": "scratch",
    }
    """VehiDE class names (Vietnamese) -> English damage types; unknown names pass through."""

    # --- image agent: rasterization and quality gate (calibration in docs/report-notes.md)
    image_max_side_px: int = Field(default=1600, ge=64)
    """Larger images are downscaled first: analysis cost stays bounded."""
    image_min_side_px: int = Field(default=64, ge=1)
    """Smaller than this on either side: too tiny to show damage."""
    image_min_contrast: float = Field(default=8.0, ge=0)
    """Grey-level standard deviation below this: an empty / flat image."""
    image_min_sharpness: float = Field(default=15.0, ge=0)
    """Laplacian variance below this: too blurry (sharp samples >= 318, blurred <= 2.1)."""
    image_quality_confidence: float = Field(default=1.0, ge=0, le=1)
    """Size, contrast and sharpness are measured, not inferred."""
    image_unreadable_confidence: float = Field(default=0.05, ge=0, le=1)

    # --- image agent: heuristic backend (offline fallback, deliberately weak)
    image_heuristic_confidence: float = Field(default=0.35, ge=0, le=1)
    image_heuristic_min_red: int = Field(default=140, ge=0, le=255)
    image_heuristic_red_margin: int = Field(default=60, ge=0, le=255)
    """A pixel is a damage highlight when red >= min_red and red - max(green, blue) >= margin."""
    image_heuristic_min_fraction: float = Field(default=0.005, ge=0, le=1)
    """Share of highlight pixels needed to report damage (damaged sample 0.021, intact 0.0)."""
    image_severity_moderate_fraction: float = Field(default=0.05, ge=0, le=1)
    image_severity_severe_fraction: float = Field(default=0.15, ge=0, le=1)
    """Damaged share of the frame at or above which severity is moderate / severe."""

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

    # --- fraud-risk bands and review threshold (ADR 0008 supersedes ADR 0003's 0.30 / 0.60)
    fraud_band_medium: float = Field(default=0.20, ge=0, le=1)
    """Must stay below the review threshold. With the current weights no score falls in
    [0.20, 0.25), so `medium` is unreachable for now (ADR 0008)."""
    fraud_review_threshold: float = Field(default=0.25, ge=0, le=1)
    """Also the `high` band. Selected on the seed-2026 validation holdout: best F1 among the
    thresholds that keep the 4 public cases right (ADR 0008). One strong signal (0.35) or a
    damage-location mismatch alone (0.25) now sends a claim to fraud review."""

    # --- arbiter (ADR 0004)
    arbiter_min_confidence: float = Field(default=0.7, ge=0, le=1)
    """Below this, the weakest evidence a decision rests on is too uncertain to automate."""
    fraud_medium_requires_review: bool = True
    """A medium fraud risk is never paid automatically: it goes to human review."""

    # --- claimant letter (Phase 12)
    letter_languages: tuple[Literal["en", "fr"], ...] = Field(default=("en", "fr"), min_length=1)
    """Letters drafted for every claim; the first one is the primary `letter` of the output."""

    # --- optional LLM layer (Phase 8). `none` = fully offline, the default.
    llm_provider: Literal[
        "none", "anthropic", "simulated_invalid_json", "simulated_unavailable"
    ] = Field(
        default="none", validation_alias=AliasChoices("VERICLAIM_LLM_PROVIDER", "LLM_PROVIDER")
    )
    """`simulated_*` are fault-injection providers used by the evaluation only."""
    llm_model: str = Field(
        default="claude-opus-5-5", validation_alias=AliasChoices("VERICLAIM_LLM_MODEL", "LLM_MODEL")
    )
    anthropic_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY")
    )
    """Optional: without it the SDK uses its own credential chain (env var, `ant auth login`)."""
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    """Regenerations after an invalid answer; then the rule-based path is used."""
    llm_effort: Literal["low", "medium", "high"] = "low"
    """Extraction and rephrasing are simple tasks: low effort keeps cost and latency down."""
    llm_max_tokens: int = Field(default=4000, ge=256)
    llm_timeout_s: float = Field(default=60.0, gt=0)
    llm_rewrite_letters: bool = True
    """With a real provider, rephrase the letter; the rewrite is re-validated (letter.py)."""
    llm_usd_per_mtok_input: float = Field(default=4.0, ge=0)
    llm_usd_per_mtok_output: float = Field(default=20.0, ge=0)
    """Defaults = claude-opus-5-5 list prices; change them with the model."""
    usd_to_eur: float = Field(default=0.92, gt=0)
    """Approximate conversion for the cost-per-claim metric; set your own rate."""

    @model_validator(mode="after")
    def _bands_ordered(self) -> Settings:
        """low < medium < high: a medium band at or above the threshold would be empty."""
        if self.fraud_band_medium >= self.fraud_review_threshold:
            raise ValueError("fraud_band_medium must be below fraud_review_threshold")
        return self
