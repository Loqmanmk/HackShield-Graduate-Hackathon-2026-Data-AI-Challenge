from typing import Literal
"""Decision letter: FR/EN templates per outcome, plain-language clauses, re-validated rewrites."""

from __future__ import annotations

from typing import Any

import pytest

from vericlaim.errors import ErrorState
from vericlaim.letter import LetterError, check_wording, draft_letter
from vericlaim.schemas import ACCUSATORY_RE, CoverageDecision, Decision, PipelineError, Route


def _decision(
    decision: CoverageDecision = "covered",
    route: Route = "automatic",
    citations: list[str] | None = None,
    eligible_amount_eur: float | None = 1550,
    status: Literal["accepted", "rejected"] = "accepted",
) -> Decision:
    errors = (
        [PipelineError(step="citations", state=ErrorState.CITATION_INVALID, message="invalid id")]
        if status == "rejected"
        else []
    )
    return Decision(
        claim_id="CLM-TEST-001",
        decision=decision,
        route=route,
        fraud_score=0.72 if route == "fraud_review" else 0.0,
        fraud_risk="high" if route == "fraud_review" else "low",
        eligible_amount_eur=eligible_amount_eur,
        citations=citations or ["C-01", "C-05"],
        confidence=0.9,
        needs_human_review=route != "automatic",
        explanation="The cited contract terms apply to this decision.",
        status=status,
        errors=errors,
    )


def test_covered_letters_are_localized_and_explain_cited_clauses() -> None:
    decision = _decision()

    english = draft_letter(decision)
    french = draft_letter(decision, language="fr")

    assert "1,550 EUR" in english
    assert "C-05: The policy deductible is subtracted" in english
    assert "1\u202f550 EUR" in french
    assert "C-05: La franchise prévue au contrat" in french
    assert "Objet : Votre sinistre CLM-TEST-001" in french


def test_fractional_amount_uses_locale_appropriate_separators() -> None:
    decision = _decision(eligible_amount_eur=1234.5)

    assert "1,234.50 EUR" in draft_letter(decision)
    assert "1\u202f234,50 EUR" in draft_letter(decision, language="fr")


def test_review_routes_have_cautious_bilingual_letters() -> None:
    cases = [
        _decision("undetermined", "human_review", ["C-03"], None),
        _decision("undetermined", "fraud_review", ["C-01", "C-04"], None),
    ]

    for decision in cases:
        for language in ("en", "fr"):
            letter = draft_letter(decision, language=language)
            assert decision.claim_id in letter
            assert not ACCUSATORY_RE.search(letter)

    fraud_letter_en = draft_letter(cases[1])
    fraud_letter_fr = draft_letter(cases[1], language="fr")
    assert "not a finding of fraud" in fraud_letter_en
    assert "ne permet pas de conclure à une fraude" in fraud_letter_fr


def test_non_coverage_and_rejected_decisions_do_not_claim_approval() -> None:
    non_covered = draft_letter(
        _decision("not_covered", "automatic", ["C-02"], None)
    )
    rejected = draft_letter(
        _decision("undetermined", "human_review", ["C-03"], None, status="rejected"),
        language="fr",
    )

    assert "does not meet the conditions for coverage" in non_covered
    assert "Mechanical failure without an insured collision" in non_covered
    assert "décision définitive" in rejected
    assert "couvert" not in rejected.lower()


def test_unknown_clause_is_not_given_an_invented_summary() -> None:
    letter = draft_letter(_decision("not_covered", "automatic", ["C-99"], None))

    assert "C-99: The meaning of this clause could not be verified" in letter


def test_letter_discloses_when_no_contract_clause_was_cited() -> None:
    letter = draft_letter(_decision(citations=["ev-form-incident-date"]))

    assert "No contract clause could be verified" in letter


@pytest.mark.parametrize("text", ["Your claim is fraudulent.", "Vous êtes un fraudeur."])
def test_accusatory_wording_is_rejected(text: str) -> None:
    with pytest.raises(LetterError, match="accusatory wording"):
        check_wording(text)
