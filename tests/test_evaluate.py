"""End-to-end evaluation on the 4 public cases (fast); the 60-case run is the CLI's job."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from eval.evaluate import evaluate, public_set, write_outputs
from eval.report import NOTES_END, NOTES_START, notes_block, update_notes
from tests.conftest import SYN_DIR
from vericlaim.cli import main
from vericlaim.config import Settings

Report = dict[str, Any]


@pytest.fixture(scope="module")
def report() -> dict[str, Any]:
    """The public cases stand in for validation and test, so the run stays fast."""
    public = public_set(SYN_DIR)
    sets = [replace(public, name="validation"), replace(public, name="test"), public]
    return evaluate(sets, Settings())


def test_public_cases_are_all_correct_with_zero_invalid_citations(report: Report) -> None:
    public = report["sets"]["public"]
    assert public["decision"]["decision_and_route_accuracy"] == 1.0
    assert public["citations"]["invalid_citation_rate"] == 0.0
    assert public["citations"]["supports_conclusion_rate"] == 1.0
    assert public["examples"]["errors"] == []


def test_configured_threshold_is_admissible_under_the_selection_rule(report: Report) -> None:
    selection = report["threshold_selection"]
    assert selection["configured"] not in selection["excluded_by_public"]


def test_outputs_are_written(report: Report, tmp_path: Path) -> None:
    out = tmp_path / "metrics.json"
    written = write_outputs(report, out, Settings())
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["settings"]["fraud_review_threshold"] == Settings().fraud_review_threshold
    assert "Invalid-citation rate" in out.with_suffix(".md").read_text(encoding="utf-8")
    pytest.importorskip("matplotlib")
    assert len([p for p in written if p.suffix == ".png"]) == 6


def test_report_notes_block_is_replaced_not_appended(report: Report, tmp_path: Path) -> None:
    notes = tmp_path / "notes.md"
    notes.write_text("# Notes\n\nkeep me\n", encoding="utf-8")
    update_notes(notes, notes_block(report))
    update_notes(notes, notes_block(report))
    text = notes.read_text(encoding="utf-8")
    assert text.count(NOTES_START) == 1 and text.count(NOTES_END) == 1
    assert "keep me" in text


def test_cli_eval_delegates_and_reports_a_missing_holdout(tmp_path: Path) -> None:
    assert main(["eval", "--validation", str(tmp_path / "none"), "--no-notes"]) == 2
