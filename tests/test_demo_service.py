"""Demo service: the perturbations, what-ifs and blind proof the UI shows are real pipeline runs."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from app.demo_service import (
    COUNTERFACTUALS,
    INVENTED_EVIDENCE_ID,
    PERTURBATIONS,
    SOURCES,
    CaseRef,
    DemoService,
    fraud_bars,
    inject_invented_citation,
    list_cases,
    model_view,
    resolve_citation,
)
from vericlaim.config import Settings
from vericlaim.errors import ErrorState
from vericlaim.orchestrator import ClaimResult

PUBLIC = SOURCES["Public cases (dev set)"]
EDITS = {edit.key: edit for edit in (*PERTURBATIONS, *COUNTERFACTUALS)}


@pytest.fixture(scope="module")
def service() -> DemoService:
    return DemoService(Settings())


@pytest.fixture(scope="module")
def cases() -> dict[str, CaseRef]:
    return {case.claim_id: case for case in list_cases(PUBLIC)}


@pytest.fixture(scope="module")
def baseline(service: DemoService) -> dict[str, ClaimResult]:
    return {r.decision.claim_id: r for r in service.run_source(PUBLIC)}


def test_public_cases_carry_their_ground_truth(cases: dict[str, CaseRef]) -> None:
    assert list(cases) == ["CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"]
    expected = cases["CLM-SYN-003"].expected
    assert expected is not None
    assert (expected.decision, expected.route) == ("undetermined", "fraud_review")


def test_every_source_lists_labelled_cases() -> None:
    for source in SOURCES.values():
        listed = list_cases(source)
        assert listed and all(case.expected is not None for case in listed)


def test_removing_the_estimate_is_missing_evidence_not_fraud(
    service: DemoService, cases: dict[str, CaseRef], baseline: dict[str, ClaimResult]
) -> None:
    outcome = service.run_edit(
        cases["CLM-SYN-001"], EDITS["remove_estimate"], baseline["CLM-SYN-001"]
    )
    decision = outcome.result.decision
    assert (decision.decision, decision.route, decision.fraud_risk) == (
        "undetermined",
        "human_review",
        "unknown",
    )
    assert "C-03" in decision.citations
    assert {"decision", "route"} <= set(outcome.changed)


def test_shifting_the_date_outside_the_policy_is_not_covered(
    service: DemoService, cases: dict[str, CaseRef], baseline: dict[str, ClaimResult]
) -> None:
    outcome = service.run_edit(cases["CLM-SYN-001"], EDITS["shift_date"], baseline["CLM-SYN-001"])
    assert outcome.result.decision.decision == "not_covered"
    assert "C-01" in outcome.result.decision.citations


def test_a_corrupt_image_stops_the_automatic_payment(
    service: DemoService, cases: dict[str, CaseRef], baseline: dict[str, ClaimResult]
) -> None:
    outcome = service.run_edit(
        cases["CLM-SYN-001"], EDITS["corrupt_image"], baseline["CLM-SYN-001"]
    )
    assert outcome.result.decision.route == "human_review"
    assert any("unreadable" in c for c in outcome.result.decision.citations)


def test_edits_never_touch_the_original_files(
    service: DemoService, cases: dict[str, CaseRef], baseline: dict[str, ClaimResult]
) -> None:
    files = [PUBLIC.claims_path, *Path(PUBLIC.folder.parent / "sample-claim").glob("*")]
    before = {f: hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
    for edit in PERTURBATIONS:
        service.run_edit(cases["CLM-SYN-001"], edit, baseline["CLM-SYN-001"])
    assert before == {f: hashlib.sha256(f.read_bytes()).hexdigest() for f in files}


def test_counterfactual_names_the_missing_estimate(
    service: DemoService, cases: dict[str, CaseRef], baseline: dict[str, ClaimResult]
) -> None:
    outcomes = service.counterfactuals(cases["CLM-SYN-002"], baseline["CLM-SYN-002"])
    by_key = {o.edit.key: o for o in outcomes}
    assert "clean_estimate" in by_key
    assert by_key["clean_estimate"].result.decision.decision == "covered"


def test_counterfactuals_keep_only_outcome_changes(
    service: DemoService, cases: dict[str, CaseRef], baseline: dict[str, ClaimResult]
) -> None:
    outcomes = service.counterfactuals(cases["CLM-SYN-004"], baseline["CLM-SYN-004"])
    assert outcomes == []  # mechanical failure: nothing in the file can make it covered


@pytest.mark.parametrize("claim_id", ["CLM-SYN-001", "CLM-SYN-003"])
def test_blind_proof_same_decision_after_files_are_deleted(
    service: DemoService, cases: dict[str, CaseRef], claim_id: str
) -> None:
    proof = service.blind_proof(cases[claim_id])
    assert proof.deleted_files
    assert not proof.files_exist_after
    assert proof.same, proof.differences


def test_an_invented_citation_is_rejected_not_repaired(
    baseline: dict[str, ClaimResult],
) -> None:
    rejected = inject_invented_citation(baseline["CLM-SYN-001"])
    assert rejected.status == "rejected"
    assert rejected.route == "human_review"
    assert INVENTED_EVIDENCE_ID in rejected.citations
    assert any(e.state == ErrorState.CITATION_INVALID for e in rejected.errors)


def test_fraud_bars_sum_to_the_capped_score(baseline: dict[str, ClaimResult]) -> None:
    store = baseline["CLM-SYN-003"].store
    bars = fraud_bars(store)
    assert {b.signal_id for b in bars} >= {"amount_mismatch", "estimate_before_incident"}
    assert min(1.0, sum(b.weight for b in bars)) == pytest.approx(store.fraud.score)


def test_citations_resolve_to_store_evidences(baseline: dict[str, ClaimResult]) -> None:
    store = baseline["CLM-SYN-001"].store
    clause = resolve_citation("C-01", store)
    assert clause is not None and clause.evidence_id == "ev-contract-c-01"
    assert resolve_citation(INVENTED_EVIDENCE_ID, store) is None


def test_model_view_outlines_the_region_and_tolerates_bad_files(tmp_path: Path) -> None:
    svg = PUBLIC.folder.parent / "sample-claim" / "damage-left-side.svg"
    image = model_view(svg, "center", Settings())
    assert image is not None and image.size[0] > 0
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")
    assert model_view(broken, "left", Settings()) is None


def test_upload_matches_attachments_by_file_name(service: DemoService, tmp_path: Path) -> None:
    sample = PUBLIC.folder.parent / "sample-claim"
    claim = (
        b'{"claim_id": "CLM-UP-001", "policy_id": "POL-SYN-AUTO-001",'
        b' "incident": {"date": "2026-11-17", "type": "collision",'
        b' "description": "Lateral impact while parking."},'
        b' "estimated_amount_eur": 1850,'
        b' "attachments": ["somewhere/damage-left-side.svg", "repair-estimate.txt"]}'
    )
    files = {
        name: (sample / name).read_bytes()
        for name in ("damage-left-side.svg", "repair-estimate.txt")
    }
    result = service.run_upload(claim, files, tmp_path, PUBLIC)
    assert result.decision.claim_id == "CLM-UP-001"
    assert result.decision.decision == "covered"
