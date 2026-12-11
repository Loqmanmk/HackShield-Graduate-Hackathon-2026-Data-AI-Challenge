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
- Phase 5 (consistency + fraud):
  - `EvidenceView` + `crosschecks.py`: each comparison (amount ratio, estimate date vs incident,
    zone overlap) is computed once; consistency turns it into a status, fraud into a weighted
    signal. Both agree by construction.
  - Consistency: estimate before incident → inconsistent. Amount ratio ≥ 3 → inconsistent,
    ≥ 1.5 → ambiguous. Zones disjoint → ambiguous only, because lexical and vision tags are
    noisy. Nothing comparable → ambiguous, never "consistent by default".
  - Fraud: 7 signals, weights in config, score = clipped sum. Bands 0.30 / 0.60; review
    threshold 0.60 so that one strong signal alone does not trigger fraud review (ADR 0003).
  - **Exposure gate** (team decision): if the incident type is not covered, nothing is
    payable, so risk = low and score = 0, with signals kept as informational. This matches the
    evaluator guide (CLM-SYN-004 = low) without any claim-specific code.
  - duplicate_document: weight 0.15, batch-only registry (sha256 → claims). In the starter
    data the same estimate is attached to 3 claims, so it fires on the normal case too and
    stays low (honest, visible).
  - Signal reasons are factual. An early version appended "This requires review" to every
    reason, which contradicted low-risk and informational signals, so it was removed.
    Review wording belongs to the routed decision.
  - Image zones: the checks already read `ev-img-*` evidences with a `zone_tags` attribute.
    This is the contract the Phase 7 image agent must follow.
- Phase 6 (arbiter, citations, orchestrator, CLI):
  - **Retrieval moved after fraud** and now reads **evidences**, not raw files (this was the
    "partly" in Phase 4): the query uses incident type + description from the form evidences;
    "missing evidence" when no estimate evidence or no `ev-img-*`; "repair amount deductible"
    when an estimate evidence exists. A file that could not be used no longer counts.
  - Phase 5 findings are passed as `extra_terms`: consistency issues (with the `[ev-…]`
    suffix stripped) plus the **ids** of counted fraud signals. Gated (informational) signals
    are skipped. We first passed the signal reasons too, but they repeat the issue texts, and
    the doubled words ("repair estimate") pushed C-01 out of CLM-SYN-001's top 3 (its only
    signal is duplicate_document): recall@3 stayed at 0.88. With ids only it reaches 1.00.
    This choice was made by looking at the 4 dev cases, so it must be re-checked on the holdout.
  - `BaseAgent` became generic (`BaseAgent[Input]`), so the contract step reuses timing and
    error capture with a `RetrievalInput` (evidences + extra terms) instead of a ClaimContext.
  - Image presence: `AttachmentAgent` writes `ev-img-<file>-attachment` (file, sha256,
    `analysed: false`, no zones, SVG text never read) so rule 4 can tell "no image" from
    "image provided" before the Phase 7 vision agent exists (team decision, ADR 0004).
  - Arbiter: 7 rule objects in the CLAUDE.md order. Rule 3 calls `coverage.incident_covered`,
    the same function as the fraud exposure gate. Confidence = lowest confidence among the
    cited evidences. Medium and unknown fraud risk → human review (ADR 0004).
  - Citations: existence (evidence ids in the store, `C-xx` only if `ev-contract-c-xx` is in
    the store) + support (a contract evidence only with its clause id). Invalid → a new
    rejected decision, citations kept as they were.
  - Orchestrator: two passes per batch (extract all, then decide), so the duplicate-document
    registry sees every claim. A failed step is recorded in the Trace and falls back
    (consistency → ambiguous, fraud → unknown, store → contract-only, arbiter → C-03 review).
  - `format_eur` moved to `money.py` so the blind arbiter does not import an agent module.
  - Phase 7 (ADR 0005): image agent on pixels only. SVG title/desc/text are stripped before
    rendering and kept as labelled `source_metadata`. Backends: weak colour heuristic
    (default, offline), YOLO-seg on VehiDE (Colab notebook), VLM in Phase 8; fallback to
    the heuristic is recorded. Location from pixels is a frame position, not a vehicle side,
    so no zone tags offline. The arbiter's confidence basis now uses image *presence*, not
    the weak reading. resvg-py is a core dependency because cairosvg needs a Cairo DLL that
    Windows does not have.
  - Phase 9 (ADR 0006): holdout `eval/holdout/` from `python -m eval.make_holdout --seed 2026`.
    The labels are written per scenario from the brief and the contract, never read from a
    run. Rule: no rule or threshold may be changed to fit the holdout. `suspicious` (injected
    pattern) is kept apart from the expected route, so "reviewed" never means "fraud". Some
    labels disagree with our own thresholds on purpose (×2.5 → fraud_review, duplicate
    estimate → fraud_review) so that Phase 10 measures the gap instead of hiding it.

