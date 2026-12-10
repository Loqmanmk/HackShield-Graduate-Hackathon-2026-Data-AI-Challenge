"""Explainable fraud-RISK aggregation: weighted signals -> score in [0, 1].

A high score routes to review; it is never a verdict about the claimant (clause C-04).

Design: Specification objects. Each signal is a small rule class returning a `FraudSignal`
(id, weight from config, triggering evidence ids, plain-language reason) or None; rules are
registered in `SIGNAL_RULES` (Open/Closed). Aggregation order (ADR 0003):
1. exposure gate: incident type definitively not covered -> nothing payable -> low, score 0,
   signals kept as informational;
2. no usable estimate -> `unknown` (missing evidence is not fraud; it never adds weight);
3. bands on the clipped weighted sum.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from vericlaim.config import Settings
from vericlaim.coverage import incident_covered
from vericlaim.crosschecks import amount_ratio, describe_zones, estimate_date_gap, zone_comparisons
from vericlaim.evidence_view import EvidenceView
from vericlaim.schemas import Evidence, FraudAssessment, FraudRisk, FraudSignal
from vericlaim.zones import normalize_text

GATED_PREFIX = "Informational (no covered exposure)"


@dataclass(frozen=True)
class FraudContext:
    """Cross-claim knowledge injected by the orchestrator (batch); empty for a single claim."""

    claim_id: str | None = None
    document_registry: Mapping[str, frozenset[str]] = field(default_factory=dict)
    """Document sha256 -> ids of the claims it is attached to."""


class SignalRule(Protocol):
    signal_id: str

    def evaluate(
        self, view: EvidenceView, settings: Settings, context: FraudContext
    ) -> FraudSignal | None: ...


def _signal(signal_id: str, weight: float, ids: Iterable[str], reason: str) -> FraudSignal:
    """Reasons state facts only; review wording belongs to the routed decision (C-04)."""
    return FraudSignal(
        signal_id=signal_id,
        weight=weight,
        evidence_ids=list(dict.fromkeys(ids)),
        reason=reason,
    )


class AmountMismatch:
    signal_id = "amount_mismatch"

    def evaluate(
        self, view: EvidenceView, settings: Settings, context: FraudContext
    ) -> FraudSignal | None:
        """Only over-declaring counts: claiming less than the estimate carries no gain."""
        amounts = amount_ratio(view)
        if amounts is None or amounts.ratio < settings.amount_ratio_mild:
            return None
        strong = amounts.ratio >= settings.amount_ratio_strong
        weight = (
            settings.fraud_weight_amount_mismatch_strong
            if strong
            else settings.fraud_weight_amount_mismatch_mild
        )
        reason = (
            f"Declared amount {amounts.declared:g} EUR is {amounts.ratio:.1f}x the repair "
            f"estimate total {amounts.estimate:g} EUR."
        )
        return _signal(self.signal_id, weight, amounts.evidence_ids, reason)


class EstimateBeforeIncident:
    signal_id = "estimate_before_incident"

    def evaluate(
        self, view: EvidenceView, settings: Settings, context: FraudContext
    ) -> FraudSignal | None:
        gap = estimate_date_gap(view)
        if gap is None or gap.days_estimate_before_incident <= 0:
            return None
        reason = (
            f"The repair estimate is dated {gap.days_estimate_before_incident} day(s) "
            "before the declared incident."
        )
        weight = settings.fraud_weight_estimate_before_incident
        return _signal(self.signal_id, weight, gap.evidence_ids, reason)


class DamageLocationMismatch:
    signal_id = "damage_location_mismatch"

    def evaluate(
        self, view: EvidenceView, settings: Settings, context: FraudContext
    ) -> FraudSignal | None:
        conflicts = [c for c in zone_comparisons(view) if not c.overlaps]
        if not conflicts:
            return None
        details = "; ".join(f"{c.source}: {describe_zones(c.zones)}" for c in conflicts)
        reason = (
            f"Damage location ({details}) does not match the zones on the repair estimate "
            f"({describe_zones(conflicts[0].estimate_zones)})."
        )
        ids = [i for c in conflicts for i in c.evidence_ids]
        return _signal(self.signal_id, settings.fraud_weight_damage_location_mismatch, ids, reason)


class VagueDescription:
    signal_id = "vague_description"

    def evaluate(
        self, view: EvidenceView, settings: Settings, context: FraudContext
    ) -> FraudSignal | None:
        description = view.description()
        if description is None:
            return None  # an absent description is missing evidence (C-03), not vagueness
        words = re.findall(r"[\w-]+", normalize_text(description.value))
        hedges = sorted(set(words) & set(settings.hedge_words))
        if hedges:
            reason = f"The incident description uses uncertain wording ({', '.join(hedges)})."
        elif len(words) < settings.vague_min_words:
            reason = f"The incident description is very short ({len(words)} word(s))."
        else:
            return None
        weight = settings.fraud_weight_vague_description
        return _signal(self.signal_id, weight, [description.evidence_id], reason)


class RecentPolicyStart:
    signal_id = "recent_policy_start"

    def evaluate(
        self, view: EvidenceView, settings: Settings, context: FraudContext
    ) -> FraudSignal | None:
        start, incident = view.policy_start(), view.incident_date()
        if start is None or incident is None:
            return None
        days = (incident.value - start.value).days
        if not 0 <= days < settings.recent_policy_days:
            return None  # an incident before the start is arbiter rule 2, not a fraud signal
        reason = f"The incident occurred {days} day(s) after the policy started."
        ids = [start.evidence_id, incident.evidence_id]
        return _signal(self.signal_id, settings.fraud_weight_recent_policy_start, ids, reason)


class LateDeclaration:
    signal_id = "late_declaration"

    def evaluate(
        self, view: EvidenceView, settings: Settings, context: FraudContext
    ) -> FraudSignal | None:
        delay = view.declaration_delay()
        if delay is None or delay.value <= settings.late_declaration_days:
            return None
        reason = f"The claim was declared {delay.value} day(s) after the incident."
        weight = settings.fraud_weight_late_declaration
        return _signal(self.signal_id, weight, [delay.evidence_id], reason)


class DuplicateDocument:
    signal_id = "duplicate_document"

    def evaluate(
        self, view: EvidenceView, settings: Settings, context: FraudContext
    ) -> FraudSignal | None:
        sha = view.estimate_sha256()
        if sha is None:
            return None
        others = sorted(context.document_registry.get(sha.value, frozenset()) - {context.claim_id})
        if not others:
            return None
        reason = (
            f"The same repair estimate file is attached to other claim(s): {', '.join(others)}."
        )
        weight = settings.fraud_weight_duplicate_document
        return _signal(self.signal_id, weight, [sha.evidence_id], reason)


SIGNAL_RULES: tuple[SignalRule, ...] = (
    AmountMismatch(),
    EstimateBeforeIncident(),
    DamageLocationMismatch(),
    VagueDescription(),
    RecentPolicyStart(),
    LateDeclaration(),
    DuplicateDocument(),
)


def assess(
    evidences: Iterable[Evidence],
    settings: Settings,
    context: FraudContext | None = None,
    rules: Iterable[SignalRule] = SIGNAL_RULES,
) -> FraudAssessment:
    view = EvidenceView(evidences)
    context = context or FraudContext()
    signals = [s for s in (r.evaluate(view, settings, context) for r in rules) if s is not None]
    if _not_covered(view, settings):
        return FraudAssessment(
            score=0.0,
            signals=[f"{GATED_PREFIX}: {s.reason}" for s in signals],
            risk_level="low",
            signal_details=signals,
        )
    score = round(min(1.0, sum(s.weight for s in signals)), 4)
    return FraudAssessment(
        score=score,
        signals=[s.reason for s in signals],
        risk_level=_risk_level(score, view, settings),
        signal_details=signals,
    )


def is_gated(assessment: FraudAssessment) -> bool:
    """True when the signals were kept as informational only (no covered exposure)."""
    return any(signal.startswith(GATED_PREFIX) for signal in assessment.signals)


def build_document_registry(
    evidences_by_claim: Mapping[str, Iterable[Evidence]],
) -> dict[str, frozenset[str]]:
    """sha256 of each claim's estimate -> claims carrying it (for duplicate_document)."""
    registry: defaultdict[str, set[str]] = defaultdict(set)
    for claim_id, evidences in evidences_by_claim.items():
        sha = EvidenceView(evidences).estimate_sha256()
        if sha is not None:
            registry[sha.value].add(claim_id)
    return {sha: frozenset(claims) for sha, claims in registry.items()}


def _not_covered(view: EvidenceView, settings: Settings) -> bool:
    incident_type, coverage = view.incident_type(), view.policy_coverage()
    covered = incident_covered(
        incident_type.value if incident_type else None,
        coverage.value if coverage else None,
        settings,
    )
    return covered is False


def _risk_level(score: float, view: EvidenceView, settings: Settings) -> FraudRisk:
    if not view.has_usable_estimate():
        return "unknown"
    if score >= settings.fraud_review_threshold:
        return "high"
    return "medium" if score >= settings.fraud_band_medium else "low"
