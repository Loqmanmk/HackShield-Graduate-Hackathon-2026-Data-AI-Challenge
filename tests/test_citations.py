"""Citation validator: an invented citation rejects the decision, it is never fixed."""

from __future__ import annotations

from tests.factories import claim_evidences, ev
from vericlaim.arbiter import decide
from vericlaim.citations import enforce, validate
from vericlaim.config import Settings
from vericlaim.errors import ErrorState
from vericlaim.schemas import Consistency, Decision, EvidenceStore, FraudAssessment

CLAUSES = [ev(f"ev-contract-c-0{n}", "contract", clause_id=f"C-0{n}") for n in range(1, 6)]


def _store() -> EvidenceStore:
    return EvidenceStore(
        claim_id="CLM-TEST-001",
        evidences=[*claim_evidences(images=1), *CLAUSES],
        fraud=FraudAssessment(score=0.0, risk_level="low"),
        consistency=Consistency(status="consistent"),
    )


def _with(decision: Decision, *extra: str) -> Decision:
    return decision.model_copy(update={"citations": [*decision.citations, *extra]})


def test_arbiter_decision_is_valid() -> None:
    store = _store()
    decision = decide(store, Settings())
    assert validate(decision, store) == []
    assert enforce(decision, store) is decision


def test_invented_evidence_id_is_rejected_and_routed_to_review() -> None:
    store = _store()
    forged = _with(decide(store, Settings()), "ev-made-up")
    errors = validate(forged, store)
    assert [e.state for e in errors] == [ErrorState.CITATION_INVALID]
    assert "ev-made-up" in errors[0].message

    rejected = enforce(forged, store)
    assert rejected.status == "rejected"
    assert rejected.route == "human_review"
    assert rejected.needs_human_review is True
    assert rejected.decision == "undetermined"
    assert rejected.eligible_amount_eur is None
    assert ErrorState.CITATION_INVALID in rejected.error_states
    assert rejected.citations == forged.citations  # kept as is: never silently fixed


def test_invented_clause_is_rejected() -> None:
    store = _store()
    errors = validate(_with(decide(store, Settings()), "C-09"), store)
    assert len(errors) == 1
    assert "C-09" in errors[0].details["unknown"]


def test_clause_needs_its_contract_evidence_in_the_store() -> None:
    """A real clause id is still invalid when its text is not in the store to verify it."""
    store = _store()
    without_c05 = store.model_copy(
        update={"evidences": [e for e in store.evidences if e.evidence_id != "ev-contract-c-05"]}
    )
    decision = decide(store, Settings())
    assert "C-05" in decision.citations
    assert validate(decision, without_c05)


def test_contract_evidence_cited_without_its_clause_is_unsupported() -> None:
    store = _store()
    errors = validate(_with(decide(store, Settings()), "ev-contract-c-04"), store)
    assert len(errors) == 1
    assert errors[0].details["unsupported"] == ["ev-contract-c-04"]


def test_existing_errors_are_kept_on_rejection() -> None:
    store = _store()
    forged = _with(decide(store, Settings()), "ev-made-up")
    rejected = enforce(forged.model_copy(update={"errors": []}), store)
    assert len(rejected.errors) == 1
