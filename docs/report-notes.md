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
- Phase 2 (intake + form/document agents):
  - Intake never raises: bad JSON, schema-invalid claim, unknown policy, missing file and
    unsupported extension each become an `invalid_input` PipelineError on the ClaimContext.
  - Attachment kind is decided by **file extension**, not the declared type (the sample
    declares `repair-estimate.txt` as `pdf`); the declared type is kept for traceability.
  - Attachments carry a sha256, ready for the `duplicate_document` fraud signal (the same
    estimate file is attached to CLM-SYN-001, -003 and -004).
  - Agents return `AgentResult` (evidences + errors + latency), not a bare evidence list, so
    partial failures stay visible next to what worked.
  - Document extraction is label-anchored regex (FR/EN), priority-ordered (TTC total beats a
    generic total; "date du devis" beats a bare "date"; incident dates are never taken).
    `amount_eur` is set only when the currency is EUR — no silent conversion.
  - Missing document = no evidence and no agent error (arbiter's C-03 call); unreadable or
    empty document = `extraction_failed` / `low_quality` + a 0.05-confidence
    `ev-pdf-estimate-unreadable` evidence, so "present but unusable" ≠ "never provided".
  - `data/sample-claim/repair-estimate.pdf` is a synthetic PDF produced by our
    dependency-free writer (`eval/synth_pdf.py`), byte-deterministic; a test keeps it in sync
    with the TXT. pdfplumber became a core dependency (PDF is a required input format).

## Numbers measured
- Phase 2: document fields extracted exactly on both sample estimate formats (TXT and PDF:
  amount, currency, date, zone, reference — 5/5 each). Latency on the dev cases: form agent
  ~0.1–0.3 ms, document agent ~1.2–1.7 ms per claim (TXT). Test suite: 131 tests, ~3 s.

## Errors seen
- Phase 1: the first contract round-trip failed because an optional `source_ref=None` was
  dumped as `null`, which the contract rejects. Fixed with `exclude_none` on the contract dump;
  this is now covered by a test.

## Limits
- Citation *existence* is not checked by the schema (format only); citations.py will check it.
- The accusatory-word filter is a lexical safety net, not a semantic check.
- The sample claim's policy `POL-SYN-001` is not in `policies.json` and its embedded policy has
  no dates, so it has no policy evidences (reported as `invalid_input`); nothing is invented.
- Every document attachment is treated as a repair estimate (no document-type classifier yet).
- Regex extraction needs labelled lines; unlabelled or table-layout estimates will come back
  as partial `extraction_failed` until the optional LLM extractor is plugged in.
- No OCR: a scanned PDF without a text layer is `low_quality`.
- Form source_ref for the amount is `/estimated_amount_eur` even for the sample layout, which
  nests it under `incident` (the Claim model normalizes both layouts).
