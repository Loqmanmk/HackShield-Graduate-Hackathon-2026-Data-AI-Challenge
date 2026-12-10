"""Contract agent: every clause is a citable evidence, ranked by relevance to the claim.

The query is built from extracted evidences (never from raw files) plus the Phase 5
consistency issues / fraud signals passed as extra terms.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.conftest import CLAIMS, CONTRACT, POLICIES, SAMPLE_TXT, base_claim, write_claim_dir
from tests.factories import claim_evidences, ev
from vericlaim.agents.attachment_agent import AttachmentAgent
from vericlaim.agents.base import Agent
from vericlaim.agents.contract_agent import (
    ContractAgent,
    RetrievalInput,
    build_query,
    retrieval_terms,
)
from vericlaim.agents.document_agent import DocumentAgent
from vericlaim.agents.form_agent import FormAgent
from vericlaim.config import Settings
from vericlaim.contract import load_contract
from vericlaim.errors import ErrorState
from vericlaim.intake import ClaimContext, load_claim, load_claims
from vericlaim.retrieval import BM25Retriever
from vericlaim.schemas import (
    EVIDENCE_ID_PATTERN,
    Consistency,
    Evidence,
    EvidenceStore,
    FraudAssessment,
    FraudSignal,
)

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>'


def _agent(top_k: int = 3) -> ContractAgent:
    clauses = load_contract(CONTRACT)
    return ContractAgent(clauses, BM25Retriever(clauses), Settings(contract_top_k=top_k))


def _extracted(ctx: ClaimContext) -> tuple[Evidence, ...]:
    agents = (FormAgent(), DocumentAgent(), AttachmentAgent())
    return tuple(e for agent in agents for e in agent.run(ctx).evidences)


def _input(ctx: ClaimContext, extra_terms: tuple[str, ...] = ()) -> RetrievalInput:
    return RetrievalInput(claim_id=ctx.claim_id, evidences=_extracted(ctx), extra_terms=extra_terms)


def _retrieved(source: RetrievalInput, top_k: int = 3) -> set[str]:
    result = _agent(top_k).run(source)
    return {e.attributes["clause_id"] for e in result.evidences if e.attributes["retrieved"]}


def _case(index: int) -> RetrievalInput:
    return _input(load_claim(CLAIMS, POLICIES, index=index))


def test_is_an_agent() -> None:
    assert isinstance(_agent(), Agent)


def test_every_clause_emitted_once_with_valid_ids() -> None:
    result = _agent().run(_case(0))
    assert result.errors == []
    ids = [e.evidence_id for e in result.evidences]
    assert ids == [f"ev-contract-c-0{n}" for n in range(1, 6)]
    assert all(re.fullmatch(EVIDENCE_ID_PATTERN, i) for i in ids)


def test_evidence_carries_verbatim_clause_and_retrieval_trace() -> None:
    result = _agent().run(_case(0))
    c05 = next(e for e in result.evidences if e.evidence_id == "ev-contract-c-05")
    assert c05.source_type == "contract"
    assert c05.source_ref == "auto-policy-synthetic.md#clause-c-05"
    assert c05.claim.startswith("Clause C-05 (Deductible): When a covered claim")
    assert c05.confidence == 1.0
    assert c05.extractor == "contract_agent"
    attrs = c05.attributes
    assert attrs["clause_id"] == "C-05"
    assert set(attrs) >= {"title", "text", "retrieval_rank", "retrieval_score", "retrieved"}
    assert attrs["query"]


def test_exactly_top_k_retrieved_and_ranks_are_a_permutation() -> None:
    result = _agent(top_k=2).run(_case(0))
    assert sum(e.attributes["retrieved"] for e in result.evidences) == 2
    assert sorted(e.attributes["retrieval_rank"] for e in result.evidences) == [1, 2, 3, 4, 5]


def test_fits_in_an_evidence_store_next_to_form_evidences() -> None:
    source = _case(0)
    store = EvidenceStore(
        claim_id="CLM-TEST",
        evidences=[*source.evidences, *_agent().run(source).evidences],
        fraud=FraudAssessment(score=0.0),
        consistency=Consistency(status="consistent"),
    )
    assert {"ev-contract-c-01", "ev-policy-coverage"} <= store.evidence_ids()


def test_no_clauses_is_an_error_not_a_crash() -> None:
    result = ContractAgent([], BM25Retriever([])).run(_case(0))
    assert result.evidences == []
    assert [e.state for e in result.errors] == [ErrorState.EXTRACTION_FAILED]


def test_no_evidence_at_all_still_yields_clauses() -> None:
    """The clauses are needed to cite C-03 even when the claim form itself is broken."""
    result = _agent().run(RetrievalInput(claim_id=None, evidences=()))
    assert len(result.evidences) == 5


# ----------------------------------------------------------------- query from evidences


def test_query_reads_evidences_not_files() -> None:
    query = build_query(claim_evidences(image_zones=[("left",)]))
    assert "collision" in query and "Lateral impact" in query
    assert "missing" not in query
    assert "deductible" in query


def test_query_flags_missing_estimate_and_missing_image() -> None:
    no_estimate = claim_evidences(estimate=None, estimate_sha=None, image_zones=[("front",)])
    no_image = claim_evidences()
    assert "missing" in build_query(no_estimate)
    assert "deductible" not in build_query(no_estimate)
    assert "missing" in build_query(no_image)


def test_unreadable_estimate_counts_as_provided() -> None:
    evidences = [ev("ev-pdf-estimate-unreadable", "pdf"), ev("ev-img-a-attachment", "image")]
    assert "missing" not in build_query(evidences)


def test_missing_estimate_retrieves_evidence_clause(tmp_path: Path) -> None:
    claim = base_claim(attachments=["damage.svg"])
    ctx = load_claim(write_claim_dir(tmp_path, claim, files={"damage.svg": SVG}), POLICIES)
    assert "C-03" in _retrieved(_input(ctx), top_k=1)


def test_mechanical_failure_retrieves_exclusion_clause(tmp_path: Path) -> None:
    claim = base_claim(
        incident={"date": "2026-11-17", "type": "mechanical_failure", "description": "Engine."},
        attachments=["repair-estimate.txt"],
    )
    ctx = load_claim(write_claim_dir(tmp_path, claim, copies=[SAMPLE_TXT]), POLICIES)
    assert "C-02" in _retrieved(_input(ctx), top_k=1)


def test_estimate_present_retrieves_deductible_clause(tmp_path: Path) -> None:
    claim = base_claim(attachments=["damage.svg", "repair-estimate.txt"])
    path = write_claim_dir(tmp_path, claim, files={"damage.svg": SVG}, copies=[SAMPLE_TXT])
    source = _input(load_claim(path, POLICIES))
    assert "missing" not in build_query(source.evidences)
    assert {"C-01", "C-05"} <= _retrieved(source)


# ---------------------------------------------------------------------- extra terms


def _signal(signal_id: str, reason: str) -> FraudSignal:
    return FraudSignal(signal_id=signal_id, weight=0.35, evidence_ids=["ev-x"], reason=reason)


def test_retrieval_terms_strip_evidence_ids_and_keep_signal_ids() -> None:
    consistency = Consistency(
        status="inconsistent",
        issues=["The estimate is dated 7 day(s) before the incident. [ev-a, ev-b]"],
    )
    fraud = FraudAssessment(
        score=0.35,
        signals=["Estimate predates incident."],
        signal_details=[_signal("estimate_before_incident", "Estimate predates incident.")],
    )
    terms = retrieval_terms(consistency, fraud)
    assert "The estimate is dated 7 day(s) before the incident." in terms
    assert terms == [
        "The estimate is dated 7 day(s) before the incident.",
        "estimate_before_incident",
    ]
    assert not any("ev-a" in t for t in terms)


def test_retrieval_terms_skip_gated_informational_signals() -> None:
    """No covered exposure: the signals are informational and must not pull C-04 up."""
    fraud = FraudAssessment(
        score=0.0,
        risk_level="low",
        signals=["Informational (no covered exposure): x"],
        signal_details=[_signal("amount_mismatch", "x")],
    )
    assert retrieval_terms(Consistency(status="consistent"), fraud) == []


def test_extra_terms_bring_fraud_review_clause_into_retrieved_set() -> None:
    source = _case(0)
    with_terms = source.model_copy(update={"extra_terms": ("material contradictions",)})
    assert "C-04" not in _retrieved(source)
    assert "C-04" in _retrieved(with_terms)


@pytest.mark.parametrize("index", range(4))
def test_public_cases_all_clauses_available(index: int) -> None:
    """Whatever retrieval ranks, every clause stays citable (rule 2: no invalid citation)."""
    ctx = load_claims(CLAIMS, POLICIES)[index]
    clause_ids = {e.attributes["clause_id"] for e in _agent().run(_input(ctx)).evidences}
    assert clause_ids == {"C-01", "C-02", "C-03", "C-04", "C-05"}