- Phase 10 (ADR 0007): the evaluation only measures. Thresholds stay as configured, and the
  fraud threshold sweep is informational. Fraud truth = the injected pattern (`suspicious`),
  reported for two flags: score >= 0.60, and route = fraud_review (what the system acts on).
  Extraction truth is copied into the labels from the generator's own specs (generator v2;
  attachment bytes byte-identical to v1, only labels.json/README/manifest changed). The LLM
  simulations are reported `simulation_applied = false` until Phase 8: never counted as
  tested fallbacks.

- Phase 10b (ADR 0008): the fraud-review threshold is now chosen from data. The seed-2026
  holdout became the **validation** set. Rule, fixed before the test set existed: best
  validation F1 among the thresholds that keep every public fraud flag right; ties go to
  the higher threshold. The pure best F1 (0.15) is excluded because CLM-SYN-001 scores
  0.15 and must stay automatic. Result **0.25** (tie with 0.20). `fraud_band_medium`
  moves 0.30 → **0.20**, and a config check now forces medium < threshold. Then a
  **test** set was generated with seed 2027 (`eval/holdout_test/`, `CLM-HT-*`, `--role
  test`). It is never used for any choice; its numbers are the final ones.
## Numbers measured
- Phase 2: document fields extracted exactly on both sample estimate formats (TXT and PDF:
  amount, currency, date, zone, reference — 5/5 each). Latency on the dev cases: form agent
  ~0.1–0.3 ms, document agent ~1.2–1.7 ms per claim (TXT). Test suite: 131 tests, ~3 s.
- Phase 4: retrieval recall on the 4 public cases (`python -m eval.retrieval_eval`):
  recall@1 = 0.62, **recall@3 = 0.88**, recall@5 = 1.00. Misses: CLM-SYN-003 C-04 (fraud
  review) is not in the top 3 — nothing in the form/attachments alone says "contradiction";
  it needs Phase 5 signals as `extra_terms`. Measured on the dev set only (5 clauses: small).
  Test suite: 165 tests, ~2.2 s.
- Phase 5, public cases (Form + Document agents, batch registry):

  | Case | Score | Risk | Consistency | Signals (weight) |
  |---|---|---|---|---|
  | CLM-SYN-001 | 0.15 | low | consistent | duplicate_document (0.15) |
  | CLM-SYN-002 | 0.00 | unknown | ambiguous (nothing comparable) | — |
  | CLM-SYN-003 | 1.00 | high | inconsistent | amount_mismatch (0.35, 5.3x), estimate_before_incident (0.35, 7 d), vague_description (0.15, "alleged"), duplicate_document (0.15) |
  | CLM-SYN-004 | 0.00 (gated) | low | inconsistent | informational: amount_mismatch (0.15, 1.7x), estimate_before_incident (0.35, 10 d), duplicate_document (0.15) |

  All 4 fraud levels match expected-results.json. Test suite: 222 tests, ~2.4 s.
- Phase 6, retrieval (`python -m eval.retrieval_eval`, real pipeline): recall@1 = 0.62,
  **recall@3 = 1.00** (was 0.88), recall@5 = 1.00. Without the Phase 5 findings: 0.62 / 0.88 /
  1.00. CLM-SYN-003 top 3 is now C-05, C-04, C-01 (C-04 was 5th).
- Phase 6, decisions (`python -m vericlaim batch data/synthetic-dataset/claims.json --out results/`):

  | Case | Decision | Route | Fraud (score) | Eligible | Clauses | Confidence | Expected |
  |---|---|---|---|---|---|---|---|
  | CLM-SYN-001 | covered | automatic | low (0.15) | 1550 EUR | C-01, C-05 | 0.95 | ✓ |
  | CLM-SYN-002 | undetermined | human_review | unknown (0.00) | — | C-03 | 1.00 | ✓ |
  | CLM-SYN-003 | undetermined | fraud_review | high (1.00) | — | C-01, C-04 | 0.95 | ✓ |
  | CLM-SYN-004 | not_covered | automatic | low (0.00, gated) | — | C-02 | 1.00 | ✓ |

  Invalid citations: 0/4. Pipeline latency ~2–5 ms per claim (offline, no image model yet).
  Test suite: 309 tests, ~7–8 s.
