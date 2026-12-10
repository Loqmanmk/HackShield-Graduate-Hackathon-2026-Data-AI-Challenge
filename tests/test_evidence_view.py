"""EvidenceView: typed, attributable access to the facts the checks compare."""

from __future__ import annotations

from datetime import date

from tests.factories import claim_evidences, ev
from vericlaim.evidence_view import EvidenceView


def test_getters_return_value_and_evidence_id() -> None:
    view = EvidenceView(claim_evidences())
    assert view.incident_date() is not None
    assert view.incident_date() == (date(2026, 11, 17), "ev-form-incident-date")
    assert view.estimate_date() == (date(2026, 11, 18), "ev-pdf-estimate-date")
    assert view.declared_amount() == (1850, "ev-form-declared-amount")
    assert view.estimate_amount() == (1850, "ev-pdf-estimate-amount")
    assert view.incident_type() == ("collision", "ev-form-incident-type")
    assert view.policy_start() == (date(2026, 1, 1), "ev-policy-dates")
    assert view.policy_coverage() == (("collision_damage", "theft"), "ev-policy-coverage")
    assert view.estimate_sha256() == ("sha-estimate", "ev-pdf-estimate-document")
    assert view.estimate_zones() == (frozenset({"front", "left", "side"}), "ev-pdf-estimate-zone")


def test_absent_evidence_gives_none() -> None:
    view = EvidenceView(claim_evidences(estimate=None, estimate_date=None, delay_days=None))
    assert view.estimate_amount() is None
    assert view.estimate_date() is None
    assert view.declaration_delay() is None
    assert not view.has_usable_estimate()


def test_non_eur_amount_is_not_an_eur_amount() -> None:
    view = EvidenceView([ev("ev-pdf-estimate-amount", "pdf", amount=500, currency="USD")])
    assert view.estimate_amount() is None


def test_stated_zones_come_from_the_description() -> None:
    view = EvidenceView(claim_evidences(description="Choc arrière sur parking"))
    assert view.stated_zones() == (frozenset({"rear"}), "ev-form-incident-description")
    assert EvidenceView(claim_evidences(description="Major damage")).stated_zones() is None


def test_image_zones_one_fact_per_image() -> None:
    view = EvidenceView(claim_evidences(image_zones=[["front"], [], ["left", "side"]]))
    assert view.image_zones() == [
        (frozenset({"front"}), "ev-img-1-damage"),
        (frozenset({"left", "side"}), "ev-img-3-damage"),
    ]


def test_malformed_attribute_is_ignored_not_crashed() -> None:
    view = EvidenceView([ev("ev-form-incident-date", incident_date="not-a-date")])
    assert view.incident_date() is None
