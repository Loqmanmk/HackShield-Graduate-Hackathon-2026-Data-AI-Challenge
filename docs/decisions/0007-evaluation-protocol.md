# ADR 0007: evaluation protocol and metric definitions

**Status:** accepted (phase 10) · **Code:** `eval/evaluate.py`, `eval/runner.py`,
`eval/scoring.py`, `eval/metrics.py`, `eval/examples.py`, `eval/report.py`, `eval/plots.py`
· **Outputs:** `results/metrics.json`, `results/metrics.md`, `results/plots/`
· **Tests:** `tests/test_eval_*.py`, `tests/test_evaluate.py`

## Context
EVALUATION.md asks for measured evidence: decision accuracy, routing quality, fraud
precision/recall, citation validity, extraction quality, robustness, latency and cost. These
are measured on the 60-case holdout (ADR 0006, never used for tuning) and, separately, on
the 4 public dev cases.

## Decision
- **Measure, never tune** (amended by ADR 0008: the fraud threshold is now *selected on the
  validation set* by a fixed rule, and the final numbers come from a separate test set).
  Every threshold comes from `Settings` as configured. The fraud
  threshold sweep and its best-F1 point are reported as *informational*; nothing in
  `config.py` is changed from the holdout. If a threshold needs to change, that is a
  separate, documented decision, and after it the holdout is no longer an independent test.
- **One truth shape.** `eval/truth.py` adapts holdout labels and public expected results to
  one `CaseTruth`. What a set does not state (public: extraction fields, eligible amount) is
  not scored, rather than being counted as a success.
- **Fraud positive.** Truth = `suspicious` (a pattern was injected), not the expected route:
  a review is not an accusation (rule 3). Two flags are reported:
  - by score: `fraud_score >= fraud_review_threshold`;
  - by route: `route == fraud_review`. The arbiter also sends an `inconsistent` file to
    fraud review (rule 5), so the route is the flag the system actually acts on.
- **Invalid citation** is re-checked with `citations.validate(decision, store)` as well as
  read from the `citation_invalid` error state, so a bypass of the validator would still be
  counted.
- **Citation supports the conclusion**: every required clause is cited, and every cited
  clause has its text in the store (`ev-contract-c-xx`).
- **Extraction accuracy** compares the store's evidences with `expected_fields`, which
  `make_holdout` copies from the specs that wrote the files (generator v2, attachment bytes
  unchanged). Amount within 0.01 EUR; date, reference and zone after accent/case
  normalisation. For images: damage seen yes/no per image. An unusable image (blur, blank,
  HEIC) has no damage truth: rejecting it is the expected behaviour.
- **Runtime degradations** go through a registry (`runner.SIMULATIONS`). A degradation the
  code cannot reproduce yet (LLM invalid JSON or unavailable, before Phase 8) runs
  normally and is reported `simulation_applied = false`. It is never counted as a tested
  fallback.
- **Errors.** `input_rejections` (intake `invalid_input`: missing or unsupported file) is
  kept apart from `output_schema_errors` (rejected decisions + evidence-store validation
  failures) and from LLM regenerations.
- **Cost** = LLM calls × price per call / claims. The offline run calls no API, so the cost
  is 0 EUR; local CPU time is reported as latency, not priced.
- **One batch per set**, so the cross-claim duplicate-document check sees every claim. Each
  applicable simulation re-runs the batch with derived Settings and keeps only the
  simulated claims' results.

## Consequences
- The report shows where the system fails and why: concrete examples with the label
  rationale and the pipeline explanation, not only rates.
- Running the full evaluation takes about 25 s (two batches of 60 because of the YOLO
  simulation; the image render dominates).
- The `report-notes.md` block between the `phase10-metrics` markers is generated and
  replaced on each run. Interpretation is written by hand outside it.
