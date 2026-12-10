"""Public dev cases through the real agents: fraud risk and consistency match the guide.

Expected values come from expected-results.json (fraud_risk); consistency expectations are
ours and documented in docs/report-notes.md.
"""

from __future__ import annotations

import json

import pytest

from tests.conftest import CLAIMS, EXPECTED, POLICIES
from vericlaim.agents.document_agent import DocumentAgent
from vericlaim.agents.form_agent import FormAgent
from vericlaim.config import Settings
from vericlaim.consistency import audit
from vericlaim.fraud import FraudContext, assess, build_document_registry
from vericlaim.intake import ClaimContext, load_claims
from vericlaim.schemas import Evidence

EXPECTED_RISK = {e["claim_id"]: e["fraud_risk"] for e in json.loads(EXPECTED.read_text("utf-8"))}
EXPECTED_CONSISTENCY = {
    "CLM-SYN-001": "consistent",
    "CLM-SYN-002": "ambiguous",  # no estimate: nothing to cross-check
    "CLM-SYN-003": "inconsistent",
    "CLM-SYN-004": "inconsistent",  # estimate predates the incident; declined on C-02 anyway
}


def _evidences(ctx: ClaimContext) -> list[Evidence]:
    return FormAgent().run(ctx).evidences + DocumentAgent().run(ctx).evidences


@pytest.fixture(scope="module")
def batch() -> list[tuple[ClaimContext, list[Evidence]]]:
    return [(ctx, _evidences(ctx)) for ctx in load_claims(CLAIMS, POLICIES)]


def test_fraud_risk_matches_expected(batch: list[tuple[ClaimContext, list[Evidence]]]) -> None:
    registry = build_document_registry({ctx.claim_id or "": evs for ctx, evs in batch})
    for ctx, evidences in batch:
        context = FraudContext(claim_id=ctx.claim_id, document_registry=registry)
        assessment = assess(evidences, Settings(), context=context)
        assert assessment.risk_level == EXPECTED_RISK[ctx.claim_id], (ctx.claim_id, assessment)


def test_consistency_matches_expected(batch: list[tuple[ClaimContext, list[Evidence]]]) -> None:
    for ctx, evidences in batch:
        assert audit(evidences, Settings()).status == EXPECTED_CONSISTENCY[ctx.claim_id]


def test_registry_sees_the_reused_estimate(
    batch: list[tuple[ClaimContext, list[Evidence]]],
) -> None:
    registry = build_document_registry({ctx.claim_id or "": evs for ctx, evs in batch})
    assert max(len(claims) for claims in registry.values()) == 3
