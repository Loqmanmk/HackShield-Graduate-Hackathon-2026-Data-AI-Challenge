"""Decision letter: FR/EN templates per outcome, plain-language clauses, re-validated rewrites."""

from __future__ import annotations

from typing import Any

import pytest

from vericlaim.errors import ErrorState
from vericlaim.letter import (
    LETTER_FORBIDDEN_RE,
    LetterError,
    NullRewriter,
    check_wording,
    draft_letter,
    draft_letters,
    finalize_letter,
    validate_rewrite,
)
from vericlaim.schemas import Decision, PipelineError

LANGUAGES = ("en", "fr")


def decision(**overrides: Any) -> Decision:
    fields: dict[str, Any] = {
        "claim_id": "CLM-T-001",
        "decision": "covered",
        "route": "automatic",
        "fraud_score": 0.0,
        "fraud_risk": "low",
        "eligible_amount_eur": 1550.0,
        "citations": ["ev-form-incident-date", "C-01", "C-05"],
        "confidence": 0.95,
        "needs_human_review": False,
        "explanation": "Covered (C-01); 1850 - 300 = 1550 EUR (C-05).",
    }
    fields.update(overrides)
    return Decision.model_validate(fields)


COVERED = decision()
MISSING = decision(
    decision="undetermined",
    route="human_review",
    fraud_risk="unknown",
    eligible_amount_eur=None,
    citations=["C-03"],
    needs_human_review=True,
    explanation="No repair estimate: a human review is required (C-03).",
)
SUSPICIOUS = decision(
    decision="undetermined",
    route="fraud_review",
    fraud_score=1.0,
    fraud_risk="high",
    eligible_amount_eur=None,
    citations=["ev-pdf-estimate-date", "C-01", "C-04"],
    needs_human_review=True,
    explanation="Fraud-risk signals require review (C-04).",
)
EXCLUDED = decision(
    decision="not_covered",
    eligible_amount_eur=None,
    citations=["ev-form-incident-type", "C-02"],
    explanation="Mechanical failure is excluded (C-02).",
)
REJECTED = decision(
    decision="undetermined",
    route="human_review",
    eligible_amount_eur=None,
    confidence=0.0,
    needs_human_review=True,
    status="rejected",
    explanation="Output rejected: cited id(s) not in the evidence store.",
    errors=[
        PipelineError(
            step="citations", state=ErrorState.CITATION_INVALID, message="unknown id ev-x"
        )
    ],
)
ALL = (COVERED, MISSING, SUSPICIOUS, EXCLUDED, REJECTED)


# ------------------------------------------------------------------ templates


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("outcome", ALL, ids=lambda d: f"{d.decision}-{d.route}-{d.status}")
def test_every_outcome_has_a_safe_letter_in_both_languages(
    outcome: Decision, language: str
) -> None:
    letter = draft_letter(outcome, language)
    assert outcome.claim_id in letter
    assert not LETTER_FORBIDDEN_RE.search(letter)


def test_covered_letter_states_the_eligible_amount() -> None:
    assert "1550 EUR" in draft_letter(COVERED, "en")
    assert "1550 EUR" in draft_letter(COVERED, "fr")


@pytest.mark.parametrize("language", LANGUAGES)
def test_each_cited_clause_is_explained_in_plain_language(language: str) -> None:
    letter = draft_letter(SUSPICIOUS, language)
    for clause in ("C-01", "C-04"):
        line = next(line for line in letter.splitlines() if clause in line)
        assert len(line) > len(clause) + 20  # an explanation, not just the id


def test_clause_explanations_are_translated() -> None:
    english, french = draft_letter(EXCLUDED, "en"), draft_letter(EXCLUDED, "fr")
    assert "mechanical" in english.lower()
    assert "mécanique" in french.lower()
    assert "Madame, Monsieur" in french


def test_fraud_review_letter_never_says_fraud() -> None:
    for language in LANGUAGES:
        letter = draft_letter(SUSPICIOUS, language).lower()
        assert "fraud" not in letter and "fraude" not in letter


def test_rejected_decision_promises_a_manual_check_and_no_amount() -> None:
    letter = draft_letter(REJECTED, "en")
    assert "EUR" not in letter
    assert "manual" in letter.lower()


def test_draft_letters_returns_every_requested_language() -> None:
    letters = draft_letters(COVERED, ("en", "fr"))
    assert set(letters) == {"en", "fr"}
    assert letters["fr"] != letters["en"]


def test_unknown_language_is_refused() -> None:
    with pytest.raises(LetterError):
        draft_letter(COVERED, "de")


@pytest.mark.parametrize(
    "text", ["This claim is fraudulent.", "Vous êtes un fraudeur.", "Suspected fraud.", "fraude"]
)
def test_wording_guard_blocks_accusations(text: str) -> None:
    with pytest.raises(LetterError):
        check_wording(text)


# ------------------------------------------------------------------- rewrites


class FakeRewriter:
    def __init__(self, transform: Any) -> None:
        self.transform = transform
        self.calls = 0

    def rewrite(self, letter: str, language: str) -> str:
        self.calls += 1
        return str(self.transform(letter))


def test_null_rewriter_keeps_the_template() -> None:
    result = finalize_letter(COVERED, "en", NullRewriter())
    assert result.text == draft_letter(COVERED, "en")
    assert not result.rewritten and result.discarded_reason is None


def test_a_faithful_rewrite_is_kept() -> None:
    rewriter = FakeRewriter(lambda text: text.replace("Dear policyholder", "Hello"))
    result = finalize_letter(COVERED, "en", rewriter)
    assert result.rewritten and result.text.startswith("Subject")
    assert "Hello" in result.text


@pytest.mark.parametrize(
    ("transform", "reason"),
    [
        (lambda text: text.replace("1550", "1850"), "amount"),
        (lambda text: text + "\nWe add 200 EUR as a goodwill gesture.", "amount"),
        (lambda text: text.replace("C-05", "C-02"), "clause"),
        (lambda text: text.replace("C-05", ""), "clause"),
        (lambda text: text + "\nYour claim looks fraudulent.", "wording"),
        (lambda text: text.replace("CLM-T-001", "your file"), "claim id"),
        (lambda text: "", "empty"),
    ],
)
def test_an_unfaithful_rewrite_is_discarded(transform: Any, reason: str) -> None:
    result = finalize_letter(COVERED, "en", FakeRewriter(transform))
    assert result.text == draft_letter(COVERED, "en")
    assert not result.rewritten
    assert result.discarded_reason is not None and reason in result.discarded_reason


def test_a_rewriter_that_crashes_falls_back_to_the_template() -> None:
    def boom(_text: str) -> str:
        raise RuntimeError("model unavailable")

    result = finalize_letter(MISSING, "fr", FakeRewriter(boom))
    assert result.text == draft_letter(MISSING, "fr")
    assert result.discarded_reason is not None and "unavailable" in result.discarded_reason


def test_validate_rewrite_accepts_reformatted_amounts() -> None:
    draft = draft_letter(COVERED, "fr")
    assert validate_rewrite(draft, draft.replace("1550 EUR", "1 550,00 €"), COVERED) == []
