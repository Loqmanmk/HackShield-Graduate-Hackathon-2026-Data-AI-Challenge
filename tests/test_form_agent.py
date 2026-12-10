"""Form agent: deterministic, field-level exact evidences from the claim form and policy."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.conftest import CLAIMS, POLICIES, SAMPLE_CLAIM
from vericlaim.agents.form_agent import FormAgent
from vericlaim.intake import build_context, load_claim
from vericlaim.schemas import EVIDENCE_ID_PATTERN, Evidence


def _by_id(evidences: list[Evidence]) -> dict[str, Evidence]:
    return {e.evidence_id: e for e in evidences}


def test_synthetic_claim_fields_exact() -> None:
    result = FormAgent().run(load_claim(CLAIMS, POLICIES, index=0))
    assert result.errors == []
    ev = _by_id(result.evidences)
    assert set(ev) == {
        "ev-form-incident-date",
        "ev-form-incident-type",
        "ev-form-incident-description",
        "ev-form-declared-amount",
        "ev-policy-dates",
        "ev-policy-coverage",
        "ev-policy-deductible",
    }
    assert ev["ev-form-incident-date"].attributes == {"incident_date": "2026-11-17"}
    assert ev["ev-form-incident-type"].attributes == {"incident_type": "collision"}
    assert ev["ev-form-incident-description"].attributes == {
        "description": "Lateral impact while parking.",
        "word_count": 4,
    }
    assert ev["ev-form-declared-amount"].attributes == {"amount_eur": 1850}
    assert ev["ev-policy-dates"].attributes == {
        "policy_id": "POL-SYN-AUTO-001",
        "effective_from": "2026-01-01",
        "effective_to": "2026-12-31",
    }
    assert ev["ev-policy-coverage"].attributes == {
        "policy_id": "POL-SYN-AUTO-001",
        "coverage": ["collision_damage", "theft", "glass"],
    }
    assert ev["ev-policy-deductible"].attributes == {
        "policy_id": "POL-SYN-AUTO-001",
        "deductible_eur": 300,
    }


def test_source_types_refs_and_confidence() -> None:
    ev = _by_id(FormAgent().run(load_claim(CLAIMS, POLICIES, index=0)).evidences)
    assert ev["ev-form-incident-date"].source_type == "form"
    assert ev["ev-form-incident-date"].source_ref == "claims.json#/0/incident/date"
    assert ev["ev-policy-deductible"].source_type == "contract"
    assert ev["ev-policy-deductible"].source_ref == "policies.json#POL-SYN-AUTO-001/deductible_eur"
    assert all(e.confidence == 1.0 for e in ev.values())
    assert all(e.extractor == "form_agent" for e in ev.values())


def test_mechanical_failure_type_is_reported_as_declared() -> None:
    ev = _by_id(FormAgent().run(load_claim(CLAIMS, POLICIES, index=3)).evidences)
    assert ev["ev-form-incident-type"].attributes == {"incident_type": "mechanical_failure"}
    assert ev["ev-policy-coverage"].attributes["coverage"] == ["third_party_liability"]


def test_declaration_delay_from_sample_claim() -> None:
    result = FormAgent().run(load_claim(SAMPLE_CLAIM, POLICIES))
    ev = _by_id(result.evidences)
    assert ev["ev-form-declaration-delay"].attributes == {
        "declared_at": "2026-11-18T09:30:00+00:00",
        "delay_days": 1,
    }
    assert ev["ev-form-declared-amount"].attributes == {"amount_eur": 1850}
    assert ev["ev-form-incident-date"].source_ref == "claim.json#/incident/date"
    # no incident type in the sample layout and its policy is unknown: nothing invented
    assert "ev-form-incident-type" not in ev
    assert not any(evidence_id.startswith("ev-policy-") for evidence_id in ev)
    assert result.errors == []  # intake already reported the unknown policy


def test_no_declared_at_means_no_delay_evidence() -> None:
    ev = _by_id(FormAgent().run(load_claim(CLAIMS, POLICIES, index=1)).evidences)
    assert "ev-form-declaration-delay" not in ev


def test_invalid_claim_yields_nothing_and_does_not_crash(tmp_path: Path) -> None:
    ctx = build_context({"claim_id": "X"}, base_dir=tmp_path, policies={}, source_ref="x#")
    result = FormAgent().run(ctx)
    assert result.evidences == []
    assert result.errors == []


@pytest.mark.parametrize("index", range(4))
def test_all_ids_match_contract_pattern(index: int) -> None:
    result = FormAgent().run(load_claim(CLAIMS, POLICIES, index=index))
    assert all(re.fullmatch(EVIDENCE_ID_PATTERN, e.evidence_id) for e in result.evidences)
