"""Draft claimant letter, in French and English, from a template per outcome.

The letter is written for the claimant, so it is stricter than the decision explanation:
besides accusations (`ACCUSATORY_RE`), it may not use the word "fraud" / "fraude" at all.
A fraud review is described as a routine additional check (clause C-04: a risk, never a
verdict). Each cited clause is restated in plain language.

An optional rewrite (an LLM polishing the wording, Phase 8) is untrusted: it is kept only if it
keeps the claim id, the same amounts and the same clause ids, and passes the wording guard.
Otherwise the template letter is sent and the reason is logged.

Design: Template Method in data (`LetterTemplate` per language, one body per outcome);
Strategy + Null Object for the rewrite (`LetterRewriter`, `NullRewriter`).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, Protocol

from vericlaim.money import format_eur
from vericlaim.schemas import ACCUSATORY_RE, Decision

logger = logging.getLogger(__name__)

Language = Literal["en", "fr"]
Outcome = Literal["rejected", "covered", "not_covered", "fraud_review", "missing", "review"]

LETTER_FORBIDDEN_RE = re.compile(rf"{ACCUSATORY_RE.pattern}|\b(fraud\w*)\b", re.IGNORECASE)
"""Accusations, plus any 'fraud'/'fraude' word: the claimant letter never names it."""
_CLAUSE_RE = re.compile(r"\bC-\d{2}\b")
_AMOUNT_RE = re.compile(r"(\d[\d\s.,]*\d|\d)\s*(?:EUR|€|euros?)", re.IGNORECASE)
MAX_REWRITE_GROWTH = 3.0
"""A rewrite longer than 3x the template is adding content, not rephrasing it."""


class LetterError(ValueError):
    """A draft letter broke a wording rule, or a language is not supported."""


@dataclass(frozen=True)
class LetterTemplate:
    subject: str
    greeting: str
    bodies: dict[Outcome, str]
    clauses_heading: str
    clause_line: str
    """'- {clause}: {text}'; French typography puts a space before the colon."""
    clause_text: dict[str, str]
    unknown_clause: str
    closing: str


TEMPLATES: dict[str, LetterTemplate] = {
    "en": LetterTemplate(
        subject="Subject: your claim {claim_id}",
        greeting="Dear policyholder,",
        bodies={
            "rejected": "Your claim requires a manual check by one of our claims handlers. "
            "We will contact you shortly.",
            "covered": "We are pleased to confirm that your claim is covered. The eligible "
            "amount, after the deductible of your policy, is {amount} EUR.",
            "not_covered": "After reviewing your file, we are unable to cover this claim under "
            "your contract, for the reason set out below.",
            "fraud_review": "Some documents in your file do not match each other. Before we can "
            "decide, a claims specialist will check the file and may contact you for further "
            "information.",
            "missing": "Your file is not complete yet: some documents are missing or could not "
            "be read. A claims handler will tell you which ones to send.",
            "review": "Your file needs a review by a claims handler before a decision can be "
            "made. We will contact you if we need anything else.",
        },
        clauses_heading="Contract clauses applied:",
        clause_line="- {clause}: {text}",
        clause_text={
            "C-01": "collision damage is covered when it happens within your policy dates and "
            "matches the event you declared.",
            "C-02": "a mechanical failure without a collision is not part of the collision "
            "damage cover.",
            "C-03": "the file must include a description of the incident and reasonable "
            "evidence of the damage, such as photos and a repair estimate.",
            "C-04": "when documents in a file do not match each other, a specialist checks the "
            "file before any decision. This is a routine check, not an accusation.",
            "C-05": "the deductible stated in your policy is subtracted from the eligible "
            "repair amount.",
        },
        unknown_clause="see this clause in your contract.",
        closing="Kind regards,\nClaims department",
    ),
    "fr": LetterTemplate(
        subject="Objet : votre sinistre {claim_id}",
        greeting="Madame, Monsieur,",
        bodies={
            "rejected": "Votre dossier nécessite une vérification manuelle par l'un de nos "
            "gestionnaires. Nous vous contacterons prochainement.",
            "covered": "Nous avons le plaisir de vous confirmer la prise en charge de votre "
            "sinistre. Le montant éligible, après déduction de la franchise prévue par votre "
            "contrat, s'élève à {amount} EUR.",
            "not_covered": "Après examen de votre dossier, nous ne pouvons pas prendre en charge "
            "ce sinistre au titre de votre contrat, pour la raison indiquée ci-dessous.",
            "fraud_review": "Certaines pièces de votre dossier ne concordent pas entre elles. "
            "Avant toute décision, un spécialiste va vérifier le dossier et pourra vous "
            "contacter pour obtenir des précisions.",
            "missing": "Votre dossier n'est pas encore complet : certaines pièces manquent ou "
            "n'ont pas pu être lues. Un gestionnaire vous indiquera lesquelles transmettre.",
            "review": "Votre dossier doit être examiné par un gestionnaire avant qu'une décision "
            "puisse être prise. Nous vous contacterons si nous avons besoin d'autres éléments.",
        },
        clauses_heading="Clauses du contrat appliquées :",
        clause_line="- {clause} : {text}",
        clause_text={
            "C-01": "les dommages de collision sont couverts lorsqu'ils surviennent pendant la "
            "période de validité de votre contrat et correspondent à l'événement déclaré.",
            "C-02": "une panne mécanique sans collision n'entre pas dans la garantie dommages de "
            "collision.",
            "C-03": "le dossier doit contenir une description du sinistre et des justificatifs "
            "raisonnables des dommages, comme des photos et un devis de réparation.",
            "C-04": "lorsque des pièces du dossier ne concordent pas entre elles, un spécialiste "
            "vérifie le dossier avant toute décision. Il s'agit d'une vérification courante, et "
            "non d'une mise en cause.",
            "C-05": "la franchise prévue par votre contrat est déduite du montant de réparation "
            "éligible.",
        },
        unknown_clause="voir cette clause dans votre contrat.",
        closing="Veuillez agréer, Madame, Monsieur, nos salutations distinguées.\n"
        "Service sinistres",
    ),
}


# ------------------------------------------------------------------- template


def draft_letter(decision: Decision, language: str = "en") -> str:
    """The template letter for this decision. Raises LetterError on an unsafe wording."""
    template = _template(language)
    parts = [
        template.subject.format(claim_id=decision.claim_id),
        template.greeting,
        _body(decision, template),
    ]
    clauses = _clause_lines(decision, template)
    if clauses:
        parts.append("\n".join([template.clauses_heading, *clauses]))
    parts.append(template.closing)
    letter = "\n\n".join(parts)
    check_wording(letter)
    return letter


def draft_letters(decision: Decision, languages: Iterable[str]) -> dict[str, str]:
    return {language: draft_letter(decision, language) for language in languages}


def check_wording(text: str) -> None:
    match = LETTER_FORBIDDEN_RE.search(text)
    if match:
        raise LetterError(f"forbidden wording in letter: {match.group(0)!r}")


def _template(language: str) -> LetterTemplate:
    if language not in TEMPLATES:
        raise LetterError(
            f"unsupported letter language {language!r} (use one of {list(TEMPLATES)})"
        )
    return TEMPLATES[language]


def outcome_of(decision: Decision) -> Outcome:
    """Which body applies. A rejected decision never states an outcome or an amount."""
    if decision.status == "rejected":
        return "rejected"
    if decision.decision == "covered" and decision.eligible_amount_eur is not None:
        return "covered"
    if decision.decision == "not_covered":
        return "not_covered"
    if decision.route == "fraud_review":
        return "fraud_review"
    return "missing" if "C-03" in decision.citations else "review"


def _body(decision: Decision, template: LetterTemplate) -> str:
    amount = format_eur(decision.eligible_amount_eur or 0.0)
    return template.bodies[outcome_of(decision)].format(amount=amount)


def _clause_lines(decision: Decision, template: LetterTemplate) -> list[str]:
    """A rejected decision's citations failed validation: they are not restated."""
    if decision.status == "rejected":
        return []
    clause_ids = dict.fromkeys(c for c in decision.citations if _CLAUSE_RE.fullmatch(c))
    return [
        template.clause_line.format(
            clause=clause, text=template.clause_text.get(clause, template.unknown_clause)
        )
        for clause in clause_ids
    ]


