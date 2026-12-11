"""Fraud-risk scoring: every signal positive + negative, then aggregation rules."""

from __future__ import annotations

from typing import Any

import pytest

from tests.factories import claim_evidences
from vericlaim.config import Settings
from vericlaim.fraud import SIGNAL_RULES, FraudContext, assess
from vericlaim.schemas import ACCUSATORY_RE, Evidence

S = Settings()


def _ids(evidences: list[Evidence], **kwargs: Any) -> set[str]:
    assessment = assess(evidences, S, **kwargs)
    return {s.signal_id for s in assessment.signal_details}


def _signals(**kwargs: Any) -> set[str]:
    return _ids(claim_evidences(**kwargs))


# ------------------------------------------------------------- each signal


def test_normal_claim_fires_nothing_and_is_low() -> None:
    assessment = assess(claim_evidences(), S)
    assert assessment.signal_details == []
    assert (assessment.score, assessment.risk_level) == (0.0, "low")


@pytest.mark.parametrize(
    ("declared", "weight"), [(1850, None), (2500, None), (3000, 0.15), (9800, 0.35)]
)
def test_amount_mismatch_graded(declared: float, weight: float | None) -> None:
    details = assess(claim_evidences(declared=declared), S).signal_details
    found = [s for s in details if s.signal_id == "amount_mismatch"]
    assert [s.weight for s in found] == ([] if weight is None else [weight])


def test_under_declared_amount_is_not_a_signal() -> None:
    assert "amount_mismatch" not in _signals(declared=500, estimate=1850)


def test_estimate_before_incident() -> None:
    assert "estimate_before_incident" in _signals(estimate_date="2026-11-10")
    assert "estimate_before_incident" not in _signals(estimate_date="2026-11-17")


def test_damage_location_mismatch() -> None:
    assert "damage_location_mismatch" in _signals(description="Rear impact on a wall")
    assert "damage_location_mismatch" in _signals(description="Impact", image_zones=[["rear"]])
    assert "damage_location_mismatch" not in _signals(description="Left side scraped")


@pytest.mark.parametrize(
    "description",
    ["Major damage after an alleged overnight incident.", "Damage, cause unclear", "Dented"],
)
def test_vague_description(description: str) -> None:
    assert "vague_description" in _signals(description=description)


def test_precise_description_is_not_vague() -> None:
    assert "vague_description" not in _signals(description="Lateral impact while parking.")


def test_hedge_words_match_without_accents() -> None:
    assert "vague_description" in _signals(description="Choc prétendu pendant la nuit")


def test_recent_policy_start() -> None:
    assert "recent_policy_start" in _signals(policy_from="2026-11-01")
    assert "recent_policy_start" not in _signals(policy_from="2026-06-01")


def test_late_declaration() -> None:
    assert "late_declaration" in _signals(delay_days=45)
    assert "late_declaration" not in _signals(delay_days=3)
    assert "late_declaration" not in _signals(delay_days=None)


def test_duplicate_document_needs_another_claim_in_the_registry() -> None:
    evidences = claim_evidences(estimate_sha="h1")
    registry = {"h1": frozenset({"CLM-A", "CLM-B"})}
    other = FraudContext(claim_id="CLM-A", document_registry=registry)
    alone = FraudContext(claim_id="CLM-A", document_registry={"h1": frozenset({"CLM-A"})})
    assert "duplicate_document" in _ids(evidences, context=other)
    assert "duplicate_document" not in _ids(evidences, context=alone)
    assert "duplicate_document" not in _ids(evidences)  # no registry: single-claim run


def test_every_signal_has_a_rule_and_cites_input_evidence() -> None:
    evidences = claim_evidences(
        declared=9800,
        estimate_date="2026-11-10",
        description="Rear damage, alleged",
        policy_from="2026-11-01",
        delay_days=60,
        estimate_sha="h1",
    )
    context = FraudContext(claim_id="X", document_registry={"h1": frozenset({"X", "Y"})})
    details = assess(evidences, S, context=context).signal_details
    assert {s.signal_id for s in details} == {r.signal_id for r in SIGNAL_RULES}
    known = {e.evidence_id for e in evidences}
    for signal in details:
        assert set(signal.evidence_ids) <= known
        assert signal.reason


