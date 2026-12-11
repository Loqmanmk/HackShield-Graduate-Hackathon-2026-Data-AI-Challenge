"""Pydantic v2 models: Claim, Policy, Attachment, Evidence, EvidenceStore, FraudAssessment,
Consistency, Decision, PipelineError, Trace.

Mirrors contracts/evidence-store.schema.json; extensions are additive and optional only
(see docs/decisions/0001-evidence-store-extensions.md). Invariants that must never be
violated downstream (id formats, review routing, non-accusatory wording) are enforced
here so that an invalid object simply cannot be constructed.
"""

from __future__ import annotations

import re
from datetime import date as Date  # noqa: N812 - avoid clashing with the `date` field name
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from vericlaim.errors import ErrorState

EVIDENCE_ID_PATTERN = r"^ev-[a-z0-9]+(?:-[a-z0-9]+)*$"
CLAUSE_ID_PATTERN = r"^C-\d{2}$"
_CITATION_RE = re.compile(f"{EVIDENCE_ID_PATTERN}|{CLAUSE_ID_PATTERN}")

# Fraud is a risk, never a verdict (rule 3 / clause C-04). English + French forms.
ACCUSATORY_RE = re.compile(
    r"\b(fraudulent\w*|fraudster\w*|liars?|lying|frauduleu\w*|fraudeur\w*|menteu\w*|escroc\w*)\b",
    re.IGNORECASE,
)

SourceType = Literal["form", "image", "pdf", "audio", "contract"]
AttachmentType = Literal["image", "pdf", "text", "audio", "unknown"]
CoverageDecision = Literal["covered", "not_covered", "undetermined"]
Route = Literal["automatic", "human_review", "fraud_review"]
FraudRisk = Literal["low", "medium", "high", "unknown"]
ConsistencyStatus = Literal["consistent", "ambiguous", "inconsistent"]


class _Strict(BaseModel):
    """Base: unknown fields are errors, so typos and smuggled fields never pass silently."""

    model_config = ConfigDict(extra="forbid")


