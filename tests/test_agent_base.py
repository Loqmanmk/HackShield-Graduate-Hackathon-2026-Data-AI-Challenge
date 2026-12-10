"""BaseAgent template method: timing, attribution and error capture."""

from __future__ import annotations

from tests.conftest import CLAIMS, POLICIES
from vericlaim.agents.base import Agent, BaseAgent, Extraction
from vericlaim.agents.document_agent import DocumentAgent
from vericlaim.agents.form_agent import FormAgent
from vericlaim.errors import ErrorState
from vericlaim.intake import ClaimContext, load_claim
from vericlaim.schemas import Evidence


class _ExplodingAgent(BaseAgent):
    name = "exploding_agent"

    def _extract(self, ctx: ClaimContext) -> Extraction:
        raise RuntimeError("kaboom")


class _EchoAgent(BaseAgent):
    name = "echo_agent"

    def _extract(self, ctx: ClaimContext) -> Extraction:
        evidence = Evidence(
            evidence_id="ev-form-echo", source_type="form", claim="Echo.", confidence=1.0
        )
        return Extraction(evidences=[evidence])


def _ctx() -> ClaimContext:
    return load_claim(CLAIMS, POLICIES)


def test_agent_exception_becomes_extraction_failed() -> None:
    result = _ExplodingAgent().run(_ctx())
    assert result.agent == "exploding_agent"
    assert result.evidences == []
    assert [e.state for e in result.errors] == [ErrorState.EXTRACTION_FAILED]
    assert result.errors[0].step == "exploding_agent"
    assert "kaboom" in result.errors[0].message
    assert result.latency_ms >= 0
    assert not result.ok


def test_evidences_are_stamped_with_extractor_and_latency() -> None:
    result = _EchoAgent().run(_ctx())
    assert result.ok
    [evidence] = result.evidences
    assert evidence.extractor == "echo_agent"
    assert evidence.latency_ms == result.latency_ms


def test_concrete_agents_satisfy_protocol() -> None:
    assert isinstance(FormAgent(), Agent)
    assert isinstance(DocumentAgent(), Agent)