- Phase 7, calibration on the sample SVGs (text stripped, 1200x700): red-highlight share
  0.021 (left side, damaged) vs 0.000 (front, rear), so the threshold is 0.005. Laplacian
  variance 318–608 when sharp vs 1.6–2.1 after a Gaussian blur of radius 3, so the threshold
  is 15. Decisions on the 4 public cases are unchanged (all ✓, 0 invalid citations). Image
  agent latency ~170–300 ms per claim (resvg render dominates); the rest of the pipeline is
  < 5 ms. Test suite: 352 tests (+1 slow YOLO test), ~20 s.
- Phase 9, holdout composition (seed 2026, 60 cases, ~540 KB): 44 base + 14 file
  perturbations (2 clean bases × 7 operators) + 3 runtime degradations. Difficulty: 34 easy,
  17 borderline, 9 hard. 13 suspicious. Expected routes: 25 automatic, 23 human_review,
  12 fraud_review. Categories: covered 6, policy_dates 5, type_not_covered 4,
  missing_evidence 2, attachment_not_found 1, unreadable_file 1, unsupported_file 2,
  estimate_date 3, amount_mismatch 6, location_mismatch 2, duplicate_document 2,
  weak_signals 4, image_quality 2, image_content 2, unlabelled_estimate 1, perturbation 14,
  runtime_degraded 3. Generator QA (image properties only, no decisions): 3 blurred PNGs
  have sharpness 0.3 and the blank SVG has contrast 0.0, so all 4 fail the quality gate. The
  metadata trap shows no damage; all other car images, including the red car, are read as
  damaged. The pipeline smoke run on the holdout has no crash and 0 invalid citations.
  Accuracy is not looked at before Phase 10. Test suite: 363 tests, ~20 s.

- Phase 10, holdout (60 cases, offline, heuristic image backend; full tables in
  `results/metrics.md`, generated block at the end of this file):
  - Decision accuracy 91.7 %, decision + route 88.3 % (easy 34/34, borderline 16/17,
    hard 3/9). Invalid citations 0/60 (also re-checked with `citations.validate`). Eligible
    amount exact on 18/18 expected-covered cases. Public set: 4/4 on every metric.
  - Routing: automatic P 83 % / R 100 %, human_review P 91 % / R 91 %, fraud_review
    **P 100 % / R 58 %**. The system errs towards paying automatically on the hard
    contradiction cases. It never sends a clean claim to fraud review.
  - The 7 decision/route errors are all labelled hard or borderline, and each has a known
    cause. Duplicate estimate ×2 (HO-033/034): the signal is only 0.15 and the store does
    not treat it as a contradiction. Image-only location contradiction (HO-032): the
    heuristic backend gives no vehicle side. Red car and metadata trap (HO-041/042): the
    image counts as "provided" and an intact photo does not block payment. ×2.5
    over-declaration (HO-028): below the 3.0 "inconsistent" ratio, so it goes to
    human_review, not fraud_review. Description-vs-estimate zone (HO-031): flagged
    ambiguous → human_review, not fraud_review.
  - Fraud flag by score: **recall 0 %**. The holdout scores top out at 0.40, under the 0.60
    threshold: single strong signals weigh 0.35 and rarely combine. The fraud_review routes
    that do happen come from the consistency audit (inconsistent → rule 5). Flag by route:
    P 85.7 % / R 46.2 % / F1 60 %. Its one "false positive" is HO-023: a one-day estimate
    typo, labelled not suspicious but expected in fraud review. The sweep peaks at
    threshold 0.15 (P 69 % / R 85 % / F1 76 %) and has P 89 % / R 62 % at 0.20. These are
    informational only (see Limits).
  - Extraction field accuracy (micro) 98.4 %: amount, date and reference 50/51 (the only
    miss is the unlabelled table estimate HO-043), zone 50/50, image damage 49/50 (the red
    car is read as damaged).
  - Robustness: 60/60 decisions, 0 output schema errors, 0 rejected outputs,
    0 LLM regenerations (no LLM). 5 inputs rejected as `invalid_input` (missing or
    unsupported attachments), 4 `extraction_failed`, 4 `low_quality`. When an image,
    document or model is unavailable (9 + 9 + 3 cases), the expected route is reached in
    100 % of cases. The YOLO-missing-weights simulation really runs and falls back to the
    heuristic with the same decision. The 2 LLM simulations are not applicable yet.
  - Latency per claim: mean ~160–220 ms, p95 ~210–400 ms, varying between runs on the
    same laptop. The image agent is ~90 % of it (SVG render), every other step < 2 ms.
    Failure rate is 0 % for every step (degradations are recorded as errors, not as
    failed steps). Cost: 0 EUR/claim (no API call).
  - Full evaluation run ~25 s. Test suite: 388 tests (+1 slow), ~45 s (the +9 s is the end-to-end
    evaluation test).

