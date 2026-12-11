import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from app.streamlit_app import (
    _detection_bounds,
    _inject_invalid_citation,
    _run_blind_arbiter,
    _run_builtin_perturbation,
    _run_dataset,
    _run_uploaded,
    build_upload_payload,
)
from vericlaim.orchestrator import ClaimResult

ROOT = Path(__file__).resolve().parents[1]


def _saved_result(claim_id: str) -> dict:
    payload = json.loads((ROOT / "results" / f"{claim_id}.json").read_text(encoding="utf-8"))
    payload["store"] = payload.pop("evidence_store")
    return {"claim_id": claim_id, "result": payload}


def test_upload_paths_are_reduced_to_filenames() -> None:
    payload = build_upload_payload(
        json.dumps(
            {
                "claim_id": "UPLOAD-001",
                "policy_id": "POL-SYN-AUTO-001",
                "incident": {"date": "2026-11-17", "type": "collision"},
                "attachments": ["../../outside/damage.svg", {"path": "estimates/repair.txt"}],
            }
        ).encode(),
        None,
        [("damage.svg", b"<svg/>"), ("repair.txt", b"Estimate")],
    )
    uploaded_claim = json.loads(payload["claims"])
    assert uploaded_claim["attachments"] == ["damage.svg", {"path": "repair.txt"}]
    assert set(payload["attachments"]) == {"damage.svg", "repair.txt"}


def test_upload_rejects_duplicate_sanitized_filenames() -> None:
    claim = json.dumps({"claim_id": "UPLOAD-001"}).encode()
    try:
        build_upload_payload(
            claim,
            None,
            [("folder-a/image.png", b"a"), ("folder-b/image.png", b"b")],
        )
    except ValueError as exc:
        assert "More than one uploaded file" in str(exc)
    else:
        raise AssertionError("Duplicate upload names should be rejected.")


def test_uploaded_claim_can_run_without_local_attachment_paths() -> None:
    claim = {
        "claim_id": "UPLOAD-001",
        "policy_id": "POL-SYN-AUTO-001",
        "incident": {"date": "2026-11-17", "type": "collision"},
        "estimated_amount_eur": 1000,
        "attachments": [],
    }
    payload = build_upload_payload(json.dumps(claim).encode(), None, [])
    records = _run_uploaded(payload)
    result = ClaimResult.model_validate(records[0]["result"])
    assert result.decision.route == "human_review"
    assert result.decision.decision == "undetermined"


def test_corrupt_image_only_changes_selected_uploaded_claim(monkeypatch) -> None:
    claims = [
        {"claim_id": "UPLOAD-001", "attachments": ["first.svg"]},
        {"claim_id": "UPLOAD-002", "attachments": ["second.svg"]},
    ]
    payload = build_upload_payload(
        json.dumps(claims).encode(),
        None,
        [("first.svg", b"first image"), ("second.svg", b"second image")],
    )
    observed = {}

    def fake_load_claims(claims_path, _policies_path):
        observed["first"] = (claims_path.parent / "first.svg").read_bytes()
        observed["second"] = (claims_path.parent / "second.svg").read_bytes()
        return []

    class FakePipeline:
        def run_batch(self, _contexts):
            return []

    monkeypatch.setattr("app.streamlit_app.load_claims", fake_load_claims)
    monkeypatch.setattr("app.streamlit_app.build_default_pipeline", lambda *_args: FakePipeline())

    _run_uploaded(payload, "corrupt_image", "UPLOAD-002")

    assert observed == {
        "first": b"first image",
        "second": b"not a decodable image",
    }


def test_image_overlay_requires_model_box_coordinates() -> None:
    evidence = [
        SimpleNamespace(attributes={"frame_region": "center"}),
        SimpleNamespace(attributes={"bbox_xyxy": [0.1, 0.2, 0.5, 0.8]}),
    ]
    assert _detection_bounds(evidence, 1000, 500) == [(100, 100, 500, 400)]
    assert _detection_bounds(evidence[:1], 1000, 500) == []


def test_blind_arbiter_runs_without_file_reads() -> None:
    result = ClaimResult.model_validate(_saved_result("CLM-SYN-001")["result"])
    replay = _run_blind_arbiter(result.store)
    assert replay.decision == result.decision.decision
    assert replay.route == result.decision.route
    assert replay.citations == result.decision.citations


def test_invalid_citation_is_rejected_by_existing_validator() -> None:
    rejected = _inject_invalid_citation(_saved_result("CLM-SYN-001"))
    result = ClaimResult.model_validate(rejected["result"])
    assert result.decision.status == "rejected"
    assert result.decision.route == "human_review"
    assert any(error.state == "citation_invalid" for error in result.decision.errors)


def test_removing_estimate_routes_public_claim_to_review() -> None:
    result = _run_builtin_perturbation("Public cases", "CLM-SYN-001", "remove_estimate")
    assert result.decision.route == "human_review"
    assert result.decision.decision == "undetermined"


@pytest.mark.parametrize(
    ("claim_id", "decision", "route"),
    [
        ("CLM-SYN-001", "covered", "automatic"),
        ("CLM-SYN-002", "undetermined", "human_review"),
        ("CLM-SYN-003", "undetermined", "fraud_review"),
        ("CLM-SYN-004", "not_covered", "automatic"),
    ],
)
def test_public_cases_match_expected_outcomes(claim_id: str, decision: str, route: str) -> None:
    records = _run_dataset("Public cases")
    result = next(
        ClaimResult.model_validate(item["result"])
        for item in records
        if item["claim_id"] == claim_id
    )
    assert result.decision.decision == decision
    assert result.decision.route == route


@pytest.mark.parametrize(
    ("mutation", "decision", "route"),
    [
        ("shift_date", "not_covered", "automatic"),
        ("corrupt_image", "undetermined", "human_review"),
    ],
)
def test_perturbations_change_the_expected_route(mutation: str, decision: str, route: str) -> None:
    result = _run_builtin_perturbation("Public cases", "CLM-SYN-001", mutation)
    assert result.decision.decision == decision
    assert result.decision.route == route


def test_streamlit_page_renders_without_runtime_errors() -> None:
    app = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=60).run()
    assert not app.exception
    assert [element.value for element in app.title] == ["VeriClaim"]
    assert [element.label for element in app.tabs] == [
        "Case review",
        "Perturbation lab",
        "Metrics",
    ]


def test_decision_letter_can_be_rendered_in_french() -> None:
    app = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=60).run()
    language = next(element for element in app.selectbox if element.label == "Letter language")

    language.set_value("Français").run()

    assert not app.exception
    assert any("Madame, Monsieur," in element.value for element in app.text)


def test_holdout_datasets_are_selectable_in_streamlit() -> None:
    app = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=90).run()
    claim_selector = next(element for element in app.selectbox if element.label == "Claim")
    assert len(claim_selector.options) == 4

    for dataset_name in ("Validation holdout", "Held-out test set"):
        app.radio[0].set_value(dataset_name).run()
        assert not app.exception
        claim_selector = next(element for element in app.selectbox if element.label == "Claim")
        assert len(claim_selector.options) == 60
