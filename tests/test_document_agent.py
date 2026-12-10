"""Document agent: exact field extraction from TXT and real PDF, and broken-file handling."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest

from eval.synth_pdf import text_pdf_bytes
from tests.conftest import (
    CLAIMS,
    POLICIES,
    SAMPLE_PDF,
    SAMPLE_TXT,
    base_claim,
    write_claim_dir,
)
from vericlaim.agents.base import AgentResult
from vericlaim.agents.document_agent import DocumentAgent, RegexEstimateExtractor
from vericlaim.errors import ErrorState
from vericlaim.intake import load_claim
from vericlaim.schemas import Evidence

FIELD_IDS = [
    "ev-pdf-estimate-amount",
    "ev-pdf-estimate-date",
    "ev-pdf-estimate-zone",
    "ev-pdf-estimate-reference",
]
EXPECTED_ATTRIBUTES = {
    "ev-pdf-estimate-amount": {"amount": 1850.0, "currency": "EUR", "amount_eur": 1850.0},
    "ev-pdf-estimate-date": {"estimate_date": "2026-11-18"},
    "ev-pdf-estimate-zone": {
        "zone": "aile avant gauche et portiere avant gauche",
        "zone_tags": ["front", "left", "side"],
    },
    "ev-pdf-estimate-reference": {"reference": "DEV-001"},
}


def _by_id(evidences: list[Evidence]) -> dict[str, Evidence]:
    return {e.evidence_id: e for e in evidences}


def _run_on(tmp_path: Path, files: dict[str, bytes]) -> AgentResult:
    claim_path = write_claim_dir(tmp_path, base_claim(attachments=list(files)), files=files)
    return DocumentAgent().run(load_claim(claim_path, POLICIES))


def _states(result: AgentResult) -> list[ErrorState]:
    return [error.state for error in result.errors]


# ----------------------------------------------------------- sample files, exact


@pytest.mark.parametrize("sample", [SAMPLE_TXT, SAMPLE_PDF], ids=["txt", "pdf"])
def test_sample_estimate_fields_exact(tmp_path: Path, sample: Path) -> None:
    result = _run_on(tmp_path, {sample.name: sample.read_bytes()})
    assert result.errors == []
    ev = _by_id(result.evidences)
    assert set(ev) == {"ev-pdf-estimate-document", *FIELD_IDS}
    for evidence_id, attributes in EXPECTED_ATTRIBUTES.items():
        assert ev[evidence_id].attributes == attributes, evidence_id
        assert ev[evidence_id].source_type == "pdf"
        assert ev[evidence_id].confidence == 0.95
        assert ev[evidence_id].extractor == "document_agent"


def test_txt_and_pdf_give_identical_fields(tmp_path: Path) -> None:
    txt = _by_id(_run_on(tmp_path / "t", {"e.txt": SAMPLE_TXT.read_bytes()}).evidences)
    pdf = _by_id(_run_on(tmp_path / "p", {"e.pdf": SAMPLE_PDF.read_bytes()}).evidences)
    for evidence_id in FIELD_IDS:
        assert txt[evidence_id].attributes == pdf[evidence_id].attributes


def test_source_refs_name_file_and_label(tmp_path: Path) -> None:
    ev = _by_id(_run_on(tmp_path, {SAMPLE_TXT.name: SAMPLE_TXT.read_bytes()}).evidences)
    assert ev["ev-pdf-estimate-amount"].source_ref == "repair-estimate.txt#Montant total TTC"
    assert ev["ev-pdf-estimate-date"].source_ref == "repair-estimate.txt#Date du devis"
    assert ev["ev-pdf-estimate-zone"].source_ref == "repair-estimate.txt#Zone"
    assert ev["ev-pdf-estimate-reference"].source_ref == "repair-estimate.txt#Reference"


def test_document_evidence_describes_the_file(tmp_path: Path) -> None:
    pdf = _by_id(_run_on(tmp_path, {"e.pdf": SAMPLE_PDF.read_bytes()}).evidences)
    attributes = pdf["ev-pdf-estimate-document"].attributes
    assert attributes["file"] == "e.pdf"
    assert attributes["method"] == "pdfplumber"
    assert attributes["pages"] == 1
    assert len(attributes["sha256"]) == 64


def test_synthetic_claim_estimate_via_intake() -> None:
    result = DocumentAgent().run(load_claim(CLAIMS, POLICIES, index=0))
    assert _by_id(result.evidences)["ev-pdf-estimate-amount"].attributes["amount_eur"] == 1850


def test_claim_without_document_yields_nothing() -> None:
    result = DocumentAgent().run(load_claim(CLAIMS, POLICIES, index=1))  # CLM-SYN-002
    assert result.evidences == []
    assert result.errors == []  # missing evidence is the arbiter's C-03 call, not an error


def test_two_documents_get_distinct_ids(tmp_path: Path) -> None:
    files = {"a.txt": SAMPLE_TXT.read_bytes(), "b.pdf": SAMPLE_PDF.read_bytes()}
    ids = [e.evidence_id for e in _run_on(tmp_path, files).evidences]
    assert len(ids) == len(set(ids)) == 10
    assert "ev-pdf-estimate-2-amount" in ids


# ------------------------------------------------------------- regex extractor


@pytest.mark.parametrize(
    ("text", "amount", "currency"),
    [
        ("Total TTC : 1 850,00 €", 1850.0, "EUR"),
        ("Montant total TTC: 2.340,50 EUR", 2340.5, "EUR"),
        ("Total amount: EUR 1,850.00", 1850.0, "EUR"),
        ("Montant HT: 1500 EUR\nMontant TTC: 1800 EUR", 1800.0, "EUR"),
        ("Total: 990", 990.0, None),
        ("Total: 12000 MAD", 12000.0, "MAD"),
    ],
)
def test_amount_formats(text: str, amount: float, currency: str | None) -> None:
    fields = RegexEstimateExtractor().extract(text)
    assert fields.amount is not None
    assert (fields.amount.value, fields.currency) == (amount, currency)


def test_english_labels() -> None:
    text = (
        "Estimate date: 2026-11-18\nDamaged area: rear bumper, right side\n"
        "Quote No: Q-77\nTotal: 640 EUR"
    )
    fields = RegexEstimateExtractor().extract(text)
    assert fields.estimate_date is not None and fields.estimate_date.value == date(2026, 11, 18)
    assert fields.zone is not None and fields.zone.value == "rear bumper, right side"
    assert fields.reference is not None and fields.reference.value == "Q-77"
    assert fields.amount is not None and fields.amount.value == 640.0


def test_french_date_format_and_incident_date_is_not_estimate_date() -> None:
    text = "Date du sinistre: 2026-11-17\nDate: 19/11/2026"
    fields = RegexEstimateExtractor().extract(text)
    assert fields.estimate_date is not None
    assert fields.estimate_date.value == date(2026, 11, 19)


def test_impossible_date_is_not_extracted() -> None:
    assert RegexEstimateExtractor().extract("Date du devis: 31/02/2026").estimate_date is None


def test_cp1252_file_with_accents(tmp_path: Path) -> None:
    text = (
        "Référence : DEV-9\nZone endommagée : pare-chocs arrière droit\n"
        "Montant total TTC : 1 200,00 €\nDate du devis : 05/12/2026"
    )
    result = _run_on(tmp_path, {"devis.txt": text.encode("cp1252")})
    assert result.errors == []
    ev = _by_id(result.evidences)
    assert ev["ev-pdf-estimate-amount"].attributes["amount_eur"] == 1200.0
    assert ev["ev-pdf-estimate-reference"].attributes == {"reference": "DEV-9"}
    assert ev["ev-pdf-estimate-zone"].attributes == {
        "zone": "pare-chocs arrière droit",
        "zone_tags": ["rear", "right"],
    }
    assert ev["ev-pdf-estimate-date"].attributes == {"estimate_date": "2026-12-05"}


# ------------------------------------------------------------- broken files


def _assert_unreadable(result: AgentResult) -> None:
    ev = _by_id(result.evidences)
    assert set(ev) == {"ev-pdf-estimate-unreadable"}
    unreadable = ev["ev-pdf-estimate-unreadable"]
    assert unreadable.confidence == 0.05
    assert unreadable.attributes["readable"] is False


def test_empty_txt_is_low_quality(tmp_path: Path) -> None:
    result = _run_on(tmp_path, {"empty.txt": b""})
    assert _states(result) == [ErrorState.LOW_QUALITY]
    _assert_unreadable(result)


def test_garbage_pdf_is_extraction_failed(tmp_path: Path) -> None:
    result = _run_on(tmp_path, {"garbage.pdf": b"this is definitely not a pdf"})
    assert _states(result) == [ErrorState.EXTRACTION_FAILED]
    _assert_unreadable(result)


def test_truncated_pdf_does_not_crash(tmp_path: Path) -> None:
    payload = SAMPLE_PDF.read_bytes()
    result = _run_on(tmp_path, {"cut.pdf": payload[: len(payload) // 2]})
    assert result.errors
    assert set(_states(result)) <= {ErrorState.EXTRACTION_FAILED, ErrorState.LOW_QUALITY}
    assert "ev-pdf-estimate-amount" not in _by_id(result.evidences)


def test_pdf_without_text_layer_is_low_quality(tmp_path: Path) -> None:
    result = _run_on(tmp_path, {"scan.pdf": text_pdf_bytes([])})
    assert _states(result) == [ErrorState.LOW_QUALITY]
    _assert_unreadable(result)


def test_partial_extraction_keeps_found_fields(tmp_path: Path) -> None:
    text = b"DEVIS\nReference: DEV-5\nDate du devis: 2026-11-18\nZone: avant gauche"
    result = _run_on(tmp_path, {"partial.txt": text})
    assert _states(result) == [ErrorState.EXTRACTION_FAILED]
    assert result.errors[0].details["missing_fields"] == ["amount"]
    ev = _by_id(result.evidences)
    assert "ev-pdf-estimate-amount" not in ev
    assert ev["ev-pdf-estimate-reference"].attributes == {"reference": "DEV-5"}
    assert "ev-pdf-estimate-document" in ev


def test_missing_pdf_backend_is_extraction_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "pdfplumber", None)  # makes `import pdfplumber` fail
    result = _run_on(tmp_path, {"e.pdf": SAMPLE_PDF.read_bytes()})
    assert _states(result) == [ErrorState.EXTRACTION_FAILED]
    assert "pdfplumber" in result.errors[0].message
    _assert_unreadable(result)


def test_missing_document_file_is_skipped(tmp_path: Path) -> None:
    claim_path = write_claim_dir(tmp_path, base_claim(attachments=["ghost.pdf"]))
    result = DocumentAgent().run(load_claim(claim_path, POLICIES))
    assert result.evidences == []
    assert result.errors == []  # intake already reported it as invalid_input
