"""Pure comparisons between facts from different sources.

The consistency audit and the fraud signals interpret the same comparisons differently
(status vs weighted signal); computing them once here keeps both in agreement.
"""

from __future__ import annotations

from dataclasses import dataclass

from vericlaim.evidence_view import EvidenceView


@dataclass(frozen=True)
class AmountRatio:
    declared: float
    estimate: float
    evidence_ids: tuple[str, ...]

    @property
    def ratio(self) -> float:
        return self.declared / self.estimate


@dataclass(frozen=True)
class DateGap:
    days_estimate_before_incident: int
    """Positive when the estimate is dated before the incident it is supposed to repair."""
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class ZoneComparison:
    source: str
    """'description' or 'image'."""
    zones: frozenset[str]
    estimate_zones: frozenset[str]
    evidence_ids: tuple[str, ...]

    @property
    def overlaps(self) -> bool:
        return bool(self.zones & self.estimate_zones)


def amount_ratio(view: EvidenceView) -> AmountRatio | None:
    declared, estimate = view.declared_amount(), view.estimate_amount()
    if declared is None or estimate is None or estimate.value <= 0:
        return None
    ids = (declared.evidence_id, estimate.evidence_id)
    return AmountRatio(declared.value, estimate.value, ids)


def estimate_date_gap(view: EvidenceView) -> DateGap | None:
    incident, estimate = view.incident_date(), view.estimate_date()
    if incident is None or estimate is None:
        return None
    days = (incident.value - estimate.value).days
    return DateGap(days, (incident.evidence_id, estimate.evidence_id))


def zone_comparisons(view: EvidenceView) -> list[ZoneComparison]:
    """Stated and image zones each compared to the estimate's zones."""
    estimate = view.estimate_zones()
    if estimate is None:
        return []
    sources = [("description", view.stated_zones())] + [
        ("image", fact) for fact in view.image_zones()
    ]
    return [
        ZoneComparison(name, fact.value, estimate.value, (fact.evidence_id, estimate.evidence_id))
        for name, fact in sources
        if fact is not None
    ]


@dataclass(frozen=True)
class ImageStatementComparison:
    """What an image shows vs what the claimant wrote, both as zone tags."""

    image_zones: frozenset[str]
    stated_zones: frozenset[str]
    evidence_ids: tuple[str, ...]

    @property
    def overlaps(self) -> bool:
        return bool(self.image_zones & self.stated_zones)


def image_statement_comparisons(view: EvidenceView) -> list[ImageStatementComparison]:
    """Each image with a vehicle-relative location compared to the description's zones."""
    stated = view.stated_zones()
    if stated is None:
        return []
    return [
        ImageStatementComparison(fact.value, stated.value, (fact.evidence_id, stated.evidence_id))
        for fact in view.image_zones()
    ]


def describe_zones(zones: frozenset[str]) -> str:
    return ", ".join(sorted(zones))
