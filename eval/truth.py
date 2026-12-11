"""One ground-truth shape for both evaluated sets (holdout labels, public expected results).

Adapter: the holdout's rich `HoldoutLabel` and the public `expected-results.json` rows become
the same `CaseTruth`, so scoring has one code path. What a set does not state stays None and
is not scored (the public set has no extraction truth and no eligible amount).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from eval.holdout_labels import ExpectedFields, HoldoutLabel, load_labels


class CaseTruth(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    claim_id: str
    category: str
    difficulty: str
    expected_decision: str
    expected_route: str
    expected_fraud_risk: str | None
    suspicious: bool
    required_citations: tuple[str, ...]
    expected_eligible_eur: float | None = None
    expected_fields: ExpectedFields | None = None
    simulation: dict[str, str] | None = None
    perturbation_of: str | None = None
    rationale: str = ""

    @property
    def simulation_key(self) -> str | None:
        """A stable name for the degradation, e.g. `image_backend=yolo_missing_weights`."""
        if not self.simulation:
            return None
        return ",".join(f"{k}={v}" for k, v in sorted(self.simulation.items()))


def from_label(label: HoldoutLabel) -> CaseTruth:
    return CaseTruth(
        claim_id=label.claim_id,
        category=label.category,
        difficulty=label.difficulty,
        expected_decision=label.expected_decision,
        expected_route=label.expected_route,
        expected_fraud_risk=label.expected_fraud_risk,
        suspicious=label.suspicious,
        required_citations=label.required_citations,
        expected_eligible_eur=label.expected_eligible_eur,
        expected_fields=label.expected_fields,
        simulation=label.simulation,
        perturbation_of=label.perturbation_of,
        rationale=label.rationale,
    )


def from_public(row: dict[str, Any]) -> CaseTruth:
    """The public set states a fraud risk, not an injected pattern: `high` counts as one."""
    return CaseTruth(
        claim_id=row["claim_id"],
        category="public",
        difficulty="dev",
        expected_decision=row["coverage_decision"],
        expected_route=row["route"],
        expected_fraud_risk=row.get("fraud_risk"),
        suspicious=row.get("fraud_risk") == "high",
        required_citations=tuple(row.get("required_citations", ())),
        rationale="Public ground truth (expected-results.json).",
    )


def load_holdout_truths(labels_path: Path) -> dict[str, CaseTruth]:
    return {claim_id: from_label(label) for claim_id, label in load_labels(labels_path).items()}


def load_public_truths(expected_path: Path) -> dict[str, CaseTruth]:
    rows: list[dict[str, Any]] = json.loads(expected_path.read_text(encoding="utf-8"))
    return {row["claim_id"]: from_public(row) for row in rows}
