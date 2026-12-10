"""Evidence factories: build the agents' evidence shapes directly, field by field."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from vericlaim.schemas import Evidence, SourceType

_UNSET: Any = object()


def ev(evidence_id: str, source_type: SourceType = "form", **attributes: Any) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        source_type=source_type,
        claim=f"test evidence {evidence_id}",
        confidence=1.0,
        attributes=attributes,
    )


def claim_evidences(
    *,
    incident_date: str | None = "2026-11-17",
    incident_type: str | None = "collision",
    description: str | None = "Lateral impact while parking.",
    declared: float | None = 1850,
    estimate: float | None = 1850,
    estimate_date: str | None = "2026-11-18",
    estimate_zones: Sequence[str] | None = ("front", "left", "side"),
    estimate_sha: str | None = "sha-estimate",
    policy_from: str | None = "2026-01-01",
    coverage: Sequence[str] | None = ("collision_damage", "theft"),
    delay_days: int | None = None,
    image_zones: Sequence[Sequence[str]] = (),
    deductible: float | None = 300,
    images: int = 0,
) -> list[Evidence]:
    """A normal, coherent claim by default; pass None to drop a piece of evidence."""
    out: list[Evidence] = []
    if incident_date is not None:
        out.append(ev("ev-form-incident-date", incident_date=incident_date))
    if incident_type is not None:
        out.append(ev("ev-form-incident-type", incident_type=incident_type))
    if description is not None:
        words = len(description.split())
        out.append(ev("ev-form-incident-description", description=description, word_count=words))
    if declared is not None:
        out.append(ev("ev-form-declared-amount", amount_eur=declared))
    if delay_days is not None:
        out.append(ev("ev-form-declaration-delay", delay_days=delay_days))
    if policy_from is not None:
        out.append(
            ev(
                "ev-policy-dates",
                "contract",
                effective_from=policy_from,
                effective_to="2026-12-31",
            )
        )
    if coverage is not None:
        out.append(ev("ev-policy-coverage", "contract", coverage=list(coverage)))
    if deductible is not None:
        out.append(ev("ev-policy-deductible", "contract", deductible_eur=deductible))
    if estimate_sha is not None:
        out.append(ev("ev-pdf-estimate-document", "pdf", sha256=estimate_sha, file="e.txt"))
    if estimate is not None:
        out.append(ev("ev-pdf-estimate-amount", "pdf", amount=estimate, amount_eur=estimate))
    if estimate_date is not None:
        out.append(ev("ev-pdf-estimate-date", "pdf", estimate_date=estimate_date))
    if estimate_zones is not None:
        out.append(ev("ev-pdf-estimate-zone", "pdf", zone="z", zone_tags=list(estimate_zones)))
    for index in range(1, images + 1):
        out.append(ev(f"ev-img-photo-{index}-attachment", "image", analysed=False))
    for index, tags in enumerate(image_zones, 1):
        out.append(ev(f"ev-img-{index}-damage", "image", zone_tags=list(tags)))
    return out
