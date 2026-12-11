"""Ground-truth labels of the holdout set (written by make_holdout, read by evaluate).

Labels state what the brief and the contract say *should* happen for each scenario. They are
written by hand per scenario and never derived from a pipeline run: otherwise the holdout
would only measure the pipeline against itself.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Difficulty = Literal["easy", "borderline", "hard"]
DecisionLabel = Literal["covered", "not_covered", "undetermined"]
RouteLabel = Literal["automatic", "human_review", "fraud_review"]
FraudRiskLabel = Literal["low", "medium", "high", "unknown"]
ClauseId = Literal["C-01", "C-02", "C-03", "C-04", "C-05"]


class ExpectedFields(BaseModel):
    """What is really written in the generated attachments: the truth for extraction accuracy.

    Copied from the generator's own specs, so it states the file content, not a pipeline
    reading. A field is None when the file does not carry it (no estimate, corrupt or
    unsupported bytes, a table layout without a zone line): such a field is not scored.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    estimate_amount_eur: float | None = Field(default=None, ge=0)
    estimate_date: date | None = None
    estimate_reference: str | None = None
    estimate_zone: str | None = None
    """The zone wording exactly as printed in the estimate (FR or EN)."""
    image_damage: tuple[bool | None, ...] = ()
    """Per image, in attachment order: damage drawn or not; None when unscorable (blur, HEIC)."""


class HoldoutLabel(BaseModel):
    """The expected outcome of one holdout claim, plus why it is expected."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    claim_id: str = Field(pattern=r"^CLM-H[OT]-\d{3}$")
    """HO = validation set (seed 2026), HT = test set (seed 2027): ADR 0008."""
    category: str = Field(min_length=1)
    difficulty: Difficulty
    expected_decision: DecisionLabel
    expected_route: RouteLabel
    expected_fraud_risk: FraudRiskLabel | None = None
    """Only set when the scenario fixes it (missing estimate -> unknown); else not scored."""
    suspicious: bool
    """Ground truth for fraud precision/recall: a fraud pattern was injected on purpose."""
    required_citations: tuple[ClauseId, ...]
    expected_eligible_eur: float | None = Field(default=None, ge=0)
    perturbation_of: str | None = None
    simulation: dict[str, str] | None = None
    """Degraded-runtime condition to apply at evaluation time (model or LLM unavailable)."""
    expected_fields: ExpectedFields | None = None
    """Extraction ground truth (generator v2+)."""
    rationale: str = Field(min_length=10)

    @model_validator(mode="after")
    def _coherent(self) -> HoldoutLabel:
        automatic = self.expected_route == "automatic"
        if automatic == (self.expected_decision == "undetermined"):
            raise ValueError("automatic route <=> a covered / not_covered decision")
        if (self.expected_eligible_eur is not None) != (self.expected_decision == "covered"):
            raise ValueError("an eligible amount is expected exactly for covered claims")
        return self


def load_labels(path: Path) -> dict[str, HoldoutLabel]:
    """Labels indexed by claim id."""
    raw: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    labels = [HoldoutLabel.model_validate(item) for item in raw]
    return {label.claim_id: label for label in labels}
