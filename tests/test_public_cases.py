"""The 4 public dev cases end to end, against the ground-truth table (CLAUDE.md §3).

Decision / route / fraud risk / required citations come from expected-results.json; the
eligible amount (1850 - 300) is the evaluator guide's figure. Never the only test set.
"""

from __future__ import annotations

import json

import pytest

from tests.conftest import CLAIMS, CONTRACT, EXPECTED, POLICIES
from vericlaim.citations import validate
from vericlaim.config import Settings
from vericlaim.intake import load_claims
from vericlaim.orchestrator import ClaimResult, build_default_pipeline

EXPECTED_ROWS = {row["claim_id"]: row for row in json.loads(EXPECTED.read_text("utf-8"))}
EXPECTED_ELIGIBLE = {"CLM-SYN-001": 1550}


@pytest.fixture(scope="module")
def results() -> dict[str, ClaimResult]:
    pipeline = build_default_pipeline(CONTRACT, Settings())
    batch = pipeline.run_batch(load_claims(CLAIMS, POLICIES))
    return {r.decision.claim_id: r for r in batch}


@pytest.mark.parametrize("claim_id", sorted(EXPECTED_ROWS))
def test_matches_ground_truth(results: dict[str, ClaimResult], claim_id: str) -> None:
    expected, decision = EXPECTED_ROWS[claim_id], results[claim_id].decision
    assert decision.decision == expected["coverage_decision"]
    assert decision.route == expected["route"]
    assert decision.fraud_risk == expected["fraud_risk"]
    assert set(expected["required_citations"]) <= set(decision.citations)
    assert decision.status == "accepted"
    assert decision.eligible_amount_eur == EXPECTED_ELIGIBLE.get(claim_id)


@pytest.mark.parametrize("claim_id", sorted(EXPECTED_ROWS))
def test_zero_invalid_citations(results: dict[str, ClaimResult], claim_id: str) -> None:
    result = results[claim_id]
    assert validate(result.decision, result.store) == []


def test_store_dumps_to_the_contract(results: dict[str, ClaimResult]) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(
        (CLAIMS.parents[2] / "contracts" / "evidence-store.schema.json").read_text("utf-8")
    )
    for result in results.values():
        jsonschema.validate(result.store.to_contract_json(), schema)
