"""Pure metric maths on plain lists: no pipeline import, so every number is unit-tested.

An undefined ratio (nothing to divide by) is None, never 0: a 0 would read as a measured
failure in the report when nothing was measured.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from typing import Any, TypeVar

L = TypeVar("L", bound=Hashable)


def rate(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear interpolation between closest ranks (numpy's default), q in [0, 100]."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q / 100
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def accuracy(truth: Sequence[Any], predicted: Sequence[Any]) -> float | None:
    _same_length(truth, predicted)
    return rate(sum(t == p for t, p in zip(truth, predicted, strict=True)), len(truth))


def confusion_matrix(
    truth: Sequence[L], predicted: Sequence[L], labels: Sequence[L]
) -> dict[L, dict[L, int]]:
    """matrix[true][predicted] = count; rows are the truth."""
    _same_length(truth, predicted)
    matrix = {t: dict.fromkeys(labels, 0) for t in labels}
    for t, p in zip(truth, predicted, strict=True):
        matrix[t][p] += 1
    return matrix


def per_class_precision_recall(
    truth: Sequence[L], predicted: Sequence[L], labels: Sequence[L]
) -> dict[L, dict[str, Any]]:
    """One-vs-rest precision / recall per label, with its support (true count)."""
    scores: dict[L, dict[str, Any]] = {}
    for label in labels:
        result = binary_prf([t == label for t in truth], [p == label for p in predicted])
        support = result["tp"] + result["fn"]
        scores[label] = {
            "precision": result["precision"],
            "recall": result["recall"],
            "support": support,
        }
    return scores


def binary_prf(truth: Sequence[bool], predicted: Sequence[bool]) -> dict[str, Any]:
    """Counts plus precision, recall and F1 (None when undefined)."""
    _same_length(truth, predicted)
    pairs = list(zip(truth, predicted, strict=True))
    tp = sum(t and p for t, p in pairs)
    fp = sum(p and not t for t, p in pairs)
    fn = sum(t and not p for t, p in pairs)
    tn = len(pairs) - tp - fp - fn
    precision, recall = rate(tp, tp + fp), rate(tp, tp + fn)
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": precision, "recall": recall, "f1": _f1(precision, recall),
    }  # fmt: skip


def threshold_sweep(
    scores: Sequence[float], truth: Sequence[bool], thresholds: Sequence[float]
) -> list[dict[str, Any]]:
    """Precision / recall / F1 when `score >= threshold` is flagged, per threshold."""
    rows = []
    for threshold in thresholds:
        flagged = [score >= threshold for score in scores]
        result = binary_prf(truth, flagged)
        rows.append(
            {
                "threshold": threshold,
                "precision": result["precision"],
                "recall": result["recall"],
                "f1": result["f1"],
                "flagged": sum(flagged),
            }
        )
    return rows


def _f1(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None or precision + recall == 0:
        return None
    return 2 * precision * recall / (precision + recall)


def _same_length(first: Sequence[Any], second: Sequence[Any]) -> None:
    if len(first) != len(second):
        raise ValueError(f"length mismatch: {len(first)} truths, {len(second)} predictions")
