"""Cross-modal consistency audit (form vs image vs estimate) producing
consistent / ambiguous / inconsistent plus human-readable issues.

Design: Specification objects. Each check is a small class returning a `CheckResult`, or
None when it is not applicable (a missing fact is not a contradiction). Checks live in an
ordered registry, so adding one never edits another (Open/Closed). Issues end with the
evidence ids they rest on, so every statement in the audit is traceable.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from vericlaim.config import Settings
from vericlaim.crosschecks import (
    amount_ratio,
    describe_zones,
    estimate_date_gap,
    image_statement_comparisons,
    zone_comparisons,
)
from vericlaim.evidence_view import EvidenceView
from vericlaim.schemas import Consistency, ConsistencyStatus, Evidence

NOTHING_CHECKED = "Nothing could be cross-checked: the sources needed for a comparison are missing."


@dataclass(frozen=True)
class CheckResult:
    status: ConsistencyStatus
    evidence_ids: tuple[str, ...]
    issue: str = ""
    """Empty when consistent."""

    def issue_text(self) -> str:
        return f"{self.issue} [{', '.join(self.evidence_ids)}]"


class ConsistencyCheck(Protocol):
    def check(self, view: EvidenceView, settings: Settings) -> CheckResult | None: ...


class EstimateDateCheck:
    """A repair estimate cannot predate the incident it prices."""

    def check(self, view: EvidenceView, settings: Settings) -> CheckResult | None:
        gap = estimate_date_gap(view)
        if gap is None:
            return None
        if gap.days_estimate_before_incident <= 0:
            return CheckResult("consistent", gap.evidence_ids)
        issue = (
            f"The repair estimate is dated {gap.days_estimate_before_incident} day(s) "
            "before the declared incident."
        )
        return CheckResult("inconsistent", gap.evidence_ids, issue)


class AmountAgreementCheck:
    """Declared amount vs estimate total, graded by ratio (thresholds in config)."""

    def check(self, view: EvidenceView, settings: Settings) -> CheckResult | None:
        amounts = amount_ratio(view)
        if amounts is None:
            return None
        ratio = amounts.ratio
        if ratio < settings.amount_ratio_mild:
            return CheckResult("consistent", amounts.evidence_ids)
        status: ConsistencyStatus = (
            "inconsistent" if ratio >= settings.amount_ratio_strong else "ambiguous"
        )
        issue = (
            f"The declared amount ({amounts.declared:g} EUR) is {ratio:.1f}x the repair "
            f"estimate ({amounts.estimate:g} EUR)."
        )
        return CheckResult(status, amounts.evidence_ids, issue)


class ZoneAgreementCheck:
    """Damage zones stated or seen must overlap the zones the estimate repairs.

    Disagreement is only `ambiguous`: lexical and vision zone tags are noisy.
    """

    def check(self, view: EvidenceView, settings: Settings) -> CheckResult | None:
        comparisons = zone_comparisons(view)
        if not comparisons:
            return None
        conflicts = [c for c in comparisons if not c.overlaps]
        if not conflicts:
            ids = tuple(dict.fromkeys(i for c in comparisons for i in c.evidence_ids))
            return CheckResult("consistent", ids)
        ids = tuple(dict.fromkeys(i for c in conflicts for i in c.evidence_ids))
        details = "; ".join(f"{c.source} shows {describe_zones(c.zones)}" for c in conflicts)
        estimate_zones = describe_zones(conflicts[0].estimate_zones)
        issue = f"Damage zones disagree with the estimate ({estimate_zones}): {details}."
        return CheckResult("ambiguous", ids, issue)


class ImageStatementZoneCheck:
    """The damage location seen in a photo must match the one the claimant describes.

    `ambiguous` only: needs a backend that states the vehicle side (ADR 0005); the offline
    heuristic and YOLO give a position in the frame and so never trigger it.
    """

    def check(self, view: EvidenceView, settings: Settings) -> CheckResult | None:
        comparisons = image_statement_comparisons(view)
        if not comparisons:
            return None
        conflicts = [c for c in comparisons if not c.overlaps]
        relevant = conflicts or comparisons
        ids = tuple(dict.fromkeys(i for c in relevant for i in c.evidence_ids))
        if not conflicts:
            return CheckResult("consistent", ids)
        seen = "; ".join(describe_zones(c.image_zones) for c in conflicts)
        stated = describe_zones(conflicts[0].stated_zones)
        issue = f"The image shows damage at {seen}, but the description states {stated}."
        return CheckResult("ambiguous", ids, issue)


DEFAULT_CHECKS: tuple[ConsistencyCheck, ...] = (
    EstimateDateCheck(),
    AmountAgreementCheck(),
    ZoneAgreementCheck(),
    ImageStatementZoneCheck(),
)


def audit(
    evidences: Iterable[Evidence],
    settings: Settings,
    checks: Iterable[ConsistencyCheck] = DEFAULT_CHECKS,
) -> Consistency:
    """Worst status wins; if nothing was comparable the claim is ambiguous, not consistent."""
    view = EvidenceView(evidences)
    results = [r for r in (c.check(view, settings) for c in checks) if r is not None]
    if not results:
        return Consistency(status="ambiguous", issues=[NOTHING_CHECKED])
    issues = [r.issue_text() for r in results if r.status != "consistent"]
    return Consistency(status=_worst({r.status for r in results}), issues=issues)


def _worst(statuses: set[ConsistencyStatus]) -> ConsistencyStatus:
    if "inconsistent" in statuses:
        return "inconsistent"
    return "ambiguous" if "ambiguous" in statuses else "consistent"