# -------------------------------------------------------------------- rewrite


class LetterRewriter(Protocol):
    """Rephrases a letter (e.g. an LLM). Untrusted: its output is always re-validated."""

    def rewrite(self, letter: str, language: str) -> str: ...


class NullRewriter:
    """Offline default (Null Object): the template letter is final."""

    def rewrite(self, letter: str, language: str) -> str:
        return letter


@dataclass(frozen=True)
class LetterResult:
    text: str
    rewritten: bool
    discarded_reason: str | None = None


def finalize_letter(decision: Decision, language: str, rewriter: LetterRewriter) -> LetterResult:
    """The rewrite when it is faithful to the template, otherwise the template itself."""
    draft = draft_letter(decision, language)
    try:
        candidate = rewriter.rewrite(draft, language)
    except Exception as exc:  # an external model failing must never block the letter
        return _discard(draft, decision, f"rewriter failed: {type(exc).__name__}: {exc}")
    if candidate == draft:
        return LetterResult(text=draft, rewritten=False)
    problems = validate_rewrite(draft, candidate, decision)
    if problems:
        return _discard(draft, decision, "; ".join(problems))
    return LetterResult(text=candidate, rewritten=True)


def validate_rewrite(draft: str, candidate: str, decision: Decision) -> list[str]:
    """Empty when the rewrite keeps every fact of the template and the wording rules."""
    if not candidate.strip():
        return ["empty rewrite"]
    problems = []
    match = LETTER_FORBIDDEN_RE.search(candidate)
    if match:
        problems.append(f"forbidden wording: {match.group(0)!r}")
    if decision.claim_id not in candidate:
        problems.append("claim id missing")
    if _amounts(candidate) != _amounts(draft):
        problems.append(f"amounts changed: {_amounts(draft)} -> {_amounts(candidate)}")
    if set(_CLAUSE_RE.findall(candidate)) != set(_CLAUSE_RE.findall(draft)):
        problems.append("clause ids changed")
    if len(candidate) > MAX_REWRITE_GROWTH * len(draft):
        problems.append("rewrite too long")
    return problems


def _discard(draft: str, decision: Decision, reason: str) -> LetterResult:
    logger.warning("letter rewrite discarded for %s: %s", decision.claim_id, reason)
    return LetterResult(text=draft, rewritten=False, discarded_reason=reason)


def _amounts(text: str) -> set[float]:
    """Euro amounts, whatever the formatting: '1550 EUR', '1 550,00 €', '1,550.00 euros'."""
    return {_parse_amount(m.group(1)) for m in _AMOUNT_RE.finditer(text)}


def _parse_amount(raw: str) -> float:
    digits = re.sub(r"\s", "", raw)
    if "," in digits and "." in digits:
        digits = digits.replace(",", "")
    return float(digits.replace(",", "."))