- Phase 10b, threshold 0.60 → 0.25 (generated table at the end of this file;
  `results/metrics.md`):

  | | validation @0.60 | validation @0.25 | **test @0.25 (final)** | public |
  |---|---|---|---|---|
  | Decision + route accuracy | 88.3 % | 88.3 % | **90.0 %** | 4/4 |
  | Fraud flag by score P / R / F1 | n/a / 0 / n/a | 88.9 / 61.5 / 72.7 % | **90.0 / 69.2 / 78.3 %** | 4/4 |
  | fraud_review route P / R | 100 / 58.3 % | 88.9 / 66.7 % | **90.0 / 75.0 %** | 1/1 |
  | human_review route P / R | 91.3 / 91.3 % | 95.2 / 87.0 % | **95.2 / 87.0 %** | 1/1 |
  | Invalid citations | 0 | 0 | **0** | 0 |
  | Extraction field accuracy | 98.4 % | 98.4 % | **98.4 %** | n/a |
  | Degraded image / document / model: right route | 100 % | 100 % | **100 %** | n/a |

  - On validation, HO-031 (zone contradiction, 0.25) is now right, and HO-038 (three
    weak signals, 0.40, expected human_review) is now wrong: a right fraud flag, a wrong
    route. Overall accuracy is unchanged; the fraud flag goes from useless to 73 % F1.
  - Test errors (6): HT-028 ×2.5 over-declaration (0.15 → human_review), HT-032
    image-only side contradiction, HT-033 duplicate estimate (0.15), HT-038 (same as
    HO-038), HT-041/042 red car and metadata trap paid automatically. Hard cases: 4/9.
  - The test set beats validation by one case (HT-034), by chance: that duplicate also drew
    an incident 19 days after the policy start (0.15 + 0.15 = 0.30). Same scenarios, same
    failure modes. The difference is noise, not generalisation.
  - Only fraud false positive on both sets: the one-day estimate typo (HO/HT-023, 0.35),
    labelled not suspicious but expected in fraud review.
  - Latency this run: ~63 ms mean / ~80 ms p95 per claim (runs vary 60–220 ms on the
    same laptop; the image render dominates). Full evaluation (3 sets, YOLO simulation
    re-runs) ~20 s. Test suite: 396 tests (+1 slow), ~18 s.
## Errors seen
- Phase 1: the first contract round-trip failed because an optional `source_ref=None` was
  dumped as `null`, which the contract rejects. Fixed with `exclude_none` on the contract dump;
  this is now covered by a test.
- Phase 6: `PipelineError` holds a dict (`details`), so it is not hashable; the first error
  deduplication with `dict.fromkeys` failed and now uses the JSON dump as key.
- Phase 6: mypy flagged lambdas closing over a variable reassigned from `Decision | None`;
  each pipeline stage now has its own name (ruled → draft → checked → final).
- Phase 7: the blind-arbiter import test failed once `config.py` imported `pathlib` for the
  YOLO weights path. The arbiter imports config, so pathlib entered its import closure. The
  setting is now a `str` and is converted to `Path` only in the YOLO factory. The guard
  worked as intended.
- Phase 9: during the session the whole `data/` folder was accidentally moved into
  `contracts/data/` (an Explorer drag-and-drop). It was found before any code was written and
  moved back; git status was clean and all 352 tests passed again.
- Phase 9: an SVG `feGaussianBlur` blurs with resvg (sharpness 0.4) but cairosvg ignores
  filters, so the holdout's blurred images are Pillow PNGs (renderer-independent).

- Phase 10: the first version counted intake `invalid_input` (missing or unsupported files)
  as "schema errors" (5). Those are input rejections, so the metrics now report them apart
  from output schema errors (0).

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
- Fraud weights and thresholds were set on 4 dev cases; the holdout distribution (Phase 10)
  is the real check.
- Zone checks compare lexical tags (description) and estimate tags only until the image agent
  exists. "side" is a broad tag, so it matches many zone descriptions.
- vague_description is a hedge-word list (FR/EN) plus a minimum length: lexical, not semantic.
- Only the first estimate document feeds the cross-checks.
- Until Phase 7, an image counts as "provided" from its presence alone; its content is not
  checked, so a blank or unrelated picture passes rule 4.
