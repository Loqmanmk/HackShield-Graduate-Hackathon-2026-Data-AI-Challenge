"""Fraud-review threshold selection rule (ADR 0008), written before the test set existed.

Rule: on the validation sweep, take the threshold with the best F1 among the thresholds
that keep every public dev case's fraud flag right (`score >= t` exactly for the public
cases whose expected fraud risk is high). Ties go to the higher threshold: it flags fewer
claimants, which fits "fraud is a risk, never a verdict" (C-04).

The evaluation re-runs this rule on every run and reports it next to the configured value,
so a config change that leaves the rule's result shows up.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

RULE = (
    "max validation F1 over thresholds keeping every public fraud flag correct; "
    "ties -> higher threshold"
)


def public_flags_correct(
    threshold: float, public_scores: Sequence[float], public_truth: Sequence[bool]
) -> bool:
    return all(
        (score >= threshold) == truth
        for score, truth in zip(public_scores, public_truth, strict=True)
    )


def select_threshold(
    sweep: Sequence[Mapping[str, Any]],
    public_scores: Sequence[float],
    public_truth: Sequence[bool],
) -> dict[str, Any]:
    admissible = [
        row for row in sweep if public_flags_correct(row["threshold"], public_scores, public_truth)
    ]
    excluded = [row["threshold"] for row in sweep if row not in admissible]
    return {
        "rule": RULE,
        "selected": _best(admissible)["threshold"] if admissible else None,
        "unconstrained_best": _best(sweep)["threshold"] if sweep else None,
        "excluded_by_public": excluded,
    }


def _best(rows: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
    return max(rows, key=lambda row: (row["f1"] or 0.0, row["threshold"]))
