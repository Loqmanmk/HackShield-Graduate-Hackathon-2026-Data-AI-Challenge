# Report notes (feeds the final PDF report)

## Choices made
- Phase 1: Pydantic v2 schemas mirror the JSON contract, with additive optional extensions
  (`fraud.risk_level`, `fraud.signal_details`). See docs/decisions/0001-evidence-store-extensions.md.
- Invariants enforced by construction: id formats, unique ids, review routing consistency,
  covered ⇒ eligible amount, rejected ⇒ error state + review, no accusatory wording.
- EvidenceStore is immutable (frozen) so nothing downstream of the agents can alter evidence.
- Clean-code pass (CLAUDE.md §5): all models are Value Objects (frozen) except the append-only
  Trace; the Decision invariants are split into one validator per rule; generic names removed.
  The pattern-by-module table lives in docs/architecture.md → Design.
- Evidence gained optional `extractor` + `latency_ms` (attribution and per-agent latency);
  Decision gained `errors: list[PipelineError]` (replacing bare `error_states`) and an optional
  `trace`. Contract compatibility re-verified with jsonschema, extensions included.

## Numbers measured

## Errors seen
- Phase 1: the first contract round-trip failed because an optional `source_ref=None` was
  dumped as `null`, which the contract rejects. Fixed with `exclude_none` on the contract dump;
  this is now covered by a test.

## Limits
- Citation *existence* is not checked by the schema (format only); citations.py will check it.
- The accusatory-word filter is a lexical safety net, not a semantic check.