# ------------------------------------------------------------- aggregation


def test_score_is_clipped_weighted_sum() -> None:
    evidences = claim_evidences(
        declared=9800, estimate_date="2026-11-10", description="Rear, alleged", delay_days=60
    )
    assessment = assess(evidences, S)
    assert assessment.score == 1.0
    assert assessment.risk_level == "high"


def test_bands() -> None:
    wide = Settings(fraud_band_medium=0.30, fraud_review_threshold=0.60)
    assert assess(claim_evidences(declared=3000), wide).risk_level == "low"  # 0.15
    one_strong = claim_evidences(estimate_date="2026-11-10")  # 0.35
    assert assess(one_strong, wide).risk_level == "medium"
    two_strong = claim_evidences(declared=9800, estimate_date="2026-11-10")  # 0.70
    assert assess(two_strong, wide).risk_level == "high"
    assert assess(two_strong, wide).score >= wide.fraud_review_threshold


def test_default_bands_adr_0008() -> None:
    """Threshold 0.25: one weak signal stays low, one strong signal is already high."""
    assert assess(claim_evidences(declared=3000), S).risk_level == "low"  # 0.15
    assert assess(claim_evidences(estimate_date="2026-11-10"), S).risk_level == "high"  # 0.35


def test_medium_band_must_be_below_the_review_threshold() -> None:
    with pytest.raises(ValueError, match="fraud_band_medium"):
        Settings(fraud_band_medium=0.30, fraud_review_threshold=0.25)


def test_weights_come_from_config() -> None:
    heavier = Settings(fraud_weight_estimate_before_incident=0.9)
    assert assess(claim_evidences(estimate_date="2026-11-10"), heavier).score == 0.9


def test_missing_estimate_is_unknown_and_does_not_raise_the_score() -> None:
    evidences = claim_evidences(
        estimate=None, estimate_date=None, estimate_zones=None, estimate_sha=None
    )
    assessment = assess(evidences, S)
    assert assessment.risk_level == "unknown"
    assert assessment.score == 0.0


def test_unknown_keeps_signals_that_did_fire() -> None:
    evidences = claim_evidences(
        estimate=None, estimate_date=None, estimate_zones=None, description="alleged"
    )
    assessment = assess(evidences, S)
    assert assessment.risk_level == "unknown"
    assert [s.signal_id for s in assessment.signal_details] == ["vague_description"]


def test_not_covered_incident_is_gated_to_low_with_signals_kept() -> None:
    evidences = claim_evidences(
        incident_type="mechanical_failure",
        coverage=["third_party_liability"],
        declared=3100,
        estimate_date="2026-11-10",
    )
    assessment = assess(evidences, S)
    assert (assessment.score, assessment.risk_level) == (0.0, "low")
    assert {s.signal_id for s in assessment.signal_details} == {
        "amount_mismatch",
        "estimate_before_incident",
    }
    assert all(s.startswith("Informational (no covered exposure)") for s in assessment.signals)


def test_unknown_coverage_is_not_gated() -> None:
    evidences = claim_evidences(coverage=None, declared=9800, estimate_date="2026-11-10")
    assert assess(evidences, S).risk_level == "high"


def test_reasons_are_never_accusatory() -> None:
    evidences = claim_evidences(
        declared=9800,
        estimate_date="2026-11-10",
        description="Rear damage, alleged",
        policy_from="2026-11-01",
        delay_days=60,
    )
    assessment = assess(evidences, S)
    for text in assessment.signals + [s.reason for s in assessment.signal_details]:
        assert not ACCUSATORY_RE.search(text), text
