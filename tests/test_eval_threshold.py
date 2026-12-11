"""Threshold selection rule (ADR 0008): best validation F1 under the public constraint."""

from __future__ import annotations

from typing import Any

from eval.threshold import public_flags_correct, select_threshold


def _row(threshold: float, f1: float | None) -> dict[str, Any]:
    return {"threshold": threshold, "precision": None, "recall": None, "f1": f1, "flagged": 0}


SWEEP = [_row(0.10, 0.60), _row(0.15, 0.76), _row(0.20, 0.73), _row(0.25, 0.73), _row(0.30, 0.67)]
PUBLIC_SCORES = [0.15, 0.0, 1.0, 0.0]
PUBLIC_TRUTH = [False, False, True, False]


def test_public_constraint() -> None:
    assert not public_flags_correct(0.15, PUBLIC_SCORES, PUBLIC_TRUTH)
    assert public_flags_correct(0.20, PUBLIC_SCORES, PUBLIC_TRUTH)
    assert not public_flags_correct(1.01, PUBLIC_SCORES, PUBLIC_TRUTH)


def test_best_f1_that_keeps_the_public_cases_and_ties_go_to_the_higher_threshold() -> None:
    selection = select_threshold(SWEEP, PUBLIC_SCORES, PUBLIC_TRUTH)
    assert selection["selected"] == 0.25
    assert selection["unconstrained_best"] == 0.15
    assert selection["excluded_by_public"] == [0.10, 0.15]


def test_no_admissible_threshold_selects_nothing() -> None:
    selection = select_threshold(SWEEP, [0.9], [False])
    assert selection["selected"] is None
