"""Incident-type vs policy coverage: shared by fraud gating and arbiter rule 3."""

from __future__ import annotations

from vericlaim.config import Settings
from vericlaim.coverage import incident_covered


def test_mapped_and_covered() -> None:
    assert incident_covered("collision", ["collision_damage"], Settings()) is True


def test_mapped_but_not_in_policy() -> None:
    assert incident_covered("collision", ["third_party_liability"], Settings()) is False


def test_unmapped_type_is_not_covered() -> None:
    assert incident_covered("mechanical_failure", ["collision_damage"], Settings()) is False


def test_unknown_inputs_are_undecided() -> None:
    assert incident_covered(None, ["collision_damage"], Settings()) is None
    assert incident_covered("collision", None, Settings()) is None


def test_map_comes_from_config() -> None:
    settings = Settings(incident_coverage_map={"mechanical_failure": "breakdown"})
    assert incident_covered("mechanical_failure", ["breakdown"], settings) is True
