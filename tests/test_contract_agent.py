"""Contract agent: every clause is a citable evidence, ranked by relevance to the claim."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.conftest import CLAIMS, CONTRACT, POLICIES, SAMPLE_TXT, base_claim, write_claim_dir
from vericlaim.agents.base import Agent
from vericlaim.agents.contract_agent import ContractAgent, build_query
from vericlaim.agents.form_agent import FormAgent
from vericlaim.config import Settings
from vericlaim.contract import load_contract
from vericlaim.errors import ErrorState
from vericlaim.intake import ClaimContext, load_claim, load_claims
from vericlaim.retrieval import BM25Retriever
from vericlaim.schemas import EVIDENCE_ID_PATTERN, Consistency, EvidenceStore, FraudAssessment

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>'


def _agent(top_k: int = 3) -> ContractAgent:
    clauses = load_contract(CONTRACT)
    return ContractAgent(clauses, BM25Retriever(clauses), Settings(contract_top_k=top_k))


def _retrieved(ctx: ClaimContext, top_k: int = 3) -> set[str]:
    result = _agent(top_k).run(ctx)
    return {e.attributes["clause_id"] for e in result.evidences if e.attributes["retrieved"]}


def test_is_an_agent() -> None:
    assert isinstance(_agent(), Agent)


def test_every_clause_emitted_once_with_valid_ids() -> None:
    result = _agent().run(load_claim(CLAIMS, POLICIES, index=0))
    assert result.errors == []
    ids = [e.evidence_id for e in result.evidences]
    assert ids == [f"ev-contract-c-0{n}" for n in range(1, 6)]
    assert all(re.fullmatch(EVIDENCE_ID_PATTERN, i) for i in ids)


def test_evidence_carries_verbatim_clause_and_retrieval_trace() -> None:
    result = _agent().run(load_claim(CLAIMS, POLICIES, index=0))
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
    result = _agent(top_k=2).run(load_claim(CLAIMS, POLICIES, index=0))
    assert sum(e.attributes["retrieved"] for e in result.evidences) == 2
    assert sorted(e.attributes["retrieval_rank"] for e in result.evidences) == [1, 2, 3, 4, 5]


def test_fits_in_an_evidence_store_next_to_form_evidences() -> None:
    ctx = load_claim(CLAIMS, POLICIES, index=0)
    evidences = FormAgent().run(ctx).evidences + _agent().run(ctx).evidences
    store = EvidenceStore(
        claim_id="CLM-TEST",
        evidences=evidences,
        fraud=FraudAssessment(score=0.0),
        consistency=Consistency(status="consistent"),
    )
    assert {"ev-contract-c-01", "ev-policy-coverage"} <= store.evidence_ids()


def test_no_clauses_is_an_error_not_a_crash() -> None:
    result = ContractAgent([], BM25Retriever([])).run(load_claim(CLAIMS, POLICIES, index=0))
    assert result.evidences == []
    assert [e.state for e in result.errors] == [ErrorState.EXTRACTION_FAILED]


def test_unusable_claim_still_yields_clauses() -> None:
    """The clauses are needed to cite C-03 even when the claim form itself is broken."""
    ctx = ClaimContext(source_ref="x#", claim_id=None, claim=None)
    result = _agent().run(ctx)
    assert len(result.evidences) == 5


def test_missing_estimate_retrieves_evidence_clause(tmp_path: Path) -> None:
    claim = base_claim(attachments=["damage.svg"])
    ctx = load_claim(write_claim_dir(tmp_path, claim, files={"damage.svg": SVG}), POLICIES)
    assert "missing" in build_query(ctx)
    assert "C-03" in _retrieved(ctx, top_k=1)


def test_mechanical_failure_retrieves_exclusion_clause(tmp_path: Path) -> None:
    claim = base_claim(
        incident={"date": "2026-11-17", "type": "mechanical_failure", "description": "Engine."},
        attachments=["repair-estimate.txt"],
    )
    ctx = load_claim(write_claim_dir(tmp_path, claim, copies=[SAMPLE_TXT]), POLICIES)
    assert "C-02" in _retrieved(ctx, top_k=1)


def test_estimate_present_retrieves_deductible_clause(tmp_path: Path) -> None:
    claim = base_claim(attachments=["damage.svg", "repair-estimate.txt"])
    path = write_claim_dir(tmp_path, claim, files={"damage.svg": SVG}, copies=[SAMPLE_TXT])
    ctx = load_claim(path, POLICIES)
    assert "missing" not in build_query(ctx)
    assert {"C-01", "C-05"} <= _retrieved(ctx)


def test_extra_terms_bring_fraud_review_clause_into_retrieved_set() -> None:
    """Phase 5/6 pass consistency issues / fraud signals as extra terms to re-rank."""
    ctx = load_claim(CLAIMS, POLICIES, index=0)
    clauses = load_contract(CONTRACT)
    agent = ContractAgent(clauses, BM25Retriever(clauses), extra_terms=("material contradictions",))
    with_terms = {
        e.attributes["clause_id"] for e in agent.run(ctx).evidences if e.attributes["retrieved"]
    }
    assert "C-04" not in _retrieved(ctx)
    assert "C-04" in with_terms


@pytest.mark.parametrize("index", range(4))
def test_public_cases_all_clauses_available(index: int) -> None:
    """Whatever retrieval ranks, every clause stays citable (rule 2: no invalid citation)."""
    ctx = load_claims(CLAIMS, POLICIES)[index]
    clause_ids = {e.attributes["clause_id"] for e in _agent().run(ctx).evidences}
    assert clause_ids == {"C-01", "C-02", "C-03", "C-04", "C-05"}