- Decision confidence is a minimum over evidence confidences that are partly hand-set
  (form 1.0, labelled document field 0.95); it is not a calibrated probability.
- The 0.7 confidence threshold and "medium risk → review" are reasoned, not measured.
- The letter is a fixed template per outcome (Phase 12 brings the full letter).
- No retries: every step is deterministic for now; retries arrive with the LLM layer.
- The intake step is not in the per-claim Trace (intake runs before the pipeline).
- Heuristic image backend: a colour rule for red-painted damage (the synthetic illustrations).
  It is fooled by red cars, cannot name a damage type, and has confidence 0.35. The trained
  YOLO backend is needed for real photos.
- Image location: the heuristic and YOLO give a frame position, not a vehicle side, so
  image-vs-description and image-vs-estimate zone checks only fire with a backend that knows
  the view (VLM, Phase 8).
- VehiDE mAP is measured on its own val split, not on claim photos. The notebook does not
  apply EXIF orientation to the polygon image sizes (Ultralytics handles the images).
- Holdout (Phase 9): 60 synthetic cases written by the same team that wrote the rules. It is
  independent of tuning, but not of our assumptions: the formats (labelled FR/EN estimates,
  side-view SVGs with red damage) look like the dev set. The real-world error rate will be
  higher. The LLM-simulation cases cannot exercise an LLM until Phase 8 exists.

- Phase 10 (**superseded by Phase 10b / ADR 0008**): the fraud score alone flags nothing on the
  holdout (max 0.40 < 0.60). The sweep
  suggests ~0.15–0.20, but that was measured on the holdout. Changing the threshold from it
  would turn the holdout into a tuning set, so the threshold stays. A move to 0.20–0.35 is
  a candidate decision for the team, and would need a fresh holdout (new seed) to measure it.
- Phase 10: 13 suspicious cases and 12 expected fraud_review cases is small. One case moves
  recall by about 8 points.
- Phase 10: no LLM path was exercised (Phase 8 not built). Regenerations, LLM cost and the
  invalid-JSON fallback are 0 / not applicable, not measured.
- Phase 10: an intact or unrelated photo does not stop an automatic payment (HO-041/042):
  rule 4 checks that an image exists and is usable, not that it shows the declared damage.

- Phase 10b, side effects of threshold 0.25 (accepted, ADR 0008): (1) no corroboration
  needed any more: one strong signal (0.35), a location mismatch alone (0.25), or two weak
  signals (0.15 + 0.10) send a claim to fraud review; (2) the `medium` band [0.20, 0.25)
  cannot be reached with the current weights, so "medium → human review" never fires (kept
  for future weights); (3) more claimants get the "fraud-risk signals require review"
  notice and the review workload grows (the wording stays a risk, never a verdict);
  (4) three weak signals (HO/HT-038) now go to fraud review instead of human review.
- Phase 10b, test-set limits: (1) same scenario builders as validation, a different seed:
  the test set guards against overfitting to drawn values, not against unseen fraud
  patterns, and real-world performance will be lower; (2) 28 image files are
  byte-identical across the two sets (small image space), while claims and estimates
  never overlap (test-checked), so the image results on test are not independent;
  (3) ~13 suspicious cases per set: one case moves recall by about 8 points; (4) 0.20 vs
  0.25 was a tie, settled by the rule and not by evidence.
- Phase 10b: the validation numbers are no longer an unbiased estimate (the threshold was
  selected on them). Quote the test column.
## Phase 13: README, docs, security pass (2026-12-11)
- README rewritten in English: summary, mermaid architecture, install, offline run,
  LLM section (states honestly: not implemented), VehiDE setup, public-case table, test-set
  key metrics, limits, team. Marked placeholders: `TODO(YOLO)` (trained-model metrics),
  `TODO(DEMO)` (Streamlit, branch feature/demo), `TODO(TEAM)`.
- New: `docs/decisions.md` (ADR index + why rules / why BM25 / thresholds table),
  `docs/limits.md` (measured failure cases, not built yet, design and data limits).
  `docs/architecture.md` gained a pipeline overview, step/error table, blind-arbiter and
  offline sections.
- Doc fix: `.env.example` named `FRAUD_REVIEW_THRESHOLD`, but Settings reads the
  `VERICLAIM_` prefix, so that override never applied. It now shows `VERICLAIM_*` names.
