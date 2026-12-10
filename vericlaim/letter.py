"""Draft claimant letter from a template; an optional LLM rewrite is re-validated
and must never accuse the claimant of fraud.

Phase 6 keeps a deterministic template per outcome (the full letter, with the optional LLM
rewrite, is Phase 12). Every draft is checked with the same accusatory-wording guard as the
Decision explanation (clause C-04: a risk, never a verdict).
"""

from __future__ import annotations

from vericlaim.money import format_eur
from vericlaim.schemas import ACCUSATORY_RE, Decision


class LetterError(ValueError):
    """A draft letter broke a wording rule; it must not be sent."""


def draft_letter(decision: Decision) -> str:
    body = _body(decision)
    clauses = ", ".join(c for c in decision.citations if c.startswith("C-"))
    letter = (
        f"Subject: your claim {decision.claim_id}\n\n"
        "Dear policyholder,\n\n"
        f"{body}\n\n"
        f"Contract clauses applied: {clauses}.\n\n"
        "Kind regards,\nClaims department"
    )
    check_wording(letter)
    return letter


def check_wording(text: str) -> None:
    match = ACCUSATORY_RE.search(text)
    if match:
        raise LetterError(f"accusatory wording in letter: {match.group(0)!r}")


def _body(decision: Decision) -> str:
    if decision.status == "rejected":
        return (
            "Your claim requires a manual check by one of our claims handlers. "
            "We will contact you shortly."
        )
    if decision.decision == "covered" and decision.eligible_amount_eur is not None:
        return (
            "We are pleased to confirm that your claim is covered. The eligible amount, "
            f"after the policy deductible, is {format_eur(decision.eligible_amount_eur)} EUR."
        )
    if decision.decision == "not_covered":
        return f"After review of your file, your claim is not covered. {decision.explanation}"
    if decision.route == "fraud_review":
        return (
            "Some elements of your file need an additional check before a decision can be "
            "made. A claims specialist will review it and may contact you for documents."
        )
    return (
        "Your file needs a review by a claims handler before a decision can be made. "
        "If a document is missing, we will ask you for it."
    )
