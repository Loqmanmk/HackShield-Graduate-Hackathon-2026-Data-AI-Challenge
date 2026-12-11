"""CLI: `run` and `batch` write per-claim outputs and the example decision."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.conftest import CLAIMS, POLICIES, SAMPLE_CLAIM
from vericlaim.cli import main


def test_batch_writes_one_file_per_claim_and_the_example(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["batch", str(CLAIMS), "--out", str(tmp_path)]) == 0
    written = sorted(p.name for p in tmp_path.glob("*.json"))
    assert written == [f"CLM-SYN-00{n}.json" for n in range(1, 5)] + ["example-decision.json"]

    payload = json.loads((tmp_path / "CLM-SYN-001.json").read_text("utf-8"))
    assert set(payload) == {"decision", "letter", "letters", "evidence_store"}
    assert payload["decision"]["trace"]["steps"]

    example = json.loads((tmp_path / "example-decision.json").read_text("utf-8"))
    assert example["claim_id"] == "CLM-SYN-001"
    assert example["eligible_amount_eur"] == 1550
    required = {"claim_id", "decision", "route", "fraud_risk", "citations", "confidence"}
    assert required <= set(example)

    out = capsys.readouterr().out
    assert "CLM-SYN-003" in out and "fraud_review" in out


def test_run_prints_one_decision(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", str(CLAIMS), "--index", "3", "--policies", str(POLICIES)]) == 0
    decision = json.loads(capsys.readouterr().out)["decision"]
    assert (decision["claim_id"], decision["decision"]) == ("CLM-SYN-004", "not_covered")


def test_sample_claim_without_known_policy_goes_to_review(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The sample claim's policy is not in policies.json: nothing is invented, C-03."""
    args = ["run", str(SAMPLE_CLAIM), "--policies", str(POLICIES), "--out", str(tmp_path)]
    args += ["--contract", str(CLAIMS.parent / "contracts" / "auto-policy-synthetic.md")]
    assert main(args) == 0
    decision = json.loads((tmp_path / "CLM-DEMO-001.json").read_text("utf-8"))["decision"]
    assert decision["route"] == "human_review"
    assert "C-03" in decision["citations"]


def test_missing_contract_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    claims = tmp_path / "claims.json"
    claims.write_text("[]", encoding="utf-8")
    assert main(["batch", str(claims), "--out", str(tmp_path / "out")]) == 2
    assert "contract" in capsys.readouterr().err
