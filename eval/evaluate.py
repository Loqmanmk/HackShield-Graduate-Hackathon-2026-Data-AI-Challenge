"""Compute metrics -> results/metrics.json, results/metrics.md and results/plots/*.png.

    python -m eval.evaluate                      (defaults below)
    python -m vericlaim eval --validation eval/holdout --test eval/holdout_test \
        --public data/synthetic-dataset --out results/metrics.json

Three sets (ADR 0008): the validation holdout (seed 2026, the fraud threshold was selected
on it), the test holdout (seed 2027, never used for any choice: the final numbers) and the
4 public dev cases. Thresholds come from `Settings` as configured; the selection rule is
re-applied on the validation sweep and reported next to the configured value. The numbers
are also written into docs/report-notes.md (a generated block, replaced on each run).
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
from eval.report import NOTES_END, NOTES_START, metrics_markdown, notes_block, update_notes
from eval.runner import CaseOutcome, CaseSet, run_case_set
from eval.threshold import select_threshold
from eval.truth import load_holdout_truths, load_public_truths
from vericlaim.config import Settings

EXIT_OK, EXIT_USAGE = 0, 2
DEFAULT_VALIDATION = Path("eval/holdout")
DEFAULT_TEST = Path("eval/holdout_test")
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


def holdout_set(cases: Path, name: str) -> CaseSet:
    truths = load_holdout_truths(cases / "labels.json")
    return CaseSet(name, cases / "claims.json", cases / "policies.json", _contract(cases), truths)


def public_set(public: Path) -> CaseSet:
    truths = load_public_truths(public / "expected-results.json")
    return CaseSet(
        "public", public / "claims.json", public / "policies.json", _contract(public), truths
    )


def evaluate(sets: Sequence[CaseSet], settings: Settings) -> dict[str, Any]:
    """Metrics per set, plus the threshold selection re-applied on validation vs public."""
    outcomes = {case_set.name: run_case_set(case_set, settings) for case_set in sets}
    metrics = {name: score(found, settings) for name, found in outcomes.items()}
    return {
        "settings": _settings_summary(settings),
        "sets": metrics,
        "threshold_selection": _selection(metrics, outcomes, settings),
    }


def _selection(
    metrics: dict[str, dict[str, Any]],
    outcomes: dict[str, list[CaseOutcome]],
    settings: Settings,
) -> dict[str, Any]:
    public = outcomes["public"]
    selection = select_threshold(
        metrics["validation"]["fraud"]["sweep"],
        scoring.fraud_scores(public),
        [o.truth.suspicious for o in public],
    )
    configured = settings.fraud_review_threshold
    return {**selection, "configured": configured, "matches": selection["selected"] == configured}


def write_outputs(report: dict[str, Any], out: Path, settings: Settings) -> list[Path]:
    """metrics.json + metrics.md beside `out`, plots in `<out dir>/plots/`."""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    markdown = out.with_suffix(".md")
    markdown.write_text(metrics_markdown(report), encoding="utf-8")
    plots = write_plots(report["sets"], out.parent / "plots")
    return [out, markdown, *plots]


def _settings_summary(settings: Settings) -> dict[str, Any]:
    return {
        "fraud_review_threshold": settings.fraud_review_threshold,
        "fraud_band_medium": settings.fraud_band_medium,
        "arbiter_min_confidence": settings.arbiter_min_confidence,
        "image_backend": settings.image_backend,
        "llm_provider": settings.llm_provider,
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
    parser.add_argument(
        "--validation", type=Path, default=DEFAULT_VALIDATION, help="validation holdout"
    )
    parser.add_argument("--test", type=Path, default=DEFAULT_TEST, help="test holdout")
    parser.add_argument("--public", type=Path, default=DEFAULT_PUBLIC, help="public dataset")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="metrics.json path")
    parser.add_argument("--notes", type=Path, default=DEFAULT_NOTES, help="report notes")
    parser.add_argument("--no-notes", action="store_true", help="do not touch report notes")


def run(args: argparse.Namespace) -> int:
    settings = Settings()
    try:
        sets = [
            holdout_set(args.validation, "validation"),
            holdout_set(args.test, "test"),
            public_set(args.public),
        ]
    except FileNotFoundError as exc:
        print(f"error: {exc}")
        return EXIT_USAGE
    report = evaluate(sets, settings)
    written = write_outputs(report, args.out, settings)
    block = notes_block(report)
    if not args.no_notes:
        update_notes(args.notes, block)
        written.append(args.notes)
    print(block.removeprefix(NOTES_START).removesuffix(NOTES_END).strip())
    if not report["threshold_selection"]["matches"]:
        logger.warning("configured fraud threshold differs from the ADR 0008 rule's choice")
    print("\nwritten: " + ", ".join(p.as_posix() for p in written))
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_arguments(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
