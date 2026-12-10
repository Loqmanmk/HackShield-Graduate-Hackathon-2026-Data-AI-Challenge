# ADR 0001 — EvidenceStore schema and additive extensions

**Status:** accepted (phase 1) · **Code:** `vericlaim/schemas.py` · **Tests:** `tests/test_schemas.py`

## Context
`contracts/evidence-store.schema.json` is the shared interface. Rules: extend only by ADDING
optional fields; the arbiter receives only a validated EvidenceStore.

## Decision
- Pydantic v2 models mirror the contract. A test validates our dump against the JSON contract
  (`EvidenceStore.to_contract_json()` + `jsonschema`), including with extensions present.
- **Additive optional extensions** on each `evidences[]` item (the contract's item schema does
  not forbid extra properties, so these validate unchanged):
  - `extractor`: name of the agent/backend that produced the evidence (attribution).
  - `latency_ms`: extraction time (≥ 0), feeding per-agent latency metrics.
- **Additive optional extensions** (under `fraud`):
  - `risk_level`: `low | medium | high | unknown` (`unknown` = missing evidence, not fraud — C-03).
  - `signal_details`: list of `{signal_id, weight, evidence_ids, reason}`. The contract's
    `signals` stays a list of human-readable strings.
- `None` values are dropped on dump: the contract types `source_ref` as a non-nullable string.
- All models are **frozen Value Objects** (inputs, evidence, store, decision, errors) except the
  append-only `Trace`; unknown fields are rejected everywhere (`extra="forbid"`).
  Each Decision invariant is its own small validator (one rule, one function).
- Enforced by construction:
  - evidence ids match `^ev-[a-z0-9]+(-[a-z0-9]+)*$` (stricter than the contract: no trailing
    or double hyphens), and are unique;
  - fraud signals may only cite existing evidence ids;
  - Decision citations must be well-formed (`ev-…` or `C-NN`); *existence* is checked
    later by `citations.py`, which needs the store;
  - `automatic` ⇔ `needs_human_review=False`; `undetermined` is never automatic;
    `covered` requires `eligible_amount_eur`;
  - a `rejected` decision carries ≥1 `ErrorState` and is routed to review;
  - the explanation must not contain accusatory words (EN/FR: fraudulent, fraudster, liar,
    frauduleux, fraudeur, menteur, escroc). "fraud-risk signals require review" is allowed.
- **Decision output** (not part of the contract; RESULTS_EXPECTATIONS allows documented names):
  `claim_id, decision, route, fraud_score, fraud_risk, fraud_signals, eligible_amount_eur,
  citations, confidence, needs_human_review, explanation, status, errors, trace`.
  - `errors` is a list of structured `PipelineError` (`step`, `state`, `message`, `details`)
    rather than bare `ErrorState` values, so a `citation_invalid` rejection names the bad ids.
    `Decision.error_states` is a derived read-only view for metrics.
  - `trace` (optional) is the run's `Trace`; it must have the same `claim_id` as the decision.
- `Claim` accepts both starter layouts: synthetic (flat amount, path strings) and
  sample-claim (amount under `incident`, embedded `policy.policy_id`, attachment objects).

## Consequences
- Builders must assemble the evidence list first, then construct the store once (immutable).
- The sample-claim embedded policy only provides `policy_id`; its free-text coverage and missing
  dates are not modelled as a `Policy` (intake decides how to resolve it).
