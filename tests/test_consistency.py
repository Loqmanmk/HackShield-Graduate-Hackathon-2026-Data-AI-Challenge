"""Cross-modal consistency: each check alone, then the aggregation."""

from __future__ import annotations

import re

import pytest

from tests.factories import claim_evidences
from vericlaim.config import Settings
from vericlaim.consistency import (
    AmountAgreementCheck,
    EstimateDateCheck,
    ImageStatementZoneCheck,
    ZoneAgreementCheck,
    audit,
)
from vericlaim.evidence_view import EvidenceView

S = Settings()


def _view(**kwargs: object) -> EvidenceView:
    return EvidenceView(claim_evidences(**kwargs))  # type: ignore[arg-type]


# --------------------------------------------------------------- estimate date


def test_estimate_before_incident_is_inconsistent() -> None:
    result = EstimateDateCheck().check(_view(estimate_date="2026-11-10"), S)
    assert result is not None and result.status == "inconsistent"
    assert "ev-pdf-estimate-date" in result.evidence_ids


def test_estimate_after_or_same_day_is_consistent() -> None:
    for day in ("2026-11-17", "2026-11-20"):
        result = EstimateDateCheck().check(_view(estimate_date=day), S)
        assert result is not None and result.status == "consistent"


def test_estimate_date_not_applicable_without_estimate() -> None:
    assert EstimateDateCheck().check(_view(estimate_date=None), S) is None


# --------------------------------------------------------------------- amounts


@pytest.mark.parametrize(
    ("declared", "status"),
    [(1850, "consistent"), (2000, "consistent"), (3000, "ambiguous"), (9800, "inconsistent")],
)
def test_amount_agreement(declared: float, status: str) -> None:
    result = AmountAgreementCheck().check(_view(declared=declared, estimate=1850), S)
    assert result is not None and result.status == status


def test_amount_not_applicable_without_both_amounts() -> None:
    assert AmountAgreementCheck().check(_view(estimate=None), S) is None
    assert AmountAgreementCheck().check(_view(declared=None), S) is None


def test_zero_estimate_is_not_divided_by() -> None:
    assert AmountAgreementCheck().check(_view(estimate=0), S) is None


# ----------------------------------------------------------------------- zones


def test_stated_zone_overlapping_estimate_is_consistent() -> None:
    result = ZoneAgreementCheck().check(_view(description="Lateral impact"), S)
    assert result is not None and result.status == "consistent"


def test_stated_zone_disjoint_from_estimate_is_ambiguous() -> None:
    result = ZoneAgreementCheck().check(_view(description="Rear impact"), S)
    assert result is not None and result.status == "ambiguous"
    assert set(result.evidence_ids) == {"ev-form-incident-description", "ev-pdf-estimate-zone"}


def test_image_zone_disjoint_from_estimate_is_ambiguous() -> None:
    view = _view(description="Major damage", image_zones=[["rear"]])
    result = ZoneAgreementCheck().check(view, S)
    assert result is not None and result.status == "ambiguous"
    assert "ev-img-1-damage" in result.evidence_ids


def test_zone_not_applicable_without_zones() -> None:
    assert ZoneAgreementCheck().check(_view(description="Major damage"), S) is None
    assert ZoneAgreementCheck().check(_view(estimate_zones=None), S) is None


# ------------------------------------------------------ image vs description


def test_image_zone_matching_the_description_is_consistent() -> None:
    view = _view(description="Choc lateral gauche", image_zones=[["left", "side"]])
    result = ImageStatementZoneCheck().check(view, S)
    assert result is not None and result.status == "consistent"


def test_image_zone_contradicting_the_description_is_ambiguous() -> None:
    view = _view(description="Rear impact", image_zones=[["front"]])
    result = ImageStatementZoneCheck().check(view, S)
    assert result is not None and result.status == "ambiguous"
    assert set(result.evidence_ids) == {"ev-img-1-damage", "ev-form-incident-description"}
    assert "front" in result.issue and "rear" in result.issue


def test_image_check_silent_without_a_vehicle_side() -> None:
    """The heuristic / YOLO only give a frame position: nothing to compare."""
    assert ImageStatementZoneCheck().check(_view(description="Rear impact"), S) is None
    view = _view(description="Major damage", image_zones=[["front"]])
    assert ImageStatementZoneCheck().check(view, S) is None


# ----------------------------------------------------------------- aggregation


def test_coherent_claim_is_consistent() -> None:
    consistency = audit(claim_evidences(), S)
    assert consistency.status == "consistent"
    assert consistency.issues == []


def test_inconsistent_wins_over_ambiguous() -> None:
    evidences = claim_evidences(estimate_date="2026-11-01", description="Rear impact")
    assert audit(evidences, S).status == "inconsistent"


def test_ambiguous_when_only_ambiguous() -> None:
    assert audit(claim_evidences(description="Rear impact"), S).status == "ambiguous"


def test_nothing_to_cross_check_is_ambiguous_not_consistent() -> None:
    evidences = claim_evidences(estimate=None, estimate_date=None, estimate_zones=None)
    consistency = audit(evidences, S)
    assert consistency.status == "ambiguous"
    assert "could be cross-checked" in consistency.issues[0]


def test_issues_cite_existing_evidence_ids() -> None:
    evidences = claim_evidences(estimate_date="2026-11-01", declared=9800, description="Rear")
    known = {e.evidence_id for e in evidences}
    issues = audit(evidences, S).issues
    assert len(issues) == 3
    for issue in issues:
        cited = re.findall(r"ev-[a-z0-9-]+", issue)
        assert cited and set(cited) <= known
