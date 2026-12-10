"""Intake: both claim layouts load, policies join, attachments classify, nothing crashes."""

from __future__ import annotations

import hashlib
from pathlib import Path

from tests.conftest import (
    CLAIMS,
    POLICIES,
    SAMPLE_CLAIM,
    SAMPLE_TXT,
    base_claim,
    write_claim_dir,
)
from vericlaim.errors import ErrorState
from vericlaim.intake import build_context, load_claim, load_claims, load_policies
from vericlaim.schemas import PipelineError


def _states(errors: list[PipelineError]) -> list[ErrorState]:
    return [error.state for error in errors]


# ------------------------------------------------------------------ happy paths


def test_synthetic_claims_load_with_policy_joined() -> None:
    contexts = load_claims(CLAIMS, POLICIES)
    assert [c.claim_id for c in contexts] == [f"CLM-SYN-00{i}" for i in range(1, 5)]
    first = contexts[0]
    assert first.claim is not None
    assert first.policy is not None
    assert first.policy.policy_id == "POL-SYN-AUTO-001"
    assert first.errors == []
    assert [a.kind for a in first.attachments] == ["image", "document"]
    assert all(a.exists for a in first.attachments)
    assert first.source_ref == "claims.json#/0"
    assert first.policy_source_ref == "policies.json"


def test_attachment_paths_resolve_relative_to_claim_file() -> None:
    first = load_claims(CLAIMS, POLICIES)[0]
    document = first.attachments_of("document")[0]
    assert document.declared_path == "../sample-claim/repair-estimate.txt"
    assert document.path.resolve() == SAMPLE_TXT.resolve()


def test_reused_estimate_has_same_sha256_across_claims() -> None:
    contexts = load_claims(CLAIMS, POLICIES)
    expected = hashlib.sha256(SAMPLE_TXT.read_bytes()).hexdigest()
    first_doc = contexts[0].attachments_of("document")[0]
    third_doc = contexts[2].attachments_of("document")[0]
    assert first_doc.sha256 == third_doc.sha256 == expected


def test_load_claim_by_index() -> None:
    ctx = load_claim(CLAIMS, POLICIES, index=3)
    assert ctx.claim is not None
    assert ctx.claim.incident.type == "mechanical_failure"
    assert ctx.source_ref == "claims.json#/3"


def test_load_policies_indexes_by_id() -> None:
    policies = load_policies(POLICIES)
    assert sorted(policies) == [f"POL-SYN-AUTO-00{i}" for i in range(1, 5)]
    assert policies["POL-SYN-AUTO-004"].coverage == ["third_party_liability"]


def test_sample_claim_layout_loads_and_unknown_policy_is_invalid_input() -> None:
    ctx = load_claim(SAMPLE_CLAIM, POLICIES)
    assert ctx.claim is not None
    assert ctx.claim_id == "CLM-DEMO-001"
    assert ctx.source_ref == "claim.json#"
    assert ctx.policy is None
    assert _states(ctx.errors) == [ErrorState.INVALID_INPUT]
    assert "POL-SYN-001" in ctx.errors[0].message
    assert [a.kind for a in ctx.attachments] == ["image", "image", "image", "document"]
    estimate = ctx.attachments[3]
    assert estimate.declared_type == "pdf"  # declared type kept for traceability...
    assert estimate.kind == "document"  # ...but the extension decides the kind


def test_no_policies_file_is_invalid_input() -> None:
    ctx = load_claim(SAMPLE_CLAIM)
    assert ctx.claim is not None
    assert ctx.policy is None
    assert _states(ctx.errors) == [ErrorState.INVALID_INPUT]


# ------------------------------------------------------------------ broken inputs


def test_missing_attachment_is_flagged_not_crashed(tmp_path: Path) -> None:
    claim_path = write_claim_dir(tmp_path, base_claim(attachments=["ghost.png"]))
    ctx = load_claim(claim_path, POLICIES)
    assert ctx.claim is not None
    ghost = ctx.attachments[0]
    assert (ghost.kind, ghost.exists, ghost.sha256) == ("image", False, None)
    assert _states(ctx.errors) == [ErrorState.INVALID_INPUT]
    assert "ghost.png" in ctx.errors[0].message


def test_unsupported_attachment_type_is_invalid_input(tmp_path: Path) -> None:
    claim_path = write_claim_dir(
        tmp_path, base_claim(attachments=["notes.docx"]), files={"notes.docx": b"PK\x03\x04"}
    )
    ctx = load_claim(claim_path, POLICIES)
    assert ctx.attachments[0].kind == "unsupported"
    assert ctx.attachments[0].exists
    assert _states(ctx.errors) == [ErrorState.INVALID_INPUT]
    assert ".docx" in ctx.errors[0].message


def test_malformed_json_is_invalid_input(tmp_path: Path) -> None:
    claim_path = tmp_path / "claim.json"
    claim_path.write_text("{not json", encoding="utf-8")
    ctx = load_claim(claim_path, POLICIES)
    assert ctx.claim is None
    assert _states(ctx.errors) == [ErrorState.INVALID_INPUT]
    assert [c.claim is None for c in load_claims(claim_path, POLICIES)] == [True]


def test_schema_invalid_claim_keeps_its_id(tmp_path: Path) -> None:
    bad = base_claim(incident={"date": "17/11/2026", "description": "x"})
    ctx = load_claim(write_claim_dir(tmp_path, bad), POLICIES)
    assert ctx.claim is None
    assert ctx.claim_id == "CLM-TEST-001"
    assert _states(ctx.errors) == [ErrorState.INVALID_INPUT]


def test_missing_claims_file_is_invalid_input(tmp_path: Path) -> None:
    ctx = load_claim(tmp_path / "nope.json", POLICIES)
    assert ctx.claim is None
    assert _states(ctx.errors) == [ErrorState.INVALID_INPUT]


def test_index_out_of_range_is_invalid_input() -> None:
    ctx = load_claim(CLAIMS, POLICIES, index=99)
    assert ctx.claim is None
    assert _states(ctx.errors) == [ErrorState.INVALID_INPUT]


def test_broken_policies_file_keeps_claim(tmp_path: Path) -> None:
    broken = tmp_path / "policies.json"
    broken.write_text('[{"policy_id": "P"}]', encoding="utf-8")
    ctx = load_claim(CLAIMS, broken)
    assert ctx.claim is not None
    assert ctx.policy is None
    assert ErrorState.INVALID_INPUT in _states(ctx.errors)


def test_build_context_never_raises_on_garbage(tmp_path: Path) -> None:
    ctx = build_context("garbage", base_dir=tmp_path, policies={}, source_ref="x#")
    assert ctx.claim is None
    assert ctx.claim_id is None
    assert _states(ctx.errors) == [ErrorState.INVALID_INPUT]
