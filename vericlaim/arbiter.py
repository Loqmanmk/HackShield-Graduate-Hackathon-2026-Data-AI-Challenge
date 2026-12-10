"""BLIND arbiter: maps a validated EvidenceStore to a Decision via an ordered rule table.

It must never import loaders, receive paths or read raw attachments: its only input is the
immutable `EvidenceStore` (+ injected `Settings` thresholds). `tests/test_arbiter_blind.py`
enforces the import allow-list and re-runs it with the raw files deleted.

Design: Specification + Chain of Responsibility. Each rule is a small class with
`applies(case)` and `result(case)`; `RULES` is evaluated in order and the first match wins
(order and rationale: CLAUDE.md §4 and docs/decisions/0004-arbiter-rules-and-confidence.md).
Every verdict lists the clause ids and the evidence ids it rests on, and its confidence is
the lowest confidence among the evidences it cites.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from vericlaim.config import Settings
from vericlaim.coverage import incident_covered
from vericlaim.evidence_view import (
    DECLARED_AMOUNT,
    ESTIMATE_AMOUNT,
    ESTIMATE_DOCUMENT,
    INCIDENT_DATE,
    INCIDENT_TYPE,
    POLICY_COVERAGE,
    POLICY_DATES,
    POLICY_DEDUCTIBLE,
    EvidenceView,
)
from vericlaim.money import format_eur
from vericlaim.schemas import CoverageDecision, Decision, EvidenceStore, Route

_ISSUE_IDS_RE = re.compile(r"\[([^\]]+)\]\s*$")


@dataclass(frozen=True)
class Case:
    """What every rule reads: the store, a typed view over it, and the thresholds."""

    store: EvidenceStore
    view: EvidenceView
    settings: Settings

    def issue_evidence_ids(self) -> list[str]:
        """Evidence ids quoted at the end of each consistency issue (`[ev-a, ev-b]`)."""
        ids: list[str] = []
        for issue in self.store.consistency.issues:
            match = _ISSUE_IDS_RE.search(issue)
            if match:
                ids += [i.strip() for i in match.group(1).split(",")]
        return [i for i in ids if self.store.has(i)]


@dataclass(frozen=True)
class Verdict:
    decision: CoverageDecision
    route: Route
    clauses: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    explanation: str
    eligible_amount_eur: float | None = None


class ArbiterRule(Protocol):
    rule_id: str

    def applies(self, case: Case) -> bool: ...

    def result(self, case: Case) -> Verdict: ...


def _present(case: Case, ids: Iterable[str]) -> tuple[str, ...]:
    """Only ids that exist in the store are ever cited (no invented citation)."""
    return tuple(dict.fromkeys(i for i in ids if case.store.has(i)))


# ----------------------------------------------------------------------- rule 1


class UnreadableEvidence:
    """A fact the decision needs is unreadable or absent: no rule below can be trusted."""

    rule_id = "unreadable_evidence"

    def applies(self, case: Case) -> bool:
        return bool(self._unusable(case) or self._absent(case))

    def result(self, case: Case) -> Verdict:
        problems = [f"{i} is unusable" for i in self._unusable(case)]
        problems += [f"{name} is missing" for name in self._absent(case)]
        return Verdict(
            "undetermined",
            "human_review",
            ("C-03",),
            _present(case, self._unusable(case)),
            "The claim cannot be assessed automatically: "
            + "; ".join(problems)
            + ". A human review is required (C-03).",
        )

    @staticmethod
    def _unusable(case: Case) -> list[str]:
        ids = case.view.unreadable()
        if case.view.has_estimate_document() and not case.view.has_usable_estimate():
            ids.append(ESTIMATE_DOCUMENT)  # read, but no EUR total: present, not missing
        return [i for i in dict.fromkeys(ids) if case.store.has(i)]

    @staticmethod
    def _absent(case: Case) -> list[str]:
        view = case.view
        facts = {
            "the incident date": view.incident_date(),
            "the incident type": view.incident_type(),
            "the policy start date": view.policy_start(),
            "the policy end date": view.policy_end(),
            "the policy coverage": view.policy_coverage(),
            "the policy deductible": view.deductible(),
        }
        return [name for name, fact in facts.items() if fact is None]


# ----------------------------------------------------------------------- rule 2


class OutsidePolicyPeriod:
    rule_id = "outside_policy_period"

    def applies(self, case: Case) -> bool:
        incident, start, end = (
            case.view.incident_date(),
            case.view.policy_start(),
            case.view.policy_end(),
        )
        if incident is None or start is None or end is None:
            return False
        return not start.value <= incident.value <= end.value

    def result(self, case: Case) -> Verdict:
        return Verdict(
            "not_covered",
            "automatic",
            ("C-01",),
            _present(case, [INCIDENT_DATE, POLICY_DATES]),
            "The incident date is outside the policy effective dates, so the claim is not "
            "covered (C-01).",
        )


# ----------------------------------------------------------------------- rule 3


class IncidentNotCovered:
    rule_id = "incident_not_covered"

    def applies(self, case: Case) -> bool:
        incident_type, coverage = case.view.incident_type(), case.view.policy_coverage()
        covered = incident_covered(
            incident_type.value if incident_type else None,
            coverage.value if coverage else None,
            case.settings,
        )
        return covered is False  # None (cannot tell) is never "not covered"

    def result(self, case: Case) -> Verdict:
        kind = _incident_kind(case)
        return Verdict(
            "not_covered",
            "automatic",
            ("C-02",),
            _present(case, [INCIDENT_TYPE, POLICY_COVERAGE]),
            f"The {kind} incident is not within the policy coverage, so the claim is not "
            "covered (C-02).",
        )


# ----------------------------------------------------------------------- rule 4


class MissingRequiredEvidence:
    """Missing is not fraud: the claim goes to human review, never to fraud review."""

    rule_id = "missing_required_evidence"

    def applies(self, case: Case) -> bool:
        return not (case.view.has_estimate_document() and case.view.has_image())

    def result(self, case: Case) -> Verdict:
        missing = []
        if not case.view.has_estimate_document():
            missing.append("a repair estimate")
        if not case.view.has_image():
            missing.append("a damage image")
        provided = [ESTIMATE_DOCUMENT, *case.view.image_ids()]
        return Verdict(
            "undetermined",
            "human_review",
            ("C-03",),
            _present(case, provided),
            f"The claim file does not include {' or '.join(missing)}. Missing evidence does "
            "not indicate fraud; a human review is required (C-03).",
        )


# ----------------------------------------------------------------------- rule 5


class FraudRiskReview:
    rule_id = "fraud_risk_review"

    def applies(self, case: Case) -> bool:
        fraud = case.store.fraud
        high = fraud.score >= case.settings.fraud_review_threshold
        return high or case.store.consistency.status == "inconsistent"

    def result(self, case: Case) -> Verdict:
        fraud = case.store.fraud
        signal_ids = [i for s in fraud.signal_details for i in s.evidence_ids]
        details = " ".join(dict.fromkeys(fraud.signals + _issue_texts(case)))  # no repeats
        return Verdict(
            "undetermined",
            "fraud_review",
            ("C-01", "C-04"),
            _present(case, [*signal_ids, *case.issue_evidence_ids()]),
            f"Fraud-risk signals require review (C-04): risk score {fraud.score:.2f} "
            f"({fraud.risk_level}), consistency {case.store.consistency.status}. {details} "
            "Coverage under C-01 cannot be confirmed until the review is done. A signal is "
            "not proof of fraud.",
        )


def _incident_kind(case: Case) -> str:
    """'mechanical_failure' -> 'mechanical failure', for readable explanations."""
    incident_type = case.view.incident_type()
    return incident_type.value.replace("_", " ") if incident_type else "declared"


def _issue_texts(case: Case) -> list[str]:
    return [_ISSUE_IDS_RE.sub("", issue).strip() for issue in case.store.consistency.issues]


# ----------------------------------------------------------------------- rule 6


def _basis_ids(case: Case) -> list[str]:
    """The evidences a covered decision would rest on (and cite).

    Images count by their presence: a damage reading (possibly a weak heuristic) acts through
    the consistency audit and the quality gate, not as a basis of the payment (ADR 0005).
    """
    ids = [INCIDENT_DATE, INCIDENT_TYPE, POLICY_DATES, POLICY_COVERAGE]
    ids += [ESTIMATE_AMOUNT, DECLARED_AMOUNT, POLICY_DEDUCTIBLE]
    ids += case.view.image_attachment_ids()
    return list(_present(case, ids))


def _low_confidence_ids(case: Case) -> list[str]:
    threshold = case.settings.arbiter_min_confidence
    return [i for i in _basis_ids(case) if (case.view.confidence(i) or 0.0) < threshold]


class NeedsHumanReview:
    rule_id = "needs_human_review"

    def applies(self, case: Case) -> bool:
        return bool(self._reasons(case))

    def result(self, case: Case) -> Verdict:
        ids = [*_low_confidence_ids(case), *case.issue_evidence_ids()]
        return Verdict(
            "undetermined",
            "human_review",
            ("C-01", "C-03"),
            _present(case, ids or _basis_ids(case)),
            "The claim cannot be settled automatically: "
            + "; ".join(self._reasons(case))
            + ". A human review is required (C-01, C-03).",
        )

    @staticmethod
    def _reasons(case: Case) -> list[str]:
        reasons = []
        low = _low_confidence_ids(case)
        if low:
            reasons.append(f"low-confidence evidence ({', '.join(low)})")
        if case.store.consistency.status == "ambiguous":
            reasons.append("the sources are ambiguous: " + " ".join(_issue_texts(case)))
        if case.store.fraud.risk_level == "unknown":
            reasons.append("the fraud risk could not be assessed")
        medium_review = case.settings.fraud_medium_requires_review
        if medium_review and case.store.fraud.risk_level == "medium":
            reasons.append(f"medium fraud-risk score ({case.store.fraud.score:.2f})")
        return reasons


# ----------------------------------------------------------------------- rule 7


class Covered:
    rule_id = "covered"

    def applies(self, case: Case) -> bool:
        return True

    def result(self, case: Case) -> Verdict:
        estimate, declared, deductible = (
            case.view.estimate_amount(),
            case.view.declared_amount(),
            case.view.deductible(),
        )
        if estimate is None or deductible is None:  # rules 1 and 4 run first; never reached
            raise ValueError("covered rule reached without an estimate amount or deductible")
        kind = _incident_kind(case)
        basis = min(estimate.value, declared.value) if declared else estimate.value
        eligible = max(0.0, basis - deductible.value)
        return Verdict(
            "covered",
            "automatic",
            ("C-01", "C-05"),
            tuple(_basis_ids(case)),
            f"The {kind} incident is covered and within the policy dates (C-01). Eligible amount: "
            f"{format_eur(basis)} EUR repair amount minus the {format_eur(deductible.value)} EUR "
            f"deductible = {format_eur(eligible)} EUR (C-05).",
            eligible_amount_eur=eligible,
        )


RULES: tuple[ArbiterRule, ...] = (
    UnreadableEvidence(),
    OutsidePolicyPeriod(),
    IncidentNotCovered(),
    MissingRequiredEvidence(),
    FraudRiskReview(),
    NeedsHumanReview(),
    Covered(),
)


# ----------------------------------------------------------------------- entry


def decide(
    store: EvidenceStore, settings: Settings, rules: Iterable[ArbiterRule] = RULES
) -> Decision:
    """First matching rule wins; `Covered` always matches, so a verdict always exists."""
    case = Case(store=store, view=EvidenceView(store.evidences), settings=settings)
    rule = next(r for r in rules if r.applies(case))
    verdict = rule.result(case)
    return _to_decision(case, verdict)


def _confidence(case: Case, verdict: Verdict) -> float:
    clause_ids = [f"ev-contract-{c.lower()}" for c in verdict.clauses]
    values = [case.view.confidence(i) for i in [*verdict.evidence_ids, *clause_ids]]
    known = [v for v in values if v is not None]
    return round(min(known), 4) if known else 0.0


def _to_decision(case: Case, verdict: Verdict) -> Decision:
    fraud = case.store.fraud
    return Decision(
        claim_id=case.store.claim_id,
        decision=verdict.decision,
        route=verdict.route,
        fraud_score=fraud.score,
        fraud_risk=fraud.risk_level,
        fraud_signals=list(fraud.signals),
        eligible_amount_eur=verdict.eligible_amount_eur,
        citations=[*verdict.evidence_ids, *verdict.clauses],
        confidence=_confidence(case, verdict),
        needs_human_review=verdict.route != "automatic",
        explanation=verdict.explanation,
    )
