"""Pure metric maths (eval/metrics.py): hand-computed expectations."""

from __future__ import annotations

import pytest

from eval.metrics import (
    accuracy,
    binary_prf,
    confusion_matrix,
    mean,
    per_class_precision_recall,
    percentile,
    rate,
    threshold_sweep,
)


def test_accuracy_counts_exact_matches() -> None:
    assert accuracy(["a", "b", "c", "a"], ["a", "b", "a", "a"]) == pytest.approx(0.75)


def test_accuracy_of_nothing_is_none() -> None:
    assert accuracy([], []) is None


def test_accuracy_rejects_unequal_lengths() -> None:
    with pytest.raises(ValueError):
        accuracy(["a"], [])


def test_confusion_matrix_rows_are_truth_columns_are_predictions() -> None:
    matrix = confusion_matrix(["x", "x", "y"], ["x", "y", "y"], labels=("x", "y"))
    assert matrix == {"x": {"x": 1, "y": 1}, "y": {"x": 0, "y": 1}}


def test_per_class_precision_recall_handles_never_predicted_class() -> None:
    scores = per_class_precision_recall(["a", "b", "b"], ["a", "a", "a"], labels=("a", "b"))
    assert scores["a"] == {"precision": pytest.approx(1 / 3), "recall": 1.0, "support": 1}
    assert scores["b"] == {"precision": None, "recall": 0.0, "support": 2}


def test_binary_prf() -> None:
    result = binary_prf([True, True, False, False], [True, False, True, False])
    assert result["tp"] == 1 and result["fp"] == 1 and result["fn"] == 1 and result["tn"] == 1
    assert result["precision"] == 0.5 and result["recall"] == 0.5 and result["f1"] == 0.5


def test_binary_prf_without_positives_has_undefined_precision() -> None:
    result = binary_prf([True, False], [False, False])
    assert result["precision"] is None and result["recall"] == 0.0 and result["f1"] is None


def test_threshold_sweep_recall_never_increases_with_the_threshold() -> None:
    scores = [0.1, 0.4, 0.5, 0.7, 0.9]
    truth = [False, True, False, True, True]
    sweep = threshold_sweep(scores, truth, [0.0, 0.3, 0.5, 0.8, 1.0])
    recalls = [row["recall"] for row in sweep]
    assert recalls == sorted(recalls, reverse=True)
    assert sweep[1] == {
        "threshold": 0.3, "precision": 0.75, "recall": 1.0, "f1": pytest.approx(6 / 7),
        "flagged": 4,
    }  # fmt: skip


def test_percentile_interpolates_linearly() -> None:
    assert percentile([1.0, 2.0, 3.0, 4.0], 50) == pytest.approx(2.5)
    assert percentile(list(range(1, 101)), 95) == pytest.approx(95.05)
    assert percentile([], 95) is None


def test_mean_and_rate() -> None:
    assert mean([1.0, 2.0, 6.0]) == 3.0
    assert mean([]) is None
    assert rate(1, 4) == 0.25
    assert rate(0, 0) is None