class _Frozen(_Strict):
    """Value Object base: immutable, so no step downstream can alter what an earlier step saw."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- inputs


class Attachment(_Frozen):
    """A raw attachment reference. Only intake and specialist agents may open it."""

    path: str = Field(min_length=1)
    type: AttachmentType | None = None
    """Declared type if the claim provides one; intake classifies otherwise."""


class Incident(_Frozen):
    date: Date
    type: str | None = None
    description: str = ""
    location: str | None = None


class Claim(_Frozen):
    """Claim form. Accepts both the synthetic-dataset and the sample-claim layouts."""

    claim_id: str = Field(min_length=1)
    policy_id: str = Field(min_length=1)
    domain: Literal["auto"] = "auto"
    incident: Incident
    estimated_amount_eur: float | None = Field(default=None, ge=0)
    attachments: list[Attachment] = Field(default_factory=list)
    reported_by: str | None = None
    declared_at: datetime | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalize_layouts(cls, raw_claim: Any) -> Any:
        """Map the two starter layouts onto one shape without losing information.

        sample-claim nests the amount under `incident` and the policy id under `policy`,
        and lists attachments as objects; synthetic claims use flat fields and path strings.
        """
        if not isinstance(raw_claim, dict):
            return raw_claim
        fields = dict(raw_claim)
        _hoist_incident_amount(fields)
        _hoist_embedded_policy_id(fields)
        fields["attachments"] = [
            {"path": item} if isinstance(item, str) else item
            for item in fields.get("attachments", [])
        ]
        return fields


def _hoist_incident_amount(fields: dict[str, Any]) -> None:
    incident = fields.get("incident")
    if not isinstance(incident, dict) or "estimated_amount_eur" not in incident:
        return
    incident = dict(incident)
    fields.setdefault("estimated_amount_eur", incident.pop("estimated_amount_eur"))
    fields["incident"] = incident


def _hoist_embedded_policy_id(fields: dict[str, Any]) -> None:
    embedded_policy = fields.pop("policy", None)
    if isinstance(embedded_policy, dict) and "policy_id" not in fields:
        fields["policy_id"] = embedded_policy.get("policy_id")


class Policy(_Frozen):
    policy_id: str = Field(min_length=1)
    product: str | None = None
    effective_from: Date
    effective_to: Date
    coverage: list[str]
    deductible_eur: float = Field(ge=0)

    @model_validator(mode="after")
    def _dates_ordered(self) -> Policy:
        if self.effective_to < self.effective_from:
            raise ValueError("effective_to is before effective_from")
        return self

    def covers_date(self, day: Date) -> bool:
        """Inclusive on both ends, matching the 'between the effective dates' wording of C-01."""
        return self.effective_from <= day <= self.effective_to


# ---------------------------------------------------------------- evidence store


class Evidence(_Frozen):
    evidence_id: str = Field(pattern=EVIDENCE_ID_PATTERN)
    source_type: SourceType
    source_ref: str | None = None
    claim: str = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)
    attributes: dict[str, Any] = Field(default_factory=dict)
    extractor: str | None = Field(default=None, min_length=1)
    """Extension: name of the agent/backend that produced it, so every fact is attributable."""
    latency_ms: float | None = Field(default=None, ge=0)
    """Extension: extraction latency, feeding the per-agent latency metrics."""


class FraudSignal(_Frozen):
    """One explainable fraud-risk signal; it must point to the evidence that triggered it."""

    signal_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    weight: float = Field(ge=0, le=1)
    evidence_ids: list[str] = Field(min_length=1)
    reason: str = Field(min_length=1)


class FraudAssessment(_Frozen):
    score: float = Field(ge=0, le=1)
    signals: list[str] = Field(default_factory=list)
    """Contract field: human-readable signal descriptions."""
    risk_level: FraudRisk = "unknown"
    """Extension: banded risk; `unknown` when evidence is missing (missing != fraud)."""
    signal_details: list[FraudSignal] = Field(default_factory=list)
    """Extension: structured signals with weights and supporting evidence ids."""


class Consistency(_Frozen):
    status: ConsistencyStatus
    issues: list[str] = Field(default_factory=list)


class EvidenceStore(_Frozen):
    """The only input of the blind arbiter. Immutable once built."""

    claim_id: str = Field(min_length=1)
    domain: Literal["auto"] = "auto"
    evidences: list[Evidence]
    fraud: FraudAssessment
    consistency: Consistency

    @model_validator(mode="after")
    def _referential_integrity(self) -> EvidenceStore:
        ids = [e.evidence_id for e in self.evidences]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate evidence_id(s): {dupes}")
        known = set(ids)
        dangling = sorted(
            {i for s in self.fraud.signal_details for i in s.evidence_ids if i not in known}
        )
        if dangling:
            raise ValueError(f"fraud signal cites unknown evidence_id(s): {dangling}")
        return self

    def evidence_ids(self) -> set[str]:
        return {e.evidence_id for e in self.evidences}

    def has(self, evidence_id: str) -> bool:
        return any(e.evidence_id == evidence_id for e in self.evidences)

    def get(self, evidence_id: str) -> Evidence:
        for e in self.evidences:
            if e.evidence_id == evidence_id:
                return e
        raise KeyError(evidence_id)

    def to_contract_json(self) -> dict[str, Any]:
        """JSON-mode dump that validates against the contract.

        None values are dropped because the contract types optional fields (e.g. source_ref)
        as plain strings, not nullable; extensions are optional so they pass through.
        """
        return self.model_dump(mode="json", exclude_none=True)


# ------------------------------------------------------------------ observability


class PipelineError(_Frozen):
    step: str = Field(min_length=1)
    state: ErrorState
    message: str = Field(min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)


class StepTrace(_Frozen):
    step: str = Field(min_length=1)
    status: Literal["ok", "failed", "skipped"]
    latency_ms: float = Field(ge=0)
    error: PipelineError | None = None
    retries: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _failed_has_error(self) -> StepTrace:
        if self.status == "failed" and self.error is None:
            raise ValueError("a failed step must record its PipelineError")
        return self


class Trace(_Strict):
    """Deliberately mutable: the orchestrator appends a StepTrace as each step finishes."""

    claim_id: str = Field(min_length=1)
    steps: list[StepTrace] = Field(default_factory=list)
    llm_regenerations: int = Field(default=0, ge=0)
    llm_calls: int = Field(default=0, ge=0)
    llm_fallbacks: int = Field(default=0, ge=0)
    """LLM calls abandoned (unavailable, or still invalid after retries): local path used."""
    llm_input_tokens: int = Field(default=0, ge=0)
    llm_output_tokens: int = Field(default=0, ge=0)
    llm_cost_eur: float = Field(default=0.0, ge=0)

    @property
    def total_latency_ms(self) -> float:
        return sum(s.latency_ms for s in self.steps)

    def failed_steps(self) -> list[str]:
        return [s.step for s in self.steps if s.status == "failed"]


# --------------------------------------------------------------------- decision


class Decision(_Frozen):
    """Final output. Immutable: a rejection derives a new Decision, it never edits this one."""

    claim_id: str = Field(min_length=1)
    decision: CoverageDecision
    route: Route
    fraud_score: float | None = Field(default=None, ge=0, le=1)
    fraud_risk: FraudRisk
    fraud_signals: list[str] = Field(default_factory=list)
    eligible_amount_eur: float | None = Field(default=None, ge=0)
    citations: list[str] = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)
    needs_human_review: bool
    explanation: str = Field(min_length=1)
    status: Literal["accepted", "rejected"] = "accepted"
    errors: list[PipelineError] = Field(default_factory=list)
    """Structured errors (step + state + message), so a rejection says what was wrong."""
    trace: Trace | None = None
    """Per-step latency and failures of the run that produced this decision."""

    @property
    def error_states(self) -> list[ErrorState]:
        return [error.state for error in self.errors]

    @model_validator(mode="after")
    def _citations_well_formed(self) -> Decision:
        """Format only; existence against the store is citations.py's job (it needs the store)."""
        malformed = [c for c in self.citations if not _CITATION_RE.fullmatch(c)]
        if malformed:
            raise ValueError(f"malformed citation id(s): {malformed}")
        return self

    @model_validator(mode="after")
    def _route_matches_review_flag(self) -> Decision:
        """The flag and the route must never disagree, or a review could be silently skipped."""
        is_automatic = self.route == "automatic"
        if is_automatic == self.needs_human_review:
            raise ValueError(f"route {self.route} requires needs_human_review={not is_automatic}")
        if is_automatic and self.decision == "undetermined":
            raise ValueError("an undetermined decision cannot be routed automatically")
        return self

    @model_validator(mode="after")
    def _covered_has_amount(self) -> Decision:
        if self.decision == "covered" and self.eligible_amount_eur is None:
            raise ValueError("covered decision requires eligible_amount_eur")
        return self

    @model_validator(mode="after")
    def _rejection_is_observable(self) -> Decision:
        """An invalid output must be rejected explicitly and stay observable (README)."""
        if self.status != "rejected":
            return self
        if not self.errors:
            raise ValueError("a rejected decision must carry at least one error state")
        if self.route == "automatic":
            raise ValueError("a rejected decision must be routed to review")
        return self

    @model_validator(mode="after")
    def _trace_matches_claim(self) -> Decision:
        if self.trace is not None and self.trace.claim_id != self.claim_id:
            raise ValueError(
                f"trace belongs to {self.trace.claim_id}, not to decision {self.claim_id}"
            )
        return self

    @model_validator(mode="after")
    def _explanation_not_accusatory(self) -> Decision:
        """Fraud is a risk, never a verdict (clause C-04)."""
        match = ACCUSATORY_RE.search(self.explanation)
        if match:
            raise ValueError(f"accusatory wording not allowed in explanation: {match.group(0)!r}")
        return self
