"""Synthetic PDF writer: deterministic, readable by pdfplumber, fixture in sync with TXT."""

from __future__ import annotations

from pathlib import Path

import pdfplumber

from eval.synth_pdf import text_pdf_bytes, write_text_pdf
from tests.conftest import SAMPLE_PDF, SAMPLE_TXT


def test_writer_is_deterministic() -> None:
    lines = ["Ligne 1", "Ligne 2"]
    assert text_pdf_bytes(lines) == text_pdf_bytes(lines)


def test_text_round_trips_through_pdfplumber(tmp_path: Path) -> None:
    lines = ["Montant (TTC): 10 EUR", r"back\slash", "Référence élevée"]
    path = write_text_pdf(lines, tmp_path / "x.pdf")
    with pdfplumber.open(path) as pdf:
        assert pdf.pages[0].extract_text().splitlines() == lines


def test_committed_sample_pdf_matches_its_txt_source() -> None:
    """Guards against the fixture drifting from repair-estimate.txt."""
    lines = SAMPLE_TXT.read_text(encoding="utf-8").splitlines()
    assert SAMPLE_PDF.read_bytes() == text_pdf_bytes(lines)
