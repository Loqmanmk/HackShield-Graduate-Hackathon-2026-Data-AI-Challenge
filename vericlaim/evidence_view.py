"""Typed, attributable read access to the facts the cross-checks compare.

The one module that knows which evidence id and attribute hold which fact, so the
consistency audit and the fraud signals never duplicate that knowledge (DRY). Every getter
returns a `Fact` (value + the evidence id it came from) or None when the fact is absent or
malformed: missing stays missing and is never guessed.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any, Generic, NamedTuple, TypeVar

from vericlaim.schemas import Evidence
from vericlaim.zones import zone_tags

T = TypeVar("T")

INCIDENT_DATE = "ev-form-incident-date"
INCIDENT_TYPE = "ev-form-incident-type"
DESCRIPTION = "ev-form-incident-description"
DECLARED_AMOUNT = "ev-form-declared-amount"
DECLARATION_DELAY = "ev-form-declaration-delay"
POLICY_DATES = "ev-policy-dates"
POLICY_COVERAGE = "ev-policy-coverage"
ESTIMATE_DOCUMENT = "ev-pdf-estimate-document"
ESTIMATE_AMOUNT = "ev-pdf-estimate-amount"
ESTIMATE_DATE = "ev-pdf-estimate-date"
ESTIMATE_ZONE = "ev-pdf-estimate-zone"
ESTIMATE_UNREADABLE = "ev-pdf-estimate-unreadable"
POLICY_DEDUCTIBLE = "ev-policy-deductible"
IMAGE_PREFIX = "ev-img-"
UNREADABLE_SUFFIX = "-unreadable"
ATTACHMENT_SUFFIX = "-attachment"


class Fact(NamedTuple, Generic[T]):
    """A value and the id of the evidence it was read from."""

    value: T
    evidence_id: str


class EvidenceView:
    """Read-only accessor over the evidences of one claim."""

    def __init__(self, evidences: Iterable[Evidence]) -> None:
        self._evidences = list(evidences)
        self._by_id = {e.evidence_id: e for e in self._evidences}

    # ------------------------------------------------------------------ form

    def incident_date(self) -> Fact[date] | None:
        return self._date(INCIDENT_DATE, "incident_date")

    def incident_type(self) -> Fact[str] | None:
        return self._text(INCIDENT_TYPE, "incident_type")

    def description(self) -> Fact[str] | None:
        return self._text(DESCRIPTION, "description")

    def declared_amount(self) -> Fact[float] | None:
        return self._number(DECLARED_AMOUNT, "amount_eur")

    def declaration_delay(self) -> Fact[int] | None:
        fact = self._number(DECLARATION_DELAY, "delay_days")
        return None if fact is None else Fact(int(fact.value), fact.evidence_id)

    def stated_zones(self) -> Fact[frozenset[str]] | None:
        """Zones named in the free-text description (same vocabulary as the estimate)."""
        description = self.description()
        if description is None:
            return None
        tags = frozenset(zone_tags(description.value))
        return Fact(tags, description.evidence_id) if tags else None

    # ---------------------------------------------------------------- policy

    def policy_start(self) -> Fact[date] | None:
        return self._date(POLICY_DATES, "effective_from")

    def policy_end(self) -> Fact[date] | None:
        return self._date(POLICY_DATES, "effective_to")

    def deductible(self) -> Fact[float] | None:
        return self._number(POLICY_DEDUCTIBLE, "deductible_eur")

    def policy_coverage(self) -> Fact[tuple[str, ...]] | None:
        value = self._attribute(POLICY_COVERAGE, "coverage")
        if not isinstance(value, list | tuple):
            return None
        return Fact(tuple(str(v) for v in value), POLICY_COVERAGE)

    # -------------------------------------------------------------- estimate

    def estimate_amount(self) -> Fact[float] | None:
        """EUR only: a foreign-currency amount is not comparable without conversion."""
        return self._number(ESTIMATE_AMOUNT, "amount_eur")

    def estimate_date(self) -> Fact[date] | None:
        return self._date(ESTIMATE_DATE, "estimate_date")

    def estimate_sha256(self) -> Fact[str] | None:
        return self._text(ESTIMATE_DOCUMENT, "sha256")

    def estimate_zones(self) -> Fact[frozenset[str]] | None:
        return self._zones(ESTIMATE_ZONE)

    def has_usable_estimate(self) -> bool:
        """An estimate whose amount could be read: the basis of most fraud signals."""
        return self.estimate_amount() is not None

    def has_estimate_document(self) -> bool:
        """An estimate was provided, readable or not ("present but unusable" != "missing")."""
        return ESTIMATE_DOCUMENT in self._by_id or ESTIMATE_UNREADABLE in self._by_id

    # ----------------------------------------------------------------- quality

    def unreadable(self) -> list[str]:
        """Ids of evidences that record a source present but unusable."""
        return [e.evidence_id for e in self._evidences if e.evidence_id.endswith(UNREADABLE_SUFFIX)]

    def confidence(self, evidence_id: str) -> float | None:
        evidence = self._by_id.get(evidence_id)
        return None if evidence is None else evidence.confidence

    # ---------------------------------------------------------------- images

    def image_ids(self) -> list[str]:
        """Every image evidence, whether it records a provided file or an analysis."""
        return [e.evidence_id for e in self._evidences if e.evidence_id.startswith(IMAGE_PREFIX)]

    def image_attachment_ids(self) -> list[str]:
        """Only the 'an image file was provided' facts, not what an analysis read in it."""
        return [i for i in self.image_ids() if i.endswith(ATTACHMENT_SUFFIX)]

    def has_image(self) -> bool:
        return bool(self.image_ids())

    def image_zones(self) -> list[Fact[frozenset[str]]]:
        facts = [self._zones(e.evidence_id) for e in self._evidences]
        return [f for f in facts if f is not None and f.evidence_id.startswith(IMAGE_PREFIX)]

    # --------------------------------------------------------------- helpers

    def _attribute(self, evidence_id: str, key: str) -> Any:
        evidence = self._by_id.get(evidence_id)
        return None if evidence is None else evidence.attributes.get(key)

    def _text(self, evidence_id: str, key: str) -> Fact[str] | None:
        value = self._attribute(evidence_id, key)
        return Fact(value, evidence_id) if isinstance(value, str) and value else None

    def _number(self, evidence_id: str, key: str) -> Fact[float] | None:
        value = self._attribute(evidence_id, key)
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        return Fact(value, evidence_id)

    def _date(self, evidence_id: str, key: str) -> Fact[date] | None:
        value = self._attribute(evidence_id, key)
        try:
            return Fact(date.fromisoformat(value), evidence_id) if isinstance(value, str) else None
        except ValueError:
            return None

    def _zones(self, evidence_id: str) -> Fact[frozenset[str]] | None:
        value = self._attribute(evidence_id, "zone_tags")
        if not isinstance(value, list | tuple) or not value:
            return None
        return Fact(frozenset(str(v) for v in value), evidence_id)
