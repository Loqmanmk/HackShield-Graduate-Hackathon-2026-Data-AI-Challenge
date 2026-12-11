"""Blind arbiter: ordered rule table over an EvidenceStore, first match wins.

Each rule gets a positive and a negative test; ordering tests pin down which rule wins
when several apply (e.g. not covered beats inconsistent, missing evidence beats fraud).
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.factories import claim_evidences, ev
from vericlaim.arbiter import RULES, decide
from vericlaim.config import Settings
from vericlaim.schemas import (
    ACCUSATORY_RE,
    Consistency,
    Evidence,
    EvidenceStore,
    FraudAssessment,
    FraudSignal,
)

SETTINGS = Settings()
CLAUSES = [ev(f"ev-contract-c-0{n}", "contract", clause_id=f"C-0{n}") for n in range(1, 6)]


def _store(
    evidences: list[Evidence],
    *,
    score: float = 0.0,
    risk: str = "low",
    status: str = "consistent",
    issues: tuple[str, ...] = (),
    signals: tuple[FraudSignal, ...] = (),
) -> EvidenceStore:
    return EvidenceStore(
        claim_id="CLM-TEST-001",
        evidences=[*evidences, *CLAUSES],
        fraud=FraudAssessment(
            score=score,
            signals=[s.reason for s in signals],
            risk_level=risk,  # type: ignore[arg-type]
            signal_details=list(signals),
        ),
        consistency=Consistency(status=status, issues=list(issues)),  # type: ignore[arg-type]
    )


def _normal(**overrides: Any) -> list[Evidence]:
    return claim_evidences(**{"images": 1, **overrides})


def _with_confidence(evidences: list[Evidence], evidence_id: str, value: float) -> list[Evidence]:
    return [
        e.model_copy(update={"confidence": value}) if e.evidence_id == evidence_id else e
        for e in evidences
    ]


def _clauses(citations: list[str]) -> set[str]:
    return {c for c in citations if c.startswith("C-")}


# ------------------------------------------------------------------ rule 7: covered


def test_normal_claim_is_covered_with_deductible_applied() -> None:
    decision = decide(_store(_normal()), SETTINGS)
    assert (decision.decision, decision.route) == ("covered", "automatic")
    assert decision.eligible_amount_eur == 1550
    assert _clauses(decision.citations) == {"C-01", "C-05"}
    assert {"ev-pdf-estimate-amount", "ev-policy-deductible"} <= set(decision.citations)
    assert decision.needs_human_review is False
    assert decision.confidence == 1.0
    assert "1550" in decision.explanation


def test_eligible_uses_the_lower_of_declared_and_estimate() -> None:
    decision = decide(_store(_normal(declared=1000, estimate=1200)), SETTINGS)
    assert decision.eligible_amount_eur == 700


def test_eligible_never_negative() -> None:
    decision = decide(_store(_normal(declared=200, estimate=200)), SETTINGS)
    assert decision.decision == "covered"
    assert decision.eligible_amount_eur == 0


def test_eligible_without_declared_amount_uses_estimate() -> None:
    decision = decide(_store(_normal(declared=None)), SETTINGS)
    assert decision.eligible_amount_eur == 1550


# ----------------------------------------------------------- rule 1: unreadable


def test_unreadable_estimate_goes_to_human_review() -> None:
    evidences = [*_normal(estimate=None), ev("ev-pdf-estimate-unreadable", "pdf")]
    decision = decide(_store(evidences), SETTINGS)
    assert (decision.decision, decision.route) == ("undetermined", "human_review")
    assert _clauses(decision.citations) == {"C-03"}
    assert "ev-pdf-estimate-unreadable" in decision.citations


def test_estimate_without_usable_amount_is_unreadable_not_missing() -> None:
    decision = decide(_store(_normal(estimate=None)), SETTINGS)
    assert decision.route == "human_review"
    assert "ev-pdf-estimate-document" in decision.citations


@pytest.mark.parametrize(
    "dropped",
    [
        {"incident_date": None},
        {"incident_type": None},
        {"policy_from": None},
        {"coverage": None},
        {"deductible": None},
    ],
)
def test_missing_basis_fact_goes_to_human_review(dropped: dict[str, None]) -> None:
    decision = decide(_store(_normal(**dropped)), SETTINGS)
    assert (decision.decision, decision.route) == ("undetermined", "human_review")
    assert _clauses(decision.citations) == {"C-03"}


# ---------------------------------------------------------- rule 2: policy period


def test_incident_outside_policy_period_is_not_covered() -> None:
    decision = decide(_store(_normal(policy_from="2026-12-01")), SETTINGS)
    assert (decision.decision, decision.route) == ("not_covered", "automatic")
    assert _clauses(decision.citations) == {"C-01"}
    assert {"ev-form-incident-date", "ev-policy-dates"} <= set(decision.citations)


def test_incident_on_first_policy_day_is_inside() -> None:
    decision = decide(_store(_normal(policy_from="2026-11-17")), SETTINGS)
    assert decision.decision == "covered"


# -------------------------------------------------------- rule 3: type not covered


def test_uncovered_incident_type_is_not_covered() -> None:
    decision = decide(_store(_normal(incident_type="mechanical_failure")), SETTINGS)
    assert (decision.decision, decision.route) == ("not_covered", "automatic")
    assert _clauses(decision.citations) == {"C-02"}
    assert decision.eligible_amount_eur is None


def test_type_covered_by_another_policy_key_is_not_rule_3() -> None:
    decision = decide(_store(_normal(incident_type="theft")), SETTINGS)
    assert decision.decision == "covered"


def test_not_covered_beats_inconsistency_and_missing_image() -> None:
    """004-like: the estimate predates the incident, no image, but nothing is payable."""
    evidences = claim_evidences(incident_type="mechanical_failure")
    decision = decide(_store(evidences, status="inconsistent"), SETTINGS)
    assert (decision.decision, decision.route) == ("not_covered", "automatic")
    assert _clauses(decision.citations) == {"C-02"}


# ------------------------------------------------------ rule 4: missing evidence


def test_missing_estimate_goes_to_human_review_not_fraud() -> None:
    evidences = _normal(estimate=None, estimate_sha=None, estimate_date=None, estimate_zones=None)
    decision = decide(_store(evidences, risk="unknown", status="ambiguous"), SETTINGS)
    assert (decision.decision, decision.route) == ("undetermined", "human_review")
    assert _clauses(decision.citations) == {"C-03"}
    assert decision.fraud_risk == "unknown"
    assert "does not indicate fraud" in decision.explanation


def test_missing_image_goes_to_human_review() -> None:
    decision = decide(_store(claim_evidences(images=0)), SETTINGS)
    assert decision.route == "human_review"
    assert _clauses(decision.citations) == {"C-03"}


def test_missing_evidence_beats_high_fraud_score() -> None:
    decision = decide(_store(claim_evidences(images=0), score=1.0, risk="high"), SETTINGS)
    assert decision.route == "human_review"


# ---------------------------------------------------------- rule 5: fraud review


def _signal(ids: list[str]) -> FraudSignal:
    return FraudSignal(
        signal_id="estimate_before_incident",
        weight=0.35,
        evidence_ids=ids,
        reason="The repair estimate is dated 7 day(s) before the declared incident.",
    )


def test_high_fraud_score_goes_to_fraud_review() -> None:
    signal = _signal(["ev-form-incident-date", "ev-pdf-estimate-date"])
    store = _store(_normal(), score=0.7, risk="high", signals=(signal,))
    decision = decide(store, SETTINGS)
    assert (decision.decision, decision.route) == ("undetermined", "fraud_review")
    assert _clauses(decision.citations) == {"C-01", "C-04"}
    assert "ev-pdf-estimate-date" in decision.citations
    assert decision.fraud_signals == [signal.reason]
    assert "fraud-risk signals require review" in decision.explanation.lower()
    assert not ACCUSATORY_RE.search(decision.explanation)


def test_inconsistency_alone_goes_to_fraud_review_citing_the_issue_evidence() -> None:
    issue = "The estimate predates the incident. [ev-form-incident-date, ev-pdf-estimate-date]"
    decision = decide(_store(_normal(), status="inconsistent", issues=(issue,)), SETTINGS)
    assert decision.route == "fraud_review"
    assert "ev-pdf-estimate-date" in decision.citations


WIDE_BANDS = Settings(fraud_band_medium=0.30, fraud_review_threshold=0.60)
"""Settings with a reachable medium band, to test the band logic independently of defaults."""


def test_score_just_below_threshold_is_not_fraud_review() -> None:
    decision = decide(_store(_normal(), score=0.59, risk="medium"), WIDE_BANDS)
    assert decision.route == "human_review"


def test_default_threshold_sends_a_single_location_mismatch_to_fraud_review() -> None:
    """ADR 0008: threshold 0.25, so 0.25 is reviewed and 0.15 (one weak signal) is not."""
    at = decide(_store(_normal(), score=0.25, risk="high"), SETTINGS)
    below = decide(_store(_normal(), score=0.15, risk="low"), SETTINGS)
    assert at.route == "fraud_review"
    assert below.route == "automatic"


# ------------------------------------------------------- rule 6: human review


def test_ambiguous_consistency_goes_to_human_review() -> None:
    issue = "Damage zones disagree. [ev-form-incident-description, ev-pdf-estimate-zone]"
    decision = decide(_store(_normal(), status="ambiguous", issues=(issue,)), SETTINGS)
    assert (decision.decision, decision.route) == ("undetermined", "human_review")
    assert _clauses(decision.citations) == {"C-01", "C-03"}
    assert "ev-pdf-estimate-zone" in decision.citations


def test_low_confidence_evidence_goes_to_human_review() -> None:
    evidences = _with_confidence(_normal(), "ev-pdf-estimate-amount", 0.6)
    decision = decide(_store(evidences), SETTINGS)
    assert decision.route == "human_review"
    assert decision.confidence == 0.6
    assert "ev-pdf-estimate-amount" in decision.citations


def test_medium_risk_review_is_configurable() -> None:
    store = _store(_normal(), score=0.3, risk="medium")
    assert decide(store, WIDE_BANDS).route == "human_review"
    relaxed = WIDE_BANDS.model_copy(update={"fraud_medium_requires_review": False})
    assert decide(store, relaxed).decision == "covered"


def test_unassessed_fraud_risk_is_never_paid_automatically() -> None:
    """E.g. the fraud step failed: nothing says the claim is safe to pay."""
    decision = decide(_store(_normal(), risk="unknown"), SETTINGS)
    assert decision.route == "human_review"
    assert "could not be assessed" in decision.explanation


# ------------------------------------------------------------------- invariants


def test_rule_table_order_is_the_documented_one() -> None:
    assert [r.rule_id for r in RULES] == [
        "unreadable_evidence",
        "outside_policy_period",
        "incident_not_covered",
        "missing_required_evidence",
        "fraud_risk_review",
        "needs_human_review",
        "covered",
    ]


@pytest.mark.parametrize(
    "store",
    [
        _store(_normal()),
        _store(_normal(incident_type="mechanical_failure")),
        _store(claim_evidences(images=0)),
        _store(_normal(), score=1.0, risk="high"),
        _store(_normal(), status="ambiguous"),
        _store(_normal(incident_date=None)),
    ],
)
def test_every_citation_exists_in_the_store(store: EvidenceStore) -> None:
    decision = decide(store, SETTINGS)
    known = store.evidence_ids()
    for citation in decision.citations:
        expected = f"ev-contract-{citation.lower()}" if citation.startswith("C-") else citation
        assert expected in known, citation
    assert decision.claim_id == store.claim_id
    assert decision.status == "accepted"
