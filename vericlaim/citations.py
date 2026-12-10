"""Citation validator: every cited evidence_id / clause id must exist in the EvidenceStore.

An invalid citation rejects the decision (citation_invalid) and routes it to human review;
it is never silently fixed: the rejected decision keeps the offending citations so the
problem stays visible.

Checks:
- existence: an `ev-*` id must be an evidence of the store; a clause `C-xx` must have its
  verbatim text in the store as `ev-contract-c-xx` (clause ids are verifiable, not trusted);
- support: a contract evidence may only be cited together with its clause id, so a decision
  cannot lean on clause text it does not name.
"""

from __future__ import annotations

from vericlaim.errors import ErrorState
from vericlaim.schemas import Decision, EvidenceStore, PipelineError

STEP = "citations"
_CONTRACT_PREFIX = "ev-contract-"


def clause_evidence_id(clause_id: str) -> str:
    return f"{_CONTRACT_PREFIX}{clause_id.lower()}"


def validate(decision: Decision, store: EvidenceStore) -> list[PipelineError]:
    """Empty list when every citation exists and is supported."""
    known = store.evidence_ids()
    unknown = [c for c in decision.citations if _target(c) not in known]
    cited_clauses = {clause_evidence_id(c) for c in decision.citations if c.startswith("C-")}
    unsupported = [
        c
        for c in decision.citations
        if c.startswith(_CONTRACT_PREFIX) and c in known and c not in cited_clauses
    ]
    if not unknown and not unsupported:
        return []
    return [_error(unknown, unsupported)]


def enforce(decision: Decision, store: EvidenceStore) -> Decision:
    """The decision itself when valid; otherwise a new, rejected one routed to review."""
    errors = validate(decision, store)
    if not errors:
        return decision
    return Decision(
        claim_id=decision.claim_id,
        decision="undetermined",
        route="human_review",
        fraud_score=decision.fraud_score,
        fraud_risk=decision.fraud_risk,
        fraud_signals=decision.fraud_signals,
        eligible_amount_eur=None,
        citations=decision.citations,
        confidence=0.0,
        needs_human_review=True,
        explanation=(
            f"Output rejected: {errors[0].message}. A human review is required. "
            f"Rejected draft: {decision.explanation}"
        ),
        status="rejected",
        errors=[*decision.errors, *errors],
        trace=decision.trace,
    )


def _target(citation: str) -> str:
    return clause_evidence_id(citation) if citation.startswith("C-") else citation


def _error(unknown: list[str], unsupported: list[str]) -> PipelineError:
    parts = []
    if unknown:
        parts.append(f"cited id(s) not in the evidence store: {', '.join(unknown)}")
    if unsupported:
        parts.append(f"contract evidence cited without its clause: {', '.join(unsupported)}")
    return PipelineError(
        step=STEP,
        state=ErrorState.CITATION_INVALID,
        message="; ".join(parts),
        details={"unknown": unknown, "unsupported": unsupported},
    )
