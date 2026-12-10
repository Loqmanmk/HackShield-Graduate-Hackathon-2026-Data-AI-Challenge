"""Is the declared incident type within the policy's coverage?

Shared by the fraud exposure gate (ADR 0003) and arbiter rule 3, so both read coverage the
same way. Three answers: True, False, or None when we cannot tell (missing type/coverage),
because "unknown" must never be treated as "not covered".
"""

from __future__ import annotations

from collections.abc import Sequence

from vericlaim.config import Settings


def incident_covered(
    incident_type: str | None, coverage: Sequence[str] | None, settings: Settings
) -> bool | None:
    """An incident type absent from the map (e.g. mechanical_failure) has no coverage key."""
    if incident_type is None or coverage is None:
        return None
    coverage_key = settings.incident_coverage_map.get(incident_type)
    return coverage_key is not None and coverage_key in coverage
