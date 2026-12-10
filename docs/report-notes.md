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
- Phase 4 (contract retrieval):
  - Contract parsed into verbatim clauses by `Clause C-xx - Title` headings; strict (duplicate
    id, empty body, no clause → `ContractError`), since a mis-parse would make citations lie.
  - **All clauses are stored as evidences** (`ev-contract-c-01…05`); BM25 only ranks them and
    flags the top-k (`contract_top_k=3`) as `retrieved`. Storing only the top-k could drop a
    clause the arbiter must cite → `citation_invalid` on a correct decision (ADR 0002).
  - Query = incident type + description, `missing evidence review` when the estimate or the
    image is absent, `repair amount deductible` when an estimate is present, plus
    `extra_terms` (hook for Phase 5/6 consistency issues / fraud signals). Generic: no claim ids.
  - Query-term choice compared on the dev cases: a 5-term estimate facet
    (`repair estimate eligible amount deductible`) swamped every query towards C-05; 3 terms
    keep the facet without dominating.
  - BM25 (rank_bm25) chosen over embeddings for the offline path: deterministic, no download,
    explainable per-term scores. Embedding retriever not built (Strategy leaves room).

## Numbers measured
- Phase 2: document fields extracted exactly on both sample estimate formats (TXT and PDF:
  amount, currency, date, zone, reference — 5/5 each). Latency on the dev cases: form agent
  ~0.1–0.3 ms, document agent ~1.2–1.7 ms per claim (TXT). Test suite: 131 tests, ~3 s.
- Phase 4: retrieval recall on the 4 public cases (`python -m eval.retrieval_eval`):
  recall@1 = 0.62, **recall@3 = 0.88**, recall@5 = 1.00. Misses: CLM-SYN-003 C-04 (fraud
  review) is not in the top 3 — nothing in the form/attachments alone says "contradiction";
  it needs Phase 5 signals as `extra_terms`. Measured on the dev set only (5 clauses: small).
  Test suite: 165 tests, ~2.2 s.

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
- BM25 on a 5-clause corpus: IDF is unstable (a term in more than half the clauses gets a
  floor weight) and lexical overlap misleads (C-02 mentions `collision_damage`, so a plain
  collision query can rank it above C-01). Acceptable because retrieval only ranks; the
  arbiter cites by rule from the full clause set.
- Retrieval recall is measured on 4 dev cases only; holdout measurement comes in Phase 10.
