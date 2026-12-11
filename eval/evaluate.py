"""Compute metrics -> results/metrics.json, results/metrics.md and results/plots/*.png.

    python -m eval.evaluate --cases eval/holdout --public data/synthetic-dataset \
        --out results/metrics.json
    python -m vericlaim eval --cases eval/holdout --out results/metrics.json   (same thing)

Measures the holdout (never used for tuning) and, separately, the 4 public dev cases.
Thresholds come from `Settings` as configured: the threshold sweep shows what the holdout
would suggest, it does not change anything (ADR 0007). The numbers are also written into
docs/report-notes.md (a generated block, replaced on each run).
"""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from eval import scoring
from eval.examples import pick_examples
from eval.plots import write_plots
from eval.report import metrics_markdown, notes_block, update_notes
from eval.runner import CaseOutcome, CaseSet, run_case_set
from eval.truth import load_holdout_truths, load_public_truths
from vericlaim.config import Settings

EXIT_OK, EXIT_USAGE = 0, 2
DEFAULT_CASES = Path("eval/holdout")
DEFAULT_PUBLIC = Path("data/synthetic-dataset")
DEFAULT_OUT = Path("results/metrics.json")
DEFAULT_NOTES = Path("docs/report-notes.md")

logger = logging.getLogger(__name__)


def score(outcomes: Sequence[CaseOutcome], settings: Settings) -> dict[str, Any]:
    """Every metric section for one set of outcomes."""
    threshold = settings.fraud_review_threshold
    return {
        "decision": scoring.decision_metrics(outcomes),
        "routing": scoring.routing_metrics(outcomes),
        "citations": scoring.citation_metrics(outcomes),
        "fraud": scoring.fraud_metrics(outcomes, threshold),
        "eligible_amount": scoring.eligible_amount_metrics(outcomes),
        "extraction": scoring.extraction_metrics(outcomes),
        "robustness": scoring.robustness_metrics(outcomes),
        "latency": scoring.latency_metrics(outcomes),
        "cost": scoring.cost_metrics(outcomes),
        "degradation": scoring.degradation_metrics(outcomes),
        "examples": pick_examples(outcomes, threshold),
    }


def holdout_set(cases: Path) -> CaseSet:
    truths = load_holdout_truths(cases / "labels.json")
    return CaseSet(
        "holdout", cases / "claims.json", cases / "policies.json", _contract(cases), truths
    )


def public_set(public: Path) -> CaseSet:
    truths = load_public_truths(public / "expected-results.json")
    return CaseSet(
        "public", public / "claims.json", public / "policies.json", _contract(public), truths
    )


def evaluate(sets: Sequence[CaseSet], settings: Settings) -> dict[str, dict[str, Any]]:
    return {case_set.name: score(run_case_set(case_set, settings), settings) for case_set in sets}


def write_outputs(metrics: dict[str, dict[str, Any]], out: Path, settings: Settings) -> list[Path]:
    """metrics.json + metrics.md beside `out`, plots in `<out dir>/plots/`."""
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"settings": _settings_summary(settings), **metrics}
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    markdown = out.with_suffix(".md")
    markdown.write_text(metrics_markdown(metrics), encoding="utf-8")
    plots = write_plots(metrics["holdout"], out.parent / "plots")
    return [out, markdown, *plots]


def _settings_summary(settings: Settings) -> dict[str, Any]:
    return {
        "fraud_review_threshold": settings.fraud_review_threshold,
        "fraud_band_medium": settings.fraud_band_medium,
        "arbiter_min_confidence": settings.arbiter_min_confidence,
        "image_backend": settings.image_backend,
        "amount_ratio_mild": settings.amount_ratio_mild,
        "amount_ratio_strong": settings.amount_ratio_strong,
    }


def _contract(folder: Path) -> Path:
    found = sorted((folder / "contracts").glob("*.md"))
    if not found:
        raise FileNotFoundError(f"no contract in {folder / 'contracts'}")
    return found[0]


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Shared with `python -m vericlaim eval`."""
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES, help="holdout folder")
    parser.add_argument("--public", type=Path, default=DEFAULT_PUBLIC, help="public dataset")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="metrics.json path")
    parser.add_argument("--notes", type=Path, default=DEFAULT_NOTES, help="report notes")
    parser.add_argument("--no-notes", action="store_true", help="do not touch report notes")


def run(args: argparse.Namespace) -> int:
    settings = Settings()
    try:
        sets = [holdout_set(args.cases), public_set(args.public)]
    except FileNotFoundError as exc:
        print(f"error: {exc}")
        return EXIT_USAGE
    metrics = evaluate(sets, settings)
    written = write_outputs(metrics, args.out, settings)
    if not args.no_notes:
        update_notes(args.notes, notes_block(metrics))
        written.append(args.notes)
    print(notes_block(metrics).split("\n\n", 2)[2].rsplit("\n\n", 2)[0])
    print("\nwritten: " + ", ".join(p.as_posix() for p in written))
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_arguments(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
