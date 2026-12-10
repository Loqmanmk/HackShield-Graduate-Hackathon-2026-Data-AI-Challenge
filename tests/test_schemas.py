"""Schema invariants: inputs parse, contract compatibility, rules enforced by construction."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from pydantic import ValidationError

from vericlaim.errors import ErrorState
from vericlaim.schemas import (
    Claim,
    Consistency,
    Decision,
    Evidence,
    EvidenceStore,
    FraudAssessment,
    FraudSignal,
    PipelineError,
    Policy,
    StepTrace,
    Trace,
)

ROOT = Path(__file__).resolve().parents[1]
SYN = ROOT / "data" / "synthetic-dataset"


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _evidence(evidence_id: str = "ev-form-incident-date", **kw: Any) -> Evidence:
    fields: dict[str, Any] = {
        "evidence_id": evidence_id,
        "source_type": "form",
        "claim": "Incident date declared as 2026-11-17.",
        "confidence": 1.0,
    }
    fields.update(kw)
    return Evidence(**fields)


def _store(*evidences: Evidence, **fraud_kw: Any) -> EvidenceStore:
    return EvidenceStore(
        claim_id="CLM-T-1",
        evidences=list(evidences),
        fraud=FraudAssessment(score=0.1, signals=[], risk_level="low", **fraud_kw),
        consistency=Consistency(status="consistent", issues=[]),
    )


def _decision(**kw: Any) -> Decision:
    fields: dict[str, Any] = {
        "claim_id": "CLM-T-1",
        "decision": "covered",
        "route": "automatic",
        "fraud_score": 0.12,
        "fraud_risk": "low",
        "fraud_signals": [],
        "eligible_amount_eur": 1550,
        "citations": ["ev-form-incident-date", "ev-pdf-estimate-amount", "C-01", "C-05"],
        "confidence": 0.91,
        "needs_human_review": False,
        "explanation": "Collision covered; estimate 1850 EUR minus deductible 300 EUR.",
    }
    fields.update(kw)
    return Decision(**fields)


def _citation_error() -> PipelineError:
    return PipelineError(
        step="citations",
        state=ErrorState.CITATION_INVALID,
        message="Cited id(s) not in the EvidenceStore: ['ev-ghost']",
    )


# ---------------------------------------------------------------- Evidence


def test_evidence_valid() -> None:
    ev = _evidence(attributes={"incident_date": "2026-11-17"})
    assert ev.attributes["incident_date"] == "2026-11-17"


@pytest.mark.parametrize("bad_id", ["EV-form", "ev_form", "form-date", "ev-", "ev-Form", "ev-a b"])
def test_evidence_id_pattern_enforced(bad_id: str) -> None:
    with pytest.raises(ValidationError):
        _evidence(bad_id)


@pytest.mark.parametrize("conf", [-0.01, 1.01])
def test_evidence_confidence_bounds(conf: float) -> None:
    with pytest.raises(ValidationError):
        _evidence(confidence=conf)


def test_evidence_extension_fields_are_optional() -> None:
    plain = _evidence()
    assert plain.extractor is None
    assert plain.latency_ms is None
    rich = _evidence(extractor="document_agent", latency_ms=12.5)
    assert rich.extractor == "document_agent"
    assert rich.latency_ms == 12.5


def test_evidence_latency_cannot_be_negative() -> None:
    with pytest.raises(ValidationError):
        _evidence(latency_ms=-1)


def test_evidence_rejects_unknown_fields_and_source_types() -> None:
    with pytest.raises(ValidationError):
        _evidence(verdict="fraud")
    with pytest.raises(ValidationError):
        _evidence(source_type="email")


# ----------------------------------------------------------- EvidenceStore


def test_sample_expected_store_parses_and_round_trips_to_contract() -> None:
    raw = _load(ROOT / "data" / "sample-claim" / "expected-evidence-store.json")
    store = EvidenceStore.model_validate(raw)
    assert store.has("ev-pdf-estimate-amount")
    assert store.get("ev-pdf-estimate-amount").attributes["amount_eur"] == 1850
    contract = _load(ROOT / "contracts" / "evidence-store.schema.json")
    jsonschema.validate(store.to_contract_json(), contract)


def test_store_with_extensions_still_matches_contract() -> None:
    ev = _evidence()
    signal = FraudSignal(
        signal_id="amount_mismatch",
        weight=0.4,
        evidence_ids=["ev-form-incident-date"],
        reason="Declared amount differs from the estimate.",
    )
    store = _store(ev, signal_details=[signal])
    contract = _load(ROOT / "contracts" / "evidence-store.schema.json")
    jsonschema.validate(store.to_contract_json(), contract)


def test_store_with_evidence_extensions_matches_contract() -> None:
    ev = _evidence(extractor="form_agent", latency_ms=0.4, source_ref="claim.json")
    contract = _load(ROOT / "contracts" / "evidence-store.schema.json")
    dumped = _store(ev).to_contract_json()
    jsonschema.validate(dumped, contract)
    assert dumped["evidences"][0]["extractor"] == "form_agent"


def test_store_rejects_duplicate_evidence_ids() -> None:
    with pytest.raises(ValidationError, match="duplicate"):
        _store(_evidence(), _evidence())


def test_store_rejects_fraud_signal_citing_unknown_evidence() -> None:
    signal = FraudSignal(
        signal_id="estimate_before_incident",
        weight=0.5,
        evidence_ids=["ev-pdf-estimate-date"],
        reason="Estimate dated before the incident.",
    )
    with pytest.raises(ValidationError, match="ev-pdf-estimate-date"):
        _store(_evidence(), signal_details=[signal])


def test_store_is_immutable() -> None:
    store = _store(_evidence())
    with pytest.raises(ValidationError):
        store.claim_id = "other"  # type: ignore[misc]


def test_store_lookup_and_ids() -> None:
    store = _store(_evidence(), _evidence("ev-pdf-estimate-amount", source_type="pdf"))
    assert store.evidence_ids() == {"ev-form-incident-date", "ev-pdf-estimate-amount"}
    assert not store.has("ev-missing")
    with pytest.raises(KeyError):
        store.get("ev-missing")


# ------------------------------------------------------------ Claim/Policy


def test_all_synthetic_claims_parse() -> None:
    claims = [Claim.model_validate(c) for c in _load(SYN / "claims.json")]
    assert [c.claim_id for c in claims] == [f"CLM-SYN-00{i}" for i in range(1, 5)]
    first = claims[0]
    assert first.incident.date == date(2026, 11, 17)
    assert first.estimated_amount_eur == 1850
    assert [a.path for a in first.attachments][1].endswith("repair-estimate.txt")
    assert len(claims[1].attachments) == 1


def test_sample_claim_nested_layout_is_normalized() -> None:
    claim = Claim.model_validate(_load(ROOT / "data" / "sample-claim" / "claim.json"))
    assert claim.policy_id == "POL-SYN-001"
    assert claim.estimated_amount_eur == 1850
    assert claim.attachments[0].type == "image"
    assert claim.declared_at is not None


def test_claim_rejects_bad_date_and_missing_id() -> None:
    base = _load(SYN / "claims.json")[0]
    with pytest.raises(ValidationError):
        Claim.model_validate({**base, "incident": {**base["incident"], "date": "17/11/2026"}})
    with pytest.raises(ValidationError):
        Claim.model_validate({k: v for k, v in base.items() if k != "claim_id"})


def test_claim_rejects_negative_amount() -> None:
    base = _load(SYN / "claims.json")[0]
    with pytest.raises(ValidationError):
        Claim.model_validate({**base, "estimated_amount_eur": -5})


def test_all_policies_parse() -> None:
    policies = [Policy.model_validate(p) for p in _load(SYN / "policies.json")]
    assert policies[0].deductible_eur == 300
    assert policies[0].covers_date(date(2026, 11, 17))
    assert not policies[2].covers_date(date(2026, 5, 31))


def test_policy_rejects_inverted_dates_and_negative_deductible() -> None:
    base = _load(SYN / "policies.json")[0]
    with pytest.raises(ValidationError):
        Policy.model_validate({**base, "effective_to": "2025-12-31"})
    with pytest.raises(ValidationError):
        Policy.model_validate({**base, "deductible_eur": -1})


# --------------------------------------------------------------- Decision


def test_reference_decision_parses() -> None:
    d = _decision()
    assert d.route == "automatic"
    assert d.status == "accepted"


def test_review_route_requires_needs_human_review() -> None:
    with pytest.raises(ValidationError, match="needs_human_review"):
        _decision(
            decision="undetermined",
            route="human_review",
            eligible_amount_eur=None,
            needs_human_review=False,
        )


def test_undetermined_cannot_be_automatic() -> None:
    with pytest.raises(ValidationError):
        _decision(decision="undetermined", eligible_amount_eur=None)


def test_covered_requires_eligible_amount() -> None:
    with pytest.raises(ValidationError, match="eligible_amount_eur"):
        _decision(eligible_amount_eur=None)


@pytest.mark.parametrize("bad", ["foo", "c-01", "C-1", "ev_form", ""])
def test_citation_format_enforced(bad: str) -> None:
    with pytest.raises(ValidationError):
        _decision(citations=["C-01", bad])


@pytest.mark.parametrize(
    "text",
    [
        "The claimant is fraudulent.",
        "Claim filed by a fraudster.",
        "The policyholder is a liar.",
        "Declaration frauduleuse.",
    ],
)
def test_explanation_must_not_accuse(text: str) -> None:
    with pytest.raises(ValidationError, match="accusatory"):
        _decision(
            decision="undetermined",
            route="fraud_review",
            eligible_amount_eur=None,
            needs_human_review=True,
            explanation=text,
        )


def test_fraud_risk_wording_is_allowed() -> None:
    d = _decision(
        decision="undetermined",
        route="fraud_review",
        fraud_risk="high",
        eligible_amount_eur=None,
        needs_human_review=True,
        citations=["C-01", "C-04"],
        explanation="Fraud-risk signals require review (C-04).",
    )
    assert d.needs_human_review


def test_rejected_decision_carries_error_state_and_review() -> None:
    d = _decision(
        decision="undetermined",
        route="human_review",
        eligible_amount_eur=None,
        needs_human_review=True,
        status="rejected",
        errors=[_citation_error()],
    )
    assert d.error_states == [ErrorState.CITATION_INVALID]
    assert "ev-ghost" in d.errors[0].message
    with pytest.raises(ValidationError):
        _decision(status="rejected", errors=[])


def test_value_objects_are_immutable() -> None:
    claim = Claim.model_validate(_load(SYN / "claims.json")[0])
    policy = Policy.model_validate(_load(SYN / "policies.json")[0])
    decision = _decision()
    with pytest.raises(ValidationError):
        claim.policy_id = "other"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        claim.incident.type = "theft"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        policy.deductible_eur = 0  # type: ignore[misc]
    with pytest.raises(ValidationError):
        decision.route = "fraud_review"  # type: ignore[misc]


def test_decision_can_be_derived_as_rejected_copy() -> None:
    """citations.py will reject by deriving a new Decision, never by mutating."""
    accepted = _decision()
    rejected = Decision.model_validate(
        {
            **accepted.model_dump(),
            "decision": "undetermined",
            "route": "human_review",
            "eligible_amount_eur": None,
            "needs_human_review": True,
            "status": "rejected",
            "errors": [_citation_error()],
        }
    )
    assert accepted.status == "accepted"
    assert rejected.status == "rejected"


def test_decision_carries_trace_and_round_trips_json() -> None:
    trace = Trace(
        claim_id="CLM-T-1", steps=[StepTrace(step="arbiter", status="ok", latency_ms=0.8)]
    )
    d = _decision(trace=trace)
    restored = Decision.model_validate_json(d.model_dump_json())
    assert restored == d
    assert restored.trace is not None
    assert restored.trace.steps[0].step == "arbiter"


def test_decision_trace_defaults_to_none_and_errors_to_empty() -> None:
    d = _decision()
    assert d.trace is None
    assert d.errors == []
    assert d.error_states == []


def test_decision_trace_must_belong_to_same_claim() -> None:
    with pytest.raises(ValidationError, match="trace"):
        _decision(trace=Trace(claim_id="CLM-OTHER"))


def test_decision_errors_must_be_structured() -> None:
    with pytest.raises(ValidationError):
        _decision(errors=["citation_invalid"])


# ------------------------------------------------------------ Trace/errors


def test_trace_aggregates_latency_and_failures() -> None:
    err = PipelineError(
        step="document_agent", state=ErrorState.EXTRACTION_FAILED, message="no amount"
    )
    trace = Trace(
        claim_id="CLM-T-1",
        steps=[
            StepTrace(step="intake", status="ok", latency_ms=2.5),
            StepTrace(step="document_agent", status="failed", latency_ms=7.5, error=err),
        ],
    )
    assert trace.total_latency_ms == pytest.approx(10.0)
    assert trace.failed_steps() == ["document_agent"]


def test_failed_step_requires_error() -> None:
    with pytest.raises(ValidationError):
        StepTrace(step="image_agent", status="failed", latency_ms=1.0)
