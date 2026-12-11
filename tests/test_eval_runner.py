"""Evaluation runner: simulation registry and a real run of the public set."""

from __future__ import annotations

from pathlib import Path

from eval.runner import MISSING_WEIGHTS, CaseSet, run_case_set, simulation_override
from eval.truth import load_public_truths
from tests.conftest import CLAIMS, CONTRACT, EXPECTED, POLICIES
from vericlaim.config import Settings


def test_missing_weights_simulation_selects_yolo_with_absent_weights() -> None:
    override = simulation_override("image_backend=yolo_missing_weights")
    assert override is not None
    degraded = override(Settings())
    assert degraded.image_backend == "yolo"
    assert degraded.image_yolo_weights == MISSING_WEIGHTS
    assert not Path(MISSING_WEIGHTS).exists()


def test_llm_simulations_are_not_applicable_before_the_llm_layer() -> None:
    assert simulation_override("llm=invalid_json") is None
    assert simulation_override("no-such=thing") is None
    assert simulation_override(None) is None


def test_public_set_runs_with_one_outcome_per_labelled_claim() -> None:
    truths = load_public_truths(EXPECTED)
    case_set = CaseSet("public", CLAIMS, POLICIES, CONTRACT, truths)
    outcomes = run_case_set(case_set, Settings())
    assert [o.truth.claim_id for o in outcomes] == sorted(truths)
    assert all(o.simulation_applied is None for o in outcomes)
    assert all(o.result.decision.trace is not None for o in outcomes)
