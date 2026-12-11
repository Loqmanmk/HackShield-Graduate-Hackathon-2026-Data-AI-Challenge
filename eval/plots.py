"""PNG plots (matplotlib, Agg backend, optional `eval` extra).

Score histograms for validation and test; the threshold sweep on validation (where the
threshold is chosen, ADR 0008); confusion matrices and latency on test (the final set).

Adapter: matplotlib is imported here only. Without it the plots are skipped with a
warning and every number is still computed and written.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SUSPICIOUS_COLOUR, CLEAN_COLOUR, THRESHOLD_COLOUR = "#c0392b", "#2e86c1", "#333333"


def write_plots(sets: Mapping[str, Mapping[str, Any]], out_dir: Path) -> list[Path]:
    """Return the written files; an empty list when matplotlib is not installed."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        logger.warning("matplotlib missing: plots skipped (pip install -e '.[eval]')")
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    test = sets["test"]
    figures = {
        "fraud-score-histogram-validation.png": _histogram(
            plt, sets["validation"]["fraud"], "validation"
        ),
        "fraud-score-histogram-test.png": _histogram(plt, test["fraud"], "test"),
        "fraud-threshold-sweep-validation.png": _sweep(plt, sets["validation"]["fraud"]),
        "route-confusion-test.png": _confusion(plt, test["routing"]["confusion_matrix"], "Route"),
        "decision-confusion-test.png": _confusion(
            plt, test["decision"]["confusion_matrix"], "Decision"
        ),
        "latency-per-step-test.png": _latency(plt, test["latency"]["per_step_ms"]),
    }
    written = []
    for name, figure in figures.items():
        path = out_dir / name
        figure.savefig(path, dpi=130, bbox_inches="tight")
        plt.close(figure)
        written.append(path)
    return written


def _histogram(plt: Any, fraud: Mapping[str, Any], name: str) -> Any:
    figure, axis = plt.subplots(figsize=(7, 4))
    bins = [i / 20 for i in range(21)]
    axis.hist(
        [fraud["scores_clean"], fraud["scores_suspicious"]],
        bins=bins, stacked=True, color=[CLEAN_COLOUR, SUSPICIOUS_COLOUR],
        label=["not suspicious (label)", "suspicious (label)"],
    )  # fmt: skip
    axis.axvline(fraud["threshold"], color=THRESHOLD_COLOUR, linestyle="--",
                 label=f"review threshold {fraud['threshold']:.2f}")  # fmt: skip
    axis.set(xlabel="fraud-risk score", ylabel="claims", title=f"Fraud-risk scores ({name} set)")
    axis.legend(frameon=False)
    return figure


def _sweep(plt: Any, fraud: Mapping[str, Any]) -> Any:
    figure, axis = plt.subplots(figsize=(7, 4))
    thresholds = [row["threshold"] for row in fraud["sweep"]]
    for key, colour in (("precision", CLEAN_COLOUR), ("recall", SUSPICIOUS_COLOUR),
                        ("f1", THRESHOLD_COLOUR)):  # fmt: skip
        values = [row[key] if row[key] is not None else float("nan") for row in fraud["sweep"]]
        axis.plot(thresholds, values, marker="o", markersize=3, label=key, color=colour)
    axis.axvline(fraud["threshold"], color="grey", linestyle="--", label="configured threshold")
    axis.set(xlabel="threshold", ylabel="value", ylim=(0, 1.05),
             title="Validation: precision / recall vs threshold (selection set)")  # fmt: skip
    axis.legend(frameon=False)
    return figure


def _confusion(plt: Any, matrix: Mapping[str, Mapping[str, int]], what: str) -> Any:
    labels = list(matrix)
    cells = [[matrix[t][p] for p in labels] for t in labels]
    figure, axis = plt.subplots(figsize=(5, 4))
    axis.imshow(cells, cmap="Blues")
    axis.set_xticks(range(len(labels)), labels, rotation=30, ha="right")
    axis.set_yticks(range(len(labels)), labels)
    for row, values in enumerate(cells):
        for col, count in enumerate(values):
            axis.text(col, row, str(count), ha="center", va="center")
    axis.set(xlabel=f"predicted {what.lower()}", ylabel=f"expected {what.lower()}",
             title=f"{what} confusion matrix (test set)")  # fmt: skip
    return figure


def _latency(plt: Any, per_step: Mapping[str, Mapping[str, Any]]) -> Any:
    steps = list(per_step)
    figure, axis = plt.subplots(figsize=(7, 4))
    positions = range(len(steps))
    axis.barh([p - 0.2 for p in positions], [per_step[s]["mean"] for s in steps], 0.4,
              label="mean", color=CLEAN_COLOUR)  # fmt: skip
    axis.barh([p + 0.2 for p in positions], [per_step[s]["p95"] for s in steps], 0.4,
              label="p95", color=SUSPICIOUS_COLOUR)  # fmt: skip
    axis.set_yticks(list(positions), steps)
    axis.invert_yaxis()
    axis.set(xlabel="ms", title="Latency per pipeline step (test set)")
    axis.legend(frameon=False)
    return figure
