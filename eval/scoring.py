"""Outcomes -> metric sections (one function per section, all JSON-serialisable dicts).

Definitions (ADR 0007):
- fraud positive = `fraud_score >= fraud_review_threshold`; truth = the injected pattern
  (`suspicious`), not the expected route: a review is not an accusation;
- a citation set *supports the conclusion* when every required clause is cited and every
  cited clause exists in the store;
- an invalid citation is re-checked here with `citations.validate`, not only read from the
  decision's error states, so a validator bypass would still be counted.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from typing import Any

from eval.metrics import (
    accuracy,
    binary_prf,
    confusion_matrix,
    mean,
    per_class_precision_recall,
    percentile,
    rate,
    threshold_sweep,
)
from eval.runner import CaseOutcome
from eval.truth import CaseTruth
from vericlaim import citations
from vericlaim.errors import ErrorState
from vericlaim.schemas import Decision, EvidenceStore
from vericlaim.zones import normalize_text

DECISIONS = ("covered", "not_covered", "undetermined")
ROUTES = ("automatic", "human_review", "fraud_review")
SWEEP = tuple(round(0.05 * i, 2) for i in range(21))
AMOUNT_TOLERANCE_EUR = 0.01
DEGRADED_CATEGORIES = frozenset(
    {"missing_evidence", "attachment_not_found", "unreadable_file", "unsupported_file",
     "image_quality", "perturbation", "runtime_degraded"}
)  # fmt: skip


def _decisions(outcomes: Sequence[CaseOutcome]) -> list[Decision]:
    return [o.result.decision for o in outcomes]


# --------------------------------------------------------------------- decision / route


def decision_metrics(outcomes: Sequence[CaseOutcome]) -> dict[str, Any]:
    truth = [o.truth.expected_decision for o in outcomes]
    got = [d.decision for d in _decisions(outcomes)]
    full = [_full_match(o) for o in outcomes]
    return {
        "n": len(outcomes),
        "accuracy": accuracy(truth, got),
        "decision_and_route_accuracy": rate(sum(full), len(full)),
        "confusion_matrix": confusion_matrix(truth, got, DECISIONS),
        "by_difficulty": _grouped(outcomes, lambda t: t.difficulty, _full_match),
        "by_category": _grouped(outcomes, lambda t: t.category, _full_match),
    }


def routing_metrics(outcomes: Sequence[CaseOutcome]) -> dict[str, Any]:
    truth = [o.truth.expected_route for o in outcomes]
    got = [d.route for d in _decisions(outcomes)]
    reviewed = sum(d.needs_human_review for d in _decisions(outcomes))
    return {
        "accuracy": accuracy(truth, got),
        "per_route": per_class_precision_recall(truth, got, ROUTES),
        "confusion_matrix": confusion_matrix(truth, got, ROUTES),
        "human_review_rate": rate(reviewed, len(outcomes)),
        "expected_human_review_rate": rate(sum(r != "automatic" for r in truth), len(truth)),
    }


def _full_match(outcome: CaseOutcome) -> bool:
    d = outcome.result.decision
    return d.decision == outcome.truth.expected_decision and d.route == outcome.truth.expected_route


def _grouped(
    outcomes: Sequence[CaseOutcome],
    key: Callable[[CaseTruth], str],
    correct: Callable[[CaseOutcome], bool],
) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[bool]] = defaultdict(list)
    for outcome in outcomes:
        groups[key(outcome.truth)].append(correct(outcome))
    return {
        name: {"n": len(hits), "correct": sum(hits), "accuracy": rate(sum(hits), len(hits))}
        for name, hits in sorted(groups.items())
    }


# ------------------------------------------------------------------------- citations


def citation_metrics(outcomes: Sequence[CaseOutcome]) -> dict[str, Any]:
    invalid = [o.truth.claim_id for o in outcomes if _citation_invalid(o)]
    supported = [_supports_conclusion(o) for o in outcomes]
    extra = [o.truth.claim_id for o in outcomes if _extra_clauses(o)]
    return {
        "invalid_citation_rate": rate(len(invalid), len(outcomes)),
        "invalid_citation_claims": invalid,
        "supports_conclusion_rate": rate(sum(supported), len(supported)),
        "unsupported_claims": [
            o.truth.claim_id for o, ok in zip(outcomes, supported, strict=True) if not ok
        ],
        "claims_citing_extra_clauses": extra,
    }


def _citation_invalid(outcome: CaseOutcome) -> bool:
    decision = outcome.result.decision
    flagged = ErrorState.CITATION_INVALID in decision.error_states
    return flagged or bool(citations.validate(decision, outcome.result.store))


def _clauses(decision: Decision) -> set[str]:
    return {c for c in decision.citations if c.startswith("C-")}


def _supports_conclusion(outcome: CaseOutcome) -> bool:
    cited = _clauses(outcome.result.decision)
    known = outcome.result.store.evidence_ids()
    exists = all(citations.clause_evidence_id(c) in known for c in cited)
    return exists and set(outcome.truth.required_citations) <= cited


def _extra_clauses(outcome: CaseOutcome) -> set[str]:
    return _clauses(outcome.result.decision) - set(outcome.truth.required_citations)


# ----------------------------------------------------------------------------- fraud


def fraud_scores(outcomes: Sequence[CaseOutcome]) -> list[float]:
    return [d.fraud_score or 0.0 for d in _decisions(outcomes)]


def fraud_flags(outcomes: Sequence[CaseOutcome], threshold: float) -> list[bool]:
    return [score >= threshold for score in fraud_scores(outcomes)]


def fraud_metrics(outcomes: Sequence[CaseOutcome], threshold: float) -> dict[str, Any]:
    truth = [o.truth.suspicious for o in outcomes]
    scores = fraud_scores(outcomes)
    sweep = threshold_sweep(scores, truth, SWEEP)
    best = max(sweep, key=lambda row: (row["f1"] or 0.0, row["threshold"]))
    by_route = binary_prf(truth, [d.route == "fraud_review" for d in _decisions(outcomes)])
    return {
        "threshold": threshold,
        "positives": sum(truth),
        "by_score": binary_prf(truth, fraud_flags(outcomes, threshold)),
        "by_fraud_review_route": by_route,
        "risk_level_accuracy": _risk_accuracy(outcomes),
        "scores_suspicious": [s for s, t in zip(scores, truth, strict=True) if t],
        "scores_clean": [s for s, t in zip(scores, truth, strict=True) if not t],
        "sweep": sweep,
        "best_f1_threshold_informational": best["threshold"],
    }


def _risk_accuracy(outcomes: Sequence[CaseOutcome]) -> dict[str, Any]:
    scored = [o for o in outcomes if o.truth.expected_fraud_risk is not None]
    truth = [o.truth.expected_fraud_risk for o in scored]
    got = [o.result.decision.fraud_risk for o in scored]
    return {"n": len(scored), "accuracy": accuracy(truth, got)}


# ------------------------------------------------------------------- eligible amount


def eligible_amount_metrics(outcomes: Sequence[CaseOutcome]) -> dict[str, Any]:
    expected = [o for o in outcomes if o.truth.expected_eligible_eur is not None]
    exact = [o for o in expected if _amount_matches(o)]
    return {
        "n": len(expected),
        "exact_rate": rate(len(exact), len(expected)),
        "mismatches": [
            {
                "claim_id": o.truth.claim_id,
                "expected": o.truth.expected_eligible_eur,
                "got": o.result.decision.eligible_amount_eur,
            }
            for o in expected
            if o not in exact
        ],
    }


def _amount_matches(outcome: CaseOutcome) -> bool:
    got, want = outcome.result.decision.eligible_amount_eur, outcome.truth.expected_eligible_eur
    return got is not None and want is not None and abs(got - want) <= AMOUNT_TOLERANCE_EUR


# ------------------------------------------------------------------------ extraction


def extraction_metrics(outcomes: Sequence[CaseOutcome]) -> dict[str, Any]:
    checks: dict[str, list[bool]] = defaultdict(list)
    misses: list[dict[str, Any]] = []
    for outcome in outcomes:
        for field, expected, got in _field_readings(outcome):
            ok = _field_ok(field, expected, got)
            checks[field].append(ok)
            if not ok:
                misses.append(
                    {"claim_id": outcome.truth.claim_id, "field": field,
                     "expected": expected, "got": got}
                )  # fmt: skip
    every = [hit for hits in checks.values() for hit in hits]
    return {
        "fields": {
            f: {"n": len(h), "accuracy": rate(sum(h), len(h))} for f, h in sorted(checks.items())
        },
        "micro_accuracy": rate(sum(every), len(every)),
        "misses": misses,
    }


def _field_readings(outcome: CaseOutcome) -> list[tuple[str, Any, Any]]:
    """(field, truth, reading) for every field the truth states; a missing reading is None."""
    fields = outcome.truth.expected_fields
    if fields is None:
        return []
    store = outcome.result.store
    truth = {
        "estimate_amount_eur": fields.estimate_amount_eur,
        "estimate_date": fields.estimate_date.isoformat() if fields.estimate_date else None,
        "estimate_reference": fields.estimate_reference,
        "estimate_zone": fields.estimate_zone,
    }
    readings = {
        "estimate_amount_eur": _attribute(store, "ev-pdf-estimate-amount", "amount_eur"),
        "estimate_date": _attribute(store, "ev-pdf-estimate-date", "estimate_date"),
        "estimate_reference": _attribute(store, "ev-pdf-estimate-reference", "reference"),
        "estimate_zone": _attribute(store, "ev-pdf-estimate-zone", "zone"),
    }
    rows = [(name, value, readings[name]) for name, value in truth.items() if value is not None]
    images = _image_damage_readings(store)
    for index, expected in enumerate(fields.image_damage):
        if expected is not None:
            got = images[index] if index < len(images) else None
            rows.append(("image_damage", expected, got))
    return rows


def _field_ok(field: str, expected: Any, got: Any) -> bool:
    if got is None:
        return False
    if field == "estimate_amount_eur":
        return abs(float(got) - float(expected)) <= AMOUNT_TOLERANCE_EUR
    if field == "estimate_zone":
        return normalize_text(str(got)).strip() == normalize_text(str(expected)).strip()
    return bool(got == expected)


def _attribute(store: EvidenceStore, evidence_id: str, name: str) -> Any:
    if not store.has(evidence_id):
        return None
    return store.get(evidence_id).attributes.get(name)


def _image_damage_readings(store: EvidenceStore) -> list[bool | None]:
    """Per image in attachment order: damage seen (bool) or unusable (None)."""
    readings: list[bool | None] = []
    for evidence in store.evidences:
        eid = evidence.evidence_id
        if eid.startswith("ev-img-") and eid.endswith("-damage"):
            readings.append(bool(evidence.attributes.get("damage_present")))
        elif eid.startswith("ev-img-") and eid.endswith("-unreadable"):
            readings.append(None)
    return readings


# ------------------------------------------------------------ robustness / runtime


def robustness_metrics(outcomes: Sequence[CaseOutcome]) -> dict[str, Any]:
    decisions = _decisions(outcomes)
    states = Counter(e.state.value for d in decisions for e in d.errors)
    claims_with = Counter(s.value for d in decisions for s in set(d.error_states))
    traces = [d.trace for d in decisions if d.trace]
    regenerations = sum(t.llm_regenerations for t in traces)
    rejected = sum(d.status == "rejected" for d in decisions)
    return {
        "decisions_produced": len(decisions),
        "rejected_rate": rate(rejected, len(decisions)),
        "error_states": dict(sorted(states.items())),
        "claims_with_error_state": dict(sorted(claims_with.items())),
        "input_rejections": claims_with.get(ErrorState.INVALID_INPUT.value, 0),
        "output_schema_errors": rejected + _store_failures(decisions),
        "llm_regenerations": regenerations,
        "llm_calls": sum(t.llm_calls for t in traces),
        "llm_fallbacks": sum(t.llm_fallbacks for t in traces),
    }


def _store_failures(decisions: Sequence[Decision]) -> int:
    """Claims whose EvidenceStore failed validation (degraded to contract evidences)."""
    return sum("evidence_store" in d.trace.failed_steps() for d in decisions if d.trace)


def latency_metrics(outcomes: Sequence[CaseOutcome]) -> dict[str, Any]:
    traces = [d.trace for d in _decisions(outcomes) if d.trace is not None]
    totals = [t.total_latency_ms for t in traces]
    per_step: dict[str, list[float]] = defaultdict(list)
    failed: Counter[str] = Counter()
    for trace in traces:
        for step in trace.steps:
            per_step[step.step].append(step.latency_ms)
            failed[step.step] += step.status == "failed"
    return {
        "per_claim_ms": {"mean": mean(totals), "p95": percentile(totals, 95), "max": max(totals)}
        if totals
        else {},
        "per_step_ms": {
            name: {
                "mean": mean(values),
                "p95": percentile(values, 95),
                "failure_rate": rate(failed[name], len(values)),
            }
            for name, values in per_step.items()
        },
    }


def cost_metrics(outcomes: Sequence[CaseOutcome]) -> dict[str, Any]:
    """Token cost recorded per claim in the trace (0 offline); local CPU/GPU time not priced."""
    traces = [d.trace for d in _decisions(outcomes) if d.trace]
    calls = sum(t.llm_calls for t in traces)
    total = sum(t.llm_cost_eur for t in traces)
    return {
        "llm_calls_per_claim": rate(calls, len(outcomes)),
        "llm_tokens": {
            "input": sum(t.llm_input_tokens for t in traces),
            "output": sum(t.llm_output_tokens for t in traces),
        },
        "eur_per_claim": total / len(outcomes) if outcomes else None,
        "formula": "sum over claims of tokens x model price (config), / claims",
    }


# ----------------------------------------------------------------------- degradation


def degradation_metrics(outcomes: Sequence[CaseOutcome]) -> dict[str, Any]:
    """Expected vs actual route when an image, a document or a model is unavailable."""
    rows = [_degradation_row(o) for o in outcomes if _is_degraded(o.truth)]
    by_component: dict[str, list[bool]] = defaultdict(list)
    for row in rows:
        by_component[row["component"]].append(row["route_ok"])
    return {
        "cases": rows,
        "by_component": {
            name: {"n": len(hits), "route_accuracy": rate(sum(hits), len(hits))}
            for name, hits in sorted(by_component.items())
        },
    }


def _is_degraded(truth: CaseTruth) -> bool:
    if truth.simulation:
        return True
    review = truth.expected_route == "human_review" and "C-03" in truth.required_citations
    return review and truth.category in DEGRADED_CATEGORIES


def _component(truth: CaseTruth) -> str:
    if truth.simulation:
        return "model"
    fields = truth.expected_fields
    return "document" if fields is None or fields.estimate_amount_eur is None else "image"


def _condition(truth: CaseTruth) -> str:
    """Simulation key, else the perturbation's own wording, else the scenario category."""
    if truth.simulation_key:
        return truth.simulation_key
    if truth.category == "perturbation":
        return truth.rationale.split(" (C-")[0]
    return truth.category


def _degradation_row(outcome: CaseOutcome) -> dict[str, Any]:
    truth, decision = outcome.truth, outcome.result.decision
    return {
        "claim_id": truth.claim_id,
        "component": _component(truth),
        "condition": _condition(truth),
        "simulation_applied": outcome.simulation_applied,
        "fallback_observed": _fallback_reason(outcome.result.store),
        "expected_route": truth.expected_route,
        "route": decision.route,
        "route_ok": decision.route == truth.expected_route,
        "error_states": sorted({s.value for s in decision.error_states}),
    }


def _fallback_reason(store: EvidenceStore) -> str | None:
    reasons = [e.attributes.get("fallback_reason") for e in store.evidences]
    return next((str(r) for r in reasons if r), None)
