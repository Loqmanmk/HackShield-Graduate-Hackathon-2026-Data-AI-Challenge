"""Concrete examples for the report: correct predictions, errors, fraud FP and FN.

Each example carries its reason: the label's rationale (why that outcome is expected) and
what the pipeline said (explanation, fraud-risk signals, error states).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from eval.runner import CaseOutcome
from eval.scoring import fraud_flags

MAX_CORRECT = 6
MAX_TEXT = 240


def pick_examples(outcomes: Sequence[CaseOutcome], threshold: float) -> dict[str, Any]:
    flags = fraud_flags(outcomes, threshold)
    errors = [o for o in outcomes if not _matches(o)]
    fp = [
        o for o, flagged in zip(outcomes, flags, strict=True) if flagged and not o.truth.suspicious
    ]
    fn = [
        o for o, flagged in zip(outcomes, flags, strict=True) if o.truth.suspicious and not flagged
    ]
    return {
        "correct": [_example(o) for o in _one_per_category(outcomes)][:MAX_CORRECT],
        "errors": [_example(o) for o in errors],
        "fraud_false_positives": [_example(o) for o in fp],
        "fraud_false_negatives": [_example(o) for o in fn],
    }


def _matches(outcome: CaseOutcome) -> bool:
    d = outcome.result.decision
    return d.decision == outcome.truth.expected_decision and d.route == outcome.truth.expected_route


def _one_per_category(outcomes: Sequence[CaseOutcome]) -> list[CaseOutcome]:
    """Diverse correct examples: the first correct case of each category."""
    seen: dict[str, CaseOutcome] = {}
    for outcome in outcomes:
        if _matches(outcome):
            seen.setdefault(outcome.truth.category, outcome)
    return list(seen.values())


def _example(outcome: CaseOutcome) -> dict[str, Any]:
    truth, d = outcome.truth, outcome.result.decision
    return {
        "claim_id": truth.claim_id,
        "category": truth.category,
        "difficulty": truth.difficulty,
        "expected": f"{truth.expected_decision} / {truth.expected_route}",
        "got": f"{d.decision} / {d.route}",
        "suspicious": truth.suspicious,
        "fraud_score": d.fraud_score,
        "why_expected": _short(truth.rationale),
        "pipeline_explanation": _short(d.explanation),
        "fraud_signals": [_short(s) for s in d.fraud_signals],
        "error_states": sorted({s.value for s in d.error_states}),
    }


def _short(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"
