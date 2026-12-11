"""Draft deterministic claimant letters in English or French.

The optional LLM rewrite is not enabled. Templates are checked for accusatory wording before
being returned, and cited contract clauses are explained using fixed plain-language summaries.
"""

from __future__ import annotations

from typing import Literal

from vericlaim.money import format_eur
from vericlaim.schemas import ACCUSATORY_RE, Decision

LetterLanguage = Literal["en", "fr"]

_CLAUSE_SUMMARIES: dict[LetterLanguage, dict[str, str]] = {
    "en": {
        "C-01": (
            "Collision damage is covered when the incident falls within the policy period and "
            "the reported damage is consistent with the event."
        ),
        "C-02": (
            "Mechanical failure without an insured collision is excluded from collision coverage."
        ),
        "C-03": (
            "The incident must be described and reasonable evidence of the damage provided. "
            "Missing evidence is not proof of fraud and requires human review."
        ),
        "C-04": (
            "Material contradictions require a specialist review; a risk signal alone is not "
            "proof of fraud."
        ),
        "C-05": "The policy deductible is subtracted from the eligible repair amount.",
    },
    "fr": {
        "C-01": (
            "Les dommages de collision sont couverts lorsque l'incident survient pendant la "
            "période d'assurance et que les dommages correspondent à l'événement déclaré."
        ),
        "C-02": "Une panne mécanique sans collision couverte est exclue de la garantie collision.",
        "C-03": (
            "L'incident doit être décrit et des preuves raisonnables des dommages doivent être "
            "fournies. Des pièces manquantes ne prouvent pas une fraude et nécessitent un examen "
            "humain."
        ),
        "C-04": (
            "Des contradictions importantes nécessitent un examen par un spécialiste; un signal "
            "de risque, à lui seul, ne prouve pas une fraude."
        ),
        "C-05": "La franchise prévue au contrat est déduite du montant admissible des réparations.",
    },
}

_NO_CLAUSES = {
    "en": (
        "No contract clause could be verified for this draft. Please have a claims handler "
        "confirm the applicable terms."
    ),
    "fr": (
        "Aucune clause du contrat n'a pu être vérifiée pour ce courrier. Merci de faire "
        "confirmer les conditions applicables par un gestionnaire."
    ),
}
_UNKNOWN_CLAUSE = {
    "en": (
        "The meaning of this clause could not be verified; please confirm it with a claims handler."
    ),
    "fr": (
        "Le sens de cette clause n'a pas pu être vérifié; merci de le confirmer auprès d'un "
        "gestionnaire."
    ),
}


class LetterError(ValueError):
    """A draft letter broke a wording rule; it must not be sent."""


def draft_letter(decision: Decision, language: LetterLanguage = "en") -> str:
    if language not in _CLAUSE_SUMMARIES:
        raise ValueError(f"unsupported letter language: {language}")

    subject, greeting, closing = _letter_parts(decision.claim_id, language)
    clauses = _clause_lines(decision, language)
    letter = "\n\n".join(
        [
            subject,
            greeting,
            _body(decision, language),
            _clauses_heading(language) + "\n" + "\n".join(clauses),
            closing,
        ]
    )
    check_wording(letter)
    return letter


def check_wording(text: str) -> None:
    match = ACCUSATORY_RE.search(text)
    if match:
        raise LetterError(f"accusatory wording in letter: {match.group(0)!r}")


def _letter_parts(claim_id: str, language: LetterLanguage) -> tuple[str, str, str]:
    if language == "fr":
        return (
            f"Objet : Votre sinistre {claim_id}",
            "Madame, Monsieur,",
            "Cordialement,\nService des sinistres",
        )
    return (
        f"Subject: Claim {claim_id}",
        "Dear policyholder,",
        "Kind regards,\nClaims department",
    )


def _body(decision: Decision, language: LetterLanguage) -> str:
    if decision.status == "rejected":
        return (
            "Votre dossier doit être examiné par un gestionnaire avant qu'une décision définitive "
            "puisse être prise."
            if language == "fr"
            else "Your file needs a claims handler's review before we can issue a final decision."
        )
    if decision.route == "fraud_review":
        return (
            "Certaines informations de votre dossier nécessitent un examen complémentaire par "
            "un spécialiste. Il ne s'agit pas d'une conclusion de fraude; un signal de risque, "
            "à lui seul, ne permet pas de conclure à une fraude."
            if language == "fr"
            else "Some information in your file needs an additional specialist review. This is "
            "not a finding of fraud; a risk signal alone does not establish wrongdoing."
        )
    if decision.route == "human_review":
        return (
            "Votre dossier doit être examiné par un gestionnaire avant qu'une décision définitive "
            "puisse être prise. Nous vous contacterons si des informations complémentaires sont "
            "nécessaires."
            if language == "fr"
            else "Your file needs review by a claims handler before a final decision can be made. "
            "We will contact you if more information is needed."
        )
    if decision.decision == "covered" and decision.eligible_amount_eur is not None:
        amount = _format_amount(decision.eligible_amount_eur, language)
        return (
            "Nous vous confirmons que votre sinistre est couvert. Après application de la "
            f"franchise prévue au contrat, le montant admissible s'élève à {amount}."
            if language == "fr"
            else "We are pleased to confirm that your claim is covered. The eligible amount after "
            f"applying the policy deductible is {amount}."
        )
    if decision.decision == "not_covered":
        return (
            "Après examen, votre dossier ne remplit pas les conditions de garantie. Les clauses "
            "applicables sont expliquées ci-dessous."
            if language == "fr"
            else "After reviewing the file, the claim does not meet the conditions for coverage. "
            "The relevant contract terms are explained below."
        )
    return (
        "Votre dossier doit être examiné par un gestionnaire avant qu'une décision définitive "
        "puisse être prise."
        if language == "fr"
        else "A claims handler will review your file before a final decision is made."
    )


def _clause_lines(decision: Decision, language: LetterLanguage) -> list[str]:
    clause_ids = dict.fromkeys(c for c in decision.citations if c.startswith("C-"))
    if not clause_ids:
        return [_NO_CLAUSES[language]]
    summaries = _CLAUSE_SUMMARIES[language]
    return [
        f"{clause_id}: {summaries.get(clause_id, _UNKNOWN_CLAUSE[language])}"
        for clause_id in clause_ids
    ]


def _clauses_heading(language: LetterLanguage) -> str:
    if language == "fr":
        return "Clauses contractuelles applicables :"
    return "Applicable contract clauses:"


def _format_amount(amount: float, language: LetterLanguage) -> str:
    formatted = format_eur(amount)
    whole, separator, fraction = formatted.partition(".")
    grouped = f"{int(whole):,}"
    if language == "fr":
        grouped = grouped.replace(",", "\u202f")
        separator = "," if separator else ""
    return f"{grouped}{separator}{fraction} EUR"
