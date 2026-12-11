"""Scoring sections on hand-built outcomes (no pipeline run): each definition is pinned."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from eval.holdout_labels import ExpectedFields
from eval.runner import CaseOutcome
from eval.scoring import (
    citation_metrics,
    decision_metrics,
    degradation_metrics,
    eligible_amount_metrics,
    extraction_metrics,
    fraud_metrics,
    routing_metrics,
)
from eval.truth import CaseTruth
from tests.factories import claim_evidences, ev
from vericlaim.orchestrator import ClaimResult
from vericlaim.schemas import Consistency, Decision, EvidenceStore, FraudAssessment

CLAUSES = [ev(f"ev-contract-c-0{i}", "contract", clause_id=f"C-0{i}") for i in range(1, 6)]


def _truth(**overrides: Any) -> CaseTruth:
    fields: dict[str, Any] = {
        "claim_id": "CLM-T-1", "category": "covered", "difficulty": "easy",
        "expected_decision": "covered", "expected_route": "automatic",
        "expected_fraud_risk": "low", "suspicious": False,
        "required_citations": ("C-01", "C-05"), "expected_eligible_eur": 1550.0,
        "rationale": "Clean collision (C-01, C-05).",
    }  # fmt: skip
    fields.update(overrides)
    return CaseTruth(**fields)


def _outcome(truth: CaseTruth, evidences: list[Any] | None = None, **decision: Any) -> CaseOutcome:
    score = decision.pop("fraud_score", 0.0)
    fields: dict[str, Any] = {
        "claim_id": truth.claim_id, "decision": "covered", "route": "automatic",
        "fraud_score": score, "fraud_risk": "low", "eligible_amount_eur": 1550.0,
        "citations": ["C-01", "C-05"], "confidence": 0.9, "needs_human_review": False,
        "explanation": "Covered (C-01, C-05).",
    }  # fmt: skip
    fields.update(decision)
    store = EvidenceStore(
        claim_id=truth.claim_id,
        evidences=[*(evidences if evidences is not None else claim_evidences()), *CLAUSES],
        fraud=FraudAssessment(score=score, risk_level="low"),
        consistency=Consistency(status="consistent"),
    )
    result = ClaimResult(decision=Decision(**fields), store=store, letter=None)
    return CaseOutcome(truth=truth, result=result)


def _review(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "decision": "undetermined", "route": "human_review", "needs_human_review": True,
        "eligible_amount_eur": None, "citations": ["C-03"],
    }  # fmt: skip
    base.update(kw)
    return base


def test_decision_and_route_accuracy_with_confusion() -> None:
    right = _outcome(_truth())
    wrong = _outcome(_truth(claim_id="CLM-T-2", difficulty="hard"), **_review())
    section = decision_metrics([right, wrong])
    assert section["accuracy"] == 0.5
    assert section["confusion_matrix"]["covered"]["undetermined"] == 1
    assert section["by_difficulty"]["hard"]["accuracy"] == 0.0
    routes = routing_metrics([right, wrong])
    assert routes["human_review_rate"] == 0.5
    assert routes["per_route"]["automatic"]["recall"] == 0.5


def test_citation_to_a_missing_clause_is_counted_invalid() -> None:
    no_c05 = [*claim_evidences()]
    outcome = _outcome(_truth(), evidences=no_c05, citations=["C-01", "ev-unknown-thing"])
    section = citation_metrics([outcome])
    assert section["invalid_citation_rate"] == 1.0
    assert section["invalid_citation_claims"] == ["CLM-T-1"]


def test_missing_required_clause_does_not_support_the_conclusion() -> None:
    outcome = _outcome(_truth(), citations=["C-01"])
    section = citation_metrics([outcome])
    assert section["invalid_citation_rate"] == 0.0
    assert section["supports_conclusion_rate"] == 0.0


def test_fraud_false_positive_and_false_negative() -> None:
    flagged_clean = _outcome(_truth(), fraud_score=0.7)
    missed = _outcome(_truth(claim_id="CLM-T-2", suspicious=True), fraud_score=0.2)
    caught = _outcome(_truth(claim_id="CLM-T-3", suspicious=True), fraud_score=0.65)
    section = fraud_metrics([flagged_clean, missed, caught], threshold=0.6)
    by_score = section["by_score"]
    assert (by_score["tp"], by_score["fp"], by_score["fn"]) == (1, 1, 1)
    assert section["scores_suspicious"] == [0.2, 0.65]
    assert section["sweep"][0]["recall"] == 1.0


def test_eligible_amount_mismatch_is_listed() -> None:
    outcome = _outcome(_truth(), eligible_amount_eur=1500.0)
    section = eligible_amount_metrics([outcome])
    assert section["exact_rate"] == 0.0
    assert section["mismatches"][0]["got"] == 1500.0


def test_extraction_field_accuracy_reads_the_store() -> None:
    fields = ExpectedFields(
        estimate_amount_eur=1850.0, estimate_date=date(2026, 11, 19),
        estimate_reference="DEV-1", estimate_zone="Pare-choc avant", image_damage=(True, None),
    )  # fmt: skip
    evidences = [
        *claim_evidences(),
        ev("ev-pdf-estimate-reference", "pdf", reference="DEV-1"),
        ev("ev-img-a-damage", "image", damage_present=False),
    ]
    # claim_evidences' zone evidence has zone "z": a miss; its date is 2026-11-18: a miss.
    outcome = _outcome(_truth(expected_fields=fields), evidences=evidences)
    section = extraction_metrics([outcome])
    accuracy = {name: f["accuracy"] for name, f in section["fields"].items()}
    assert accuracy == {
        "estimate_amount_eur": 1.0, "estimate_date": 0.0, "estimate_reference": 1.0,
        "estimate_zone": 0.0, "image_damage": 0.0,
    }  # fmt: skip
    assert section["micro_accuracy"] == pytest.approx(2 / 5)


def test_degradation_groups_by_unavailable_component() -> None:
    no_doc = _truth(
        category="missing_evidence", expected_decision="undetermined",
        expected_route="human_review", required_citations=("C-03",),
        expected_eligible_eur=None, expected_fields=ExpectedFields(image_damage=(True,)),
        rationale="Estimate removed: missing evidence (C-03).",
    )  # fmt: skip
    model = _truth(claim_id="CLM-T-2", simulation={"llm": "unavailable"})
    section = degradation_metrics([_outcome(no_doc, **_review()), _outcome(model)])
    assert section["by_component"]["document"]["route_accuracy"] == 1.0
    assert section["by_component"]["model"]["n"] == 1
    assert section["cases"][1]["condition"] == "llm=unavailable"