- Security pass, working tree + full history of all branches:
  - no API keys or tokens (patterns sk-, sk-ant-, AKIA, ghp_, github_pat_, xox, AIza, hf_,
    private keys, key/secret/token assignments); the notebook reads Colab secrets at runtime
    and is stored with no cell outputs;
  - no `.env`, `kaggle.json`, weights or VehiDE images ever committed; largest blob 83 KB;
  - no emails or phone numbers in file contents (the phone-like hits were latency floats);
    the synthetic data has no name/email/phone fields;
  - **commit metadata** holds two personal/work author email addresses. This can't be fixed
    without rewriting history; it is left to the team (option: a GitHub noreply address
    for future commits);
  - `.gitignore` hardened: `*.pth`, `*.onnx`, `*.safetensors`, `kaggle.json`, `*.pem`.

## Phase 11: Streamlit demo (2026-12-11)
- `app/demo_service.py` (UI-free, 15 tests in `tests/test_demo_service.py`) + `app/streamlit_app.py`
  (layout only). Run: `pip install -e ".[app]"` then `streamlit run app/streamlit_app.py`.
- Tabs: Decision (clickable citations, letter, counterfactuals), Evidence (image as the model saw
  it, SVG text stripped), Fraud risk (waterfall + threshold), Pipeline (per-step latency),
  Perturbation lab, Blind arbiter, Metrics.
- Perturbations re-run the real pipeline on a temporary copy of the claim, batched with the claims
  that share a document hash, so the duplicate signal is kept. Measured: 0.26 s per edit on the
  test holdout; loading the whole 60-case test set once: 5.4 s (cached afterwards).
- Observed on the public cases (offline, heuristic backend):
  - remove estimate: CLM-SYN-001 covered → undetermined / human_review, C-03, risk unknown;
    CLM-SYN-003 fraud_review → human_review (missing evidence is checked before fraud, rule 4 < 5).
  - shift date +1 year: every case → not_covered (C-01).
  - corrupt image: CLM-SYN-001/002/003 → human_review (unreadable evidence, rule 1, comes before
    fraud); CLM-SYN-004 stays not_covered (C-02 exclusion first).
  - invented citation: always rejected (`citation_invalid`, human_review), never repaired.
  - blind proof: same decision on all 4 cases after the copied raw files are deleted.
  - counterfactuals: CLM-SYN-002 and CLM-SYN-003 → covered with a consistent estimate;
    CLM-SYN-004 none (the incident type is excluded); CLM-SYN-001 none (already covered).
- Limit: the image evidence stores only the frame third, so the demo outlines a third, not
  damage boxes.

## Phase 12: decision letter FR/EN (2026-12-11)
- `letter.py`: one template per language (`en`, `fr`) and per outcome: covered (eligible amount
  after deductible), not covered, fraud review (described as "documents do not match each
  other"), missing documents (C-03), other review, rejected (no outcome, no amount, no clauses,
  because its citations failed validation).
- Each cited clause is restated in plain language; C-04 says "a routine check, not an
  accusation". The letter guard is stricter than the decision explanation: the words
  "fraud"/"fraude" are banned in letters, not only accusations.
- Optional rewrite (Phase 8 will plug an LLM in): `LetterRewriter` protocol, `NullRewriter`
  default. A rewrite is kept only if claim id, euro amounts (format-insensitive: "1550 EUR" =
  "1 550,00 €"), clause ids and wording rules are unchanged and it is ≤ 3× longer; a crash
  or a failed check falls back to the template and logs the reason.
- Output: `letter` (first of `letter_languages`, default en) + `letters` {en, fr} in every
  `results/<claim>.json`; demo shows both. Tests: 33 in `tests/test_letter.py` + 3 in
  `tests/test_orchestrator.py` (both languages, unfaithful rewrite discarded, faithful kept).

## Phase 14: report draft + fresh-clone check (2026-12-11)
- `docs/report-draft.md`: all sections of the PROMPTS.md list + answers to the 5 defence
  questions. Placeholders left: team table, demo screenshots, YOLO results.
- Fresh clone of `BRANCH_NeuroLens` from GitHub (commit 168022b) + the uncommitted Phase 11/12
  changes applied, new venv (Python 3.12.6), `pip install -e ".[dev,app]"`, no `.env`.
- **Bug found by the clean copy:** 1 test failed (`test_committed_sample_pdf_matches_its_txt_source`).
  Cause: with `core.autocrlf=true` (Windows), git treated our pure-ASCII generated PDFs as text
  and rewrote `\n` → `\r\n` on checkout. That breaks PDF byte offsets and the holdout
  manifest hashes. 48 tracked PDFs were affected (sample + both holdouts). Our own working
  copy was fine only because the PDFs were written by the generator, never checked out.
  Fix: `.gitattributes` marks `*.pdf` (and image/office/weight formats) as `binary`. The index
  already held the right bytes, so no history change was needed.
