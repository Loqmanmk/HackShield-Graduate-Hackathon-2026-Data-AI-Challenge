"""Run a labelled case set through the real pipeline, applying runtime degradations.

The whole set runs as one batch (so the cross-claim duplicate-document check sees every
claim). Each simulated degradation re-runs the batch with derived Settings and keeps only
the result of the claims that asked for it.

Design: Registry (`SIMULATIONS`). A degradation the code base cannot produce yet maps to
None: the claim then runs normally and is reported `simulation_applied=False`, never
counted as a tested fallback.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from eval.truth import CaseTruth
from vericlaim.config import Settings
from vericlaim.intake import load_claims
from vericlaim.orchestrator import ClaimResult, build_default_pipeline

logger = logging.getLogger(__name__)

MISSING_WEIGHTS = "models/__evaluation-missing-weights__.pt"

SettingsOverride = Callable[[Settings], Settings]
SIMULATIONS: dict[str, SettingsOverride | None] = {
    "image_backend=yolo_missing_weights": lambda s: s.model_copy(
        update={"image_backend": "yolo", "image_yolo_weights": MISSING_WEIGHTS}
    ),
    # Fault-injection providers (vericlaim/llm/provider.py): no network, deterministic.
    "llm=invalid_json": lambda s: s.model_copy(update={"llm_provider": "simulated_invalid_json"}),
    "llm=unavailable": lambda s: s.model_copy(update={"llm_provider": "simulated_unavailable"}),
}


@dataclass(frozen=True)
class CaseSet:
    name: str
    claims: Path
    policies: Path | None
    contract: Path
    truths: Mapping[str, CaseTruth]


@dataclass(frozen=True)
class CaseOutcome:
    truth: CaseTruth
    result: ClaimResult
    simulation_applied: bool | None = None
    """None: no degradation asked; False: asked but not reproducible yet."""


def simulation_override(key: str | None) -> SettingsOverride | None:
    if key is None:
        return None
    if key not in SIMULATIONS:
        logger.warning("unknown simulation %s: the claim runs without it", key)
    return SIMULATIONS.get(key)


def run_case_set(case_set: CaseSet, settings: Settings) -> list[CaseOutcome]:
    """One outcome per labelled claim, in claim-file order (unlabelled claims are skipped)."""
    results = _run(case_set, settings)
    applied: dict[str, bool] = {}
    for key in sorted({t.simulation_key for t in case_set.truths.values() if t.simulation_key}):
        override = simulation_override(key)
        ids = [cid for cid, t in case_set.truths.items() if t.simulation_key == key]
        applied.update(dict.fromkeys(ids, override is not None))
        if override is not None:
            degraded = _run(case_set, override(settings))
            results.update({cid: degraded[cid] for cid in ids if cid in degraded})
    return [
        CaseOutcome(truth=case_set.truths[cid], result=result, simulation_applied=applied.get(cid))
        for cid, result in results.items()
        if cid in case_set.truths
    ]


def _run(case_set: CaseSet, settings: Settings) -> dict[str, ClaimResult]:
    pipeline = build_default_pipeline(case_set.contract, settings)
    contexts = load_claims(case_set.claims, case_set.policies, settings)
    return {r.decision.claim_id: r for r in pipeline.run_batch(contexts)}
