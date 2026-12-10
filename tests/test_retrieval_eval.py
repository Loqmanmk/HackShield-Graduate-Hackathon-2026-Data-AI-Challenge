"""Retrieval evaluation: recall@k is computed from the dataset's expected citations."""

from __future__ import annotations

from eval.retrieval_eval import evaluate, recall_at_k
from tests.conftest import CLAIMS, CONTRACT, EXPECTED, POLICIES


def test_recall_at_k() -> None:
    ranked = ["C-05", "C-02", "C-01", "C-04", "C-03"]
    assert recall_at_k(ranked, ["C-01", "C-05"], 1) == 0.5
    assert recall_at_k(ranked, ["C-01", "C-05"], 3) == 1.0
    assert recall_at_k(ranked, [], 1) == 1.0


def test_evaluate_public_cases() -> None:
    report = evaluate(CLAIMS, POLICIES, CONTRACT, EXPECTED)
    assert report["n_cases"] == 4
    assert report["mean"]["recall@5"] == 1.0  # every clause is ranked, so all are reachable
    by_id = {c["claim_id"]: c for c in report["cases"]}
    assert by_id["CLM-SYN-002"]["recall@1"] == 1.0  # missing estimate -> C-03 first
    assert by_id["CLM-SYN-004"]["recall@1"] == 1.0  # mechanical failure -> C-02 first


def test_phase5_findings_do_not_lower_recall() -> None:
    report = evaluate(CLAIMS, POLICIES, CONTRACT, EXPECTED)
    for k in (1, 3, 5):
        assert report["mean"][f"recall@{k}"] >= report["mean_without_findings"][f"recall@{k}"]
    by_id = {c["claim_id"]: c for c in report["cases"]}
    assert "C-04" in by_id["CLM-SYN-003"]["ranking"][:3]  # contradictions -> fraud review