- After the fix, in the clean copy: 445 passed, 1 skipped (matplotlib: `eval` extra not
  installed), 30 s; batch on the 4 public cases = expected results, letters en + fr;
  `streamlit run app/streamlit_app.py` starts, health check `ok`, page renders CLM-SYN-001.

## Phase 8: optional LLM layer (2026-12-11)
- `vericlaim/llm/`: `LLMProvider` protocol; `NullProvider` (default, offline); `AnthropicProvider`
  (official SDK adapter, structured outputs `output_config.format`, effort `low`, default model
  `claude-opus-5-5`, set by `LLM_PROVIDER` / `LLM_MODEL` in `.env`); fault-injection providers
  `simulated_invalid_json` / `simulated_unavailable` for the evaluation.
- `complete_structured`: Pydantic validation + optional semantic check; at most 2 regenerations,
  each with the rejection reason in the prompt; an outage is not retried; then the local path.
  `UsageMeter` counts calls, regenerations, fallbacks, tokens; each claim's trace gets its share
  (`llm_calls`, `llm_regenerations`, `llm_fallbacks`, tokens, `llm_cost_eur`).
- Extraction (`agents/llm_extractor.py`): regex first; the LLM is asked only for the fields the
  rules missed. It must return the exact source line and fragment: the line must exist in the
  document, the fragment must be in the line, and our own rule parser must read the value.
  So it cannot invent an amount or a date (tested: an invented "Total TTC: 9800 EUR" line is
  rejected 3 times, then the rule result is kept). LLM-located fields: confidence 0.8, extractor
  `document_agent/llm`.
- Letter: `LLMLetterRewriter`, re-validated by `letter.finalize_letter` (Phase 12).
- Measured (fault injection, offline): the 2 LLM holdout cases now run for real. Test set: 6 LLM
  calls, 4 regenerations, 4 fallbacks, same decisions (decision + route 90.0 %, unchanged),
  0 EUR. Not measured: a real model (no API key in the team environment), so LLM extraction
  accuracy on HT-043 and real token cost are unknown.
- Error seen: the first evaluation priced the fault-injection provider's made-up token counts at
  Claude rates (0.0001 EUR/claim). A simulation calls no paid API, so it now reports 0 tokens.
- Tests: 22 in `tests/test_llm.py` (retry/fallback/regeneration counts, outage, semantic check,
  config retries, cost formula, SDK adapter with a fake client, extraction guard, rule-first,
  broken LLM never changes decisions, API key never shown).

## Phase 7 completed: VehiDE YOLO-seg trained locally (2026-12-11)
- `training/train_vehide_local.py`: local twin of the Colab notebook (same VIA -> YOLO-seg
  conversion, hyper-parameters, `vision_metrics.json` shape). Windows changes: hard links instead
  of symlinks, `if __name__ == "__main__"` guard for dataloader workers, RAM image cache.
- Setup: Quadro RTX 4000 8 GB, PyTorch 2.11 + CUDA 12.8, Ultralytics 8.4.234, Kaggle CLI 2.2.5.
  VehiDE: 13,945 photos; train 11,621 images / 30,046 instances, val 2,324 / 6,035; 7 classes.
  Ultralytics flagged 2 val labels as corrupt and skipped them.
- Training: YOLOv8n-seg, 25 epochs, 640 px, batch 16, seed 42, 87.6 min. Epoch time ~10 min
  while the test suite shared the CPU, ~3.5 min alone (GPU-bound, ~90 % utilisation, 3.5 GB).
  Mask mAP50 per epoch: 0.15 (1), 0.23 (5), 0.32 (10), 0.35 (14), 0.38 (20), still rising.
- **VehiDE val (final, best.pt):** mask P 0.513 / R 0.408 / mAP50 0.396 / mAP50-95 0.215;
  box mAP50 0.436 / mAP50-95 0.269. Best: broken glass 0.706, missing part 0.601; worst: dent
  0.199, scratch 0.214 (mask mAP50). Inference 3.7 ms/image on GPU.
- **Pipeline with `image_backend=yolo`** (`results/yolo/metrics.md`): decisions identical to the
  heuristic (test decision + route 90.0 %, same 6 errors); image-damage reading 3/50 (heuristic
  49/50); extraction micro accuracy 80.2 % (heuristic 98.4 %); image agent 78.5 ms mean on CPU.
  Cause: domain gap. The model, trained on real photos, detects nothing on the synthetic SVG
  drawings (flat car + red patch). Decision: keep `heuristic` as default for the benchmark;
  `yolo` is the backend for real photos. Neither backend fixes HT-041/042: rule 4 checks that a
  usable image exists, not what it shows (a "no damage seen -> review" rule is future work, to be
  measured on real photos first).
