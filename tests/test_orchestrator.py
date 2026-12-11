"""Orchestrator: fixed steps, isolated agents, degraded paths, per-step trace."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import CLAIMS, CONTRACT, POLICIES, base_claim, write_claim_dir
from vericlaim.agents.base import BaseAgent, Extraction
from vericlaim.config import Settings
from vericlaim.errors import ErrorState
from vericlaim.intake import ClaimContext, load_claim, load_claims
from vericlaim.letter import LETTER_FORBIDDEN_RE, draft_letter
from vericlaim.orchestrator import (
    EXTRACTION_AGENTS,
    PIPELINE_STEPS,
    ClaimResult,
    Pipeline,
    build_default_pipeline,
)
from vericlaim.schemas import ACCUSATORY_RE, Evidence


class _ExplodingAgent(BaseAgent[ClaimContext]):
    name = "exploding_agent"

    def _extract(self, source: ClaimContext) -> Extraction:
        raise RuntimeError("kaboom")


class _DuplicatingAgent(BaseAgent[ClaimContext]):
    """Emits an id the form agent also emits: the store cannot be built."""

    name = "duplicating_agent"

    def _extract(self, source: ClaimContext) -> Extraction:
        evidence = Evidence(
            evidence_id="ev-form-incident-date", source_type="form", claim="Dup.", confidence=1
        )
        return Extraction(evidences=[evidence])


@pytest.fixture(scope="module")
def pipeline() -> Pipeline:
    return build_default_pipeline(CONTRACT, Settings())


def _with_extra_agent(agent: BaseAgent[ClaimContext]) -> Pipeline:
    default = build_default_pipeline(CONTRACT, Settings())
    return Pipeline([*default.agents, agent], default.contract_agent, Settings())


def test_default_agents_come_from_the_registry() -> None:
    assert set(Settings().extraction_agents) <= set(EXTRACTION_AGENTS)
    names = [a.name for a in build_default_pipeline(CONTRACT, Settings()).agents]
    assert names == ["form_agent", "document_agent", "attachment_agent", "image_agent"]


def test_trace_records_every_step_in_order(pipeline: Pipeline) -> None:
    result = pipeline.run_claim(load_claim(CLAIMS, POLICIES, index=0))
    trace = result.decision.trace
    assert trace is not None and trace.claim_id == "CLM-SYN-001"
    assert [s.step for s in trace.steps] == list(PIPELINE_STEPS)
    assert all(s.status == "ok" and s.latency_ms >= 0 for s in trace.steps)
    assert trace.total_latency_ms > 0


def test_store_holds_extracted_contract_and_presence_evidences(pipeline: Pipeline) -> None:
    store = pipeline.run_claim(load_claim(CLAIMS, POLICIES, index=0)).store
    ids = store.evidence_ids()
    assert {"ev-form-incident-date", "ev-pdf-estimate-amount", "ev-contract-c-04"} <= ids
    assert "ev-img-damage-left-side-attachment" in ids


def test_retrieval_query_includes_phase5_findings(pipeline: Pipeline) -> None:
    """CLM-SYN-003's contradictions are passed to retrieval and pull C-04 into the top-k."""
    result = pipeline.run_batch(load_claims(CLAIMS, POLICIES))[2]
    c04 = result.store.get("ev-contract-c-04")
    assert "amount_mismatch" in c04.attributes["query"]
    assert "before the declared incident" in c04.attributes["query"]
    assert c04.attributes["retrieved"] is True


def test_failing_agent_does_not_crash_the_run() -> None:
    result = _with_extra_agent(_ExplodingAgent()).run_claim(load_claim(CLAIMS, POLICIES))
    assert result.decision.decision == "covered"  # the other agents still did their job
    assert ErrorState.EXTRACTION_FAILED in result.decision.error_states
    trace = result.decision.trace
    assert trace is not None and "exploding_agent" in trace.failed_steps()


def test_invalid_store_degrades_to_human_review_on_c03() -> None:
    result = _with_extra_agent(_DuplicatingAgent()).run_claim(load_claim(CLAIMS, POLICIES))
    decision = result.decision
    assert (decision.decision, decision.route) == ("undetermined", "human_review")
    assert "C-03" in decision.citations
    assert ErrorState.INVALID_INPUT in decision.error_states
    assert decision.status == "accepted"  # its citations still exist in the degraded store
    assert decision.trace is not None and "evidence_store" in decision.trace.failed_steps()


def test_unparseable_claim_is_routed_not_crashed(tmp_path: Path) -> None:
    path = tmp_path / "claim.json"
    path.write_text("{not json", encoding="utf-8")
    result = build_default_pipeline(CONTRACT, Settings()).run_claim(load_claim(path, POLICIES))
    assert result.decision.route == "human_review"
    assert result.decision.claim_id == "claim.json#"
    assert ErrorState.INVALID_INPUT in result.decision.error_states


def test_missing_attachment_file_is_missing_evidence(tmp_path: Path) -> None:
    claim = base_claim(attachments=["photo.svg", "estimate.txt"])
    ctx = load_claim(write_claim_dir(tmp_path, claim), POLICIES)
    decision = build_default_pipeline(CONTRACT, Settings()).run_claim(ctx).decision
    assert decision.route == "human_review"
    assert decision.fraud_risk == "unknown"
    assert "C-03" in decision.citations


def test_batch_registry_sees_reused_estimate(pipeline: Pipeline) -> None:
    results = pipeline.run_batch(load_claims(CLAIMS, POLICIES))
    first = results[0].store.fraud
    assert any(s.signal_id == "duplicate_document" for s in first.signal_details)
    alone = pipeline.run_claim(load_claim(CLAIMS, POLICIES, index=0)).store.fraud
    assert not any(s.signal_id == "duplicate_document" for s in alone.signal_details)


def test_letters_are_drafted_and_never_accusatory(pipeline: Pipeline) -> None:
    for result in pipeline.run_batch(load_claims(CLAIMS, POLICIES)):
        assert isinstance(result, ClaimResult)
        assert result.letter == draft_letter(result.decision)
        assert result.decision.claim_id in result.letter
        assert not ACCUSATORY_RE.search(result.letter)
        assert set(result.letters) == {"en", "fr"}
        assert result.letters["fr"] == draft_letter(result.decision, "fr")
        assert all(not LETTER_FORBIDDEN_RE.search(text) for text in result.letters.values())


class _PaddingRewriter:
    """A rewrite that invents an amount: it must be discarded, the template kept."""

    def rewrite(self, letter: str, language: str) -> str:
        return letter + "\nGoodwill gesture: 200 EUR."


class _PoliteRewriter:
    def rewrite(self, letter: str, language: str) -> str:
        return letter.replace("Kind regards", "Best regards")


def test_an_unfaithful_letter_rewrite_falls_back_to_the_template() -> None:
    default = build_default_pipeline(CONTRACT, Settings())
    padded = Pipeline(default.agents, default.contract_agent, Settings(), _PaddingRewriter())
    result = padded.run_claim(load_claim(CLAIMS, POLICIES, index=0))
    assert result.letter == draft_letter(result.decision, "en")
    assert "200 EUR" not in (result.letter or "")


def test_a_faithful_letter_rewrite_is_used() -> None:
    default = build_default_pipeline(CONTRACT, Settings())
    polite = Pipeline(default.agents, default.contract_agent, Settings(), _PoliteRewriter())
    result = polite.run_claim(load_claim(CLAIMS, POLICIES, index=0))
    assert "Best regards" in (result.letter or "")