- Errors seen: the evaluation report printed "heuristic image backend" even for the YOLO run
  (hard-coded label). The backend and LLM provider now come from the settings, in the metrics
  header and the notes block.

## Phase 14 re-check after Phases 7 and 8 (2026-12-11, 17:10)
- Fresh clone of `BRANCH_NeuroLens` + all uncommitted changes, new venv, `.[dev,app]` only, no
  `.env`, no `models/`, no VehiDE data (repository 4.6 MB): 465 passed, 3 skipped (matplotlib,
  anthropic: optional extras not installed); batch = expected results on the 4 public cases;
  Streamlit starts and renders. The PDF test fails only until `.gitattributes` is committed
  (in the simulation it arrives after checkout); with it, it passes.
- Local, full environment: 468 passed + the slow YOLO test (real weights) passed; ruff, mypy clean.
- `results/plots/vision-sample-predictions.png` is gitignored: real VehiDE photos with a
  readable licence plate. Only aggregate vision plots are committed.

## Submission check against the organizers' email (2026-12-11)
- Required: fork + `BRANCH_<Squad-Name>` branch, README, test results for the supplied synthetic
  cases, **PDF report** with 13 listed sections. Central repo checked: unchanged since our fork
  (3 commits, all in our history). Our repo is a public fork of
  `BendaoudHamza/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge`.
- Added the supplied sample claim result (`results/CLM-DEMO-001.json`: human_review, C-03,
  its policy is not in `policies.json`).
- PDF: `docs/build_report_pdf.py` (markdown-it -> HTML, mermaid.js, headless Edge) builds
  `docs/VeriClaim-report.pdf` from `docs/report-draft.md`, with 4 demo screenshots
  (`docs/img/`) and 5 plots in Appendix B. Re-run it after editing the Markdown.

<!-- phase10-metrics:start (generated by eval/evaluate.py) -->

## Phase 10 metrics (measured, offline, heuristic image backend)

Final numbers = **test** column (seed 2027, never used for any choice). The fraud threshold 0.25 was selected on **validation** (rule's choice 0.25, ADR 0008).

| Metric | validation | test | public |
|---|---|---|---|
| Claims | 60 | 60 | 4 |
| Decision accuracy | 91.7 % | 93.3 % | 100.0 % |
| Decision + route accuracy | 88.3 % | 90.0 % | 100.0 % |
| Route accuracy | 88.3 % | 90.0 % | 100.0 % |
| Human-review rate (expected) | 50.0 % (58.3 %) | 51.7 % (58.3 %) | 50.0 % (50.0 %) |
| Invalid-citation rate | 0.0 % | 0.0 % | 0.0 % |
| Citations support the conclusion | 88.3 % | 90.0 % | 100.0 % |
| Fraud flag by score (P / R / F1) | 88.9 % / 61.5 % / 72.7 % | 90.0 % / 69.2 % / 78.3 % | 100.0 % / 100.0 % / 100.0 % |
| Fraud flag by route (P / R / F1) | 88.9 % / 61.5 % / 72.7 % | 90.0 % / 69.2 % / 78.3 % | 100.0 % / 100.0 % / 100.0 % |
| Eligible amount exact | 100.0 % | 100.0 % | n/a |
| Extraction field accuracy (micro) | 98.4 % | 98.4 % | n/a |
| Output schema errors / LLM regenerations | 0 / 4 | 0 / 4 | 0 / 0 |
| Inputs rejected (invalid_input) | 5 | 5 | 0 |
| Latency per claim mean / p95 | 73.8 / 91.6 ms | 72.7 / 92.2 ms | 98.0 / 139.4 ms |
| Cost per claim | 0.0000 EUR | 0.0000 EUR | 0.0000 EUR |

Decision/route errors: test CLM-HT-028, CLM-HT-032, CLM-HT-033, CLM-HT-038, CLM-HT-041, CLM-HT-042; validation CLM-HO-028, CLM-HO-032, CLM-HO-033, CLM-HO-034, CLM-HO-038, CLM-HO-041, CLM-HO-042. Details, confusion matrices, sweep and examples with reasons: `results/metrics.md`; raw numbers: `results/metrics.json`.

<!-- phase10-metrics:end -->
