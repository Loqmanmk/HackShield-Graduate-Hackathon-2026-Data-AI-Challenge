# VeriClaim: traceable automobile-claim triage with a blind arbiter

HackShield Graduate Hackathon 2026, Data & AI Challenge (E2). Source code: branch
`BRANCH_NeuroLens` of our fork. Every number below is measured and comes from
[results/metrics.md](../results/metrics.md), [results/retrieval.json](../results/retrieval.json)
or [report-notes.md](report-notes.md). Offline run, heuristic image backend, unless stated.

## 1. Team

| Team name | Member | Email |
|---|---|---|
| NeuroLens | Loqman Makouri | loqmanmakouri66@gmail.com |
| NeuroLens | Rida Darrai | ridadarraiprofessional@gmail.com |

Repository branch: `BRANCH_NeuroLens`.

## 2. Project description

An insurer receives a motor claim file: a claim form (JSON), damage photos, a repair estimate
(TXT or PDF), the policy and the contract clauses. VeriClaim reads the file and returns a
decision that a claims handler or an auditor can check line by line:

- a **coverage decision**: `covered`, `not_covered` or `undetermined`;
- a **route**: `automatic`, `human_review` or `fraud_review`;
- an **explainable fraud-risk score** in [0, 1], with the signals behind it. It is a risk,
  never a verdict: the word "fraudulent" is blocked in every output;
- **citations**: every evidence id and contract clause (`C-01` … `C-05`) the decision rests
  on. Each one is checked to exist; a decision with an invented citation is rejected;
- a **confidence**, a **per-step trace** (latency, errors), and a **draft letter** to the
  claimant in French and English.

Design goals, in order: never pay or refuse on evidence that does not exist; send anything
uncertain to a human; be able to show why. Accuracy comes after these. The whole pipeline
runs offline with no API key, and costs 0 EUR per claim.

## 3. Architecture and workflow

```mermaid
flowchart TB
    RAW[Raw claim file] --> IN[intake<br/>validate + sha256]
    IN --> FA[form agent] & DA[document agent] & AA[attachment agent] & IA[image agent<br/>pixels only]
    FA & DA & AA & IA --> CO[consistency] --> FR[fraud signals] --> CA[contract agent<br/>BM25]
    CA --> ES[(EvidenceStore<br/>validated, frozen)]
    ES --> AR{{blind arbiter<br/>7 ordered rules}} --> CV[citation validator]
    CV -->|valid| LE[letter FR/EN] --> OUT[Decision + trace]
    CV -->|invented id| RJ[rejected → human_review]
    RAW -. no access .-x AR
```

The orchestrator is plain Python with a fixed order. No model decides which control step
runs. A failed step is recorded in the trace and moves the claim towards review; it never
crashes the batch.

| Step | What it does | Key guarantee |
|---|---|---|
| Intake | validates the form, joins the policy, resolves attachments, hashes them | never raises: bad input becomes `invalid_input` |
| Form agent | `ev-form-*`, `ev-policy-*` evidences | values copied, confidence 1.0 |
| Document agent | estimate amount, date, damaged zone, reference (labelled FR/EN regex; pdfplumber for PDF) | unreadable ≠ missing: an unreadable file gives a 0.05-confidence evidence + `extraction_failed` |
| Image agent | rasterises the image and analyses **pixels** | SVG `<title>/<desc>/<text>` are removed before rendering; the text is kept only as labelled `source_metadata` |
| Consistency | amount ratio, estimate date vs incident, zones of description / estimate / image | nothing comparable → `ambiguous`, never consistent by default |
| Fraud | 7 weighted signals, score = min(1, Σ weights) | each signal has an id, weight, evidence ids and a factual reason |
| Contract agent | every clause stored as evidence `ev-contract-c-0x`, ranked by BM25 | retrieval only ranks, so a retrieval miss cannot produce a wrong citation |
| **Arbiter** | 7 rule objects, first match wins (table below) | receives **only** the `EvidenceStore` |
| Citations | every cited id must exist in the store; a clause evidence must be cited with its clause id | invalid → new decision, `status = rejected`, `citation_invalid`, `human_review`; never repaired |
| Letter | FR/EN template per outcome, cited clauses in plain language | never contains "fraud"/"fraude"; an optional rewrite must keep the claim id, amounts and clauses |

Arbiter rules (each branch carries its own citations):

| # | Condition | Decision / route | Cites |
|---|---|---|---|
| 1 | store invalid, or required evidence unreadable | undetermined / human_review | C-03 |
| 2 | incident date outside the policy dates | not_covered / automatic | C-01 |
| 3 | incident type not in the policy coverage | not_covered / automatic | C-02 |
| 4 | required evidence missing (estimate or image) | undetermined / human_review, fraud risk `unknown` | C-03 |
| 5 | fraud score ≥ 0.25, or sources inconsistent | undetermined / fraud_review | C-01, C-04 |
| 6 | confidence < 0.7, ambiguous sources, or medium risk | undetermined / human_review | C-01, C-03 |
| 7 | otherwise | covered / automatic, eligible = min(estimate, declared) − deductible | C-01, C-05 |

**Blind arbiter, proven by tests.** `tests/test_arbiter_blind.py` checks that the arbiter's
modules import nothing that can reach files (`os`, `io`, `pathlib`, `shutil`, …), that
`decide` takes only the store and the settings, and that the decision is identical after the
raw files are deleted. The demo repeats this live on any case (section 8). The import test
caught a real regression once: a `pathlib` import entered the arbiter's import chain through
the config. We fixed it.

**Design patterns** (detail in [architecture.md](architecture.md)): Template Method
(`BaseAgent.run` → `_extract`), Strategy + Adapter (image backends, BM25 retriever, PDF
reader, letter rewriter), Null Object (heuristic backend fallback, `NullRewriter`), Factory +
Registry (agents, image backends, holdout scenarios, demo edits), Specification / Chain of
Responsibility (arbiter rules, fraud signals, consistency checks), Value Objects (all
Pydantic models are frozen, except the append-only trace).

## 4. Datasets and sources

| Data | Use | Source / license |
|---|---|---|
| Sample claim + synthetic dataset (4 claims, policies, 5-clause contract) | dev set, demo | organisers' starter kit |
| `data/sample-claim/repair-estimate.pdf` | PDF path test | generated by our dependency-free PDF writer (`eval/synth_pdf.py`), byte-deterministic |
| Holdout **validation**, seed 2026 (60 claims, `eval/holdout/`) | threshold selection only | generated by `eval/make_holdout.py`; labels hand-written per scenario |
| Holdout **test**, seed 2027 (60 claims, `eval/holdout_test/`) | final numbers, never used for any choice | same generator, `--role test` |
| VehiDE (13,945 photos, 32,000+ damage instances) | training the YOLO-seg damage model (`training/train_vehide_local.py` on our GPU; Colab notebook as alternative) | Kaggle, Apache 2.0 as stated on the page; never committed |

No personal data: every claim is synthetic. VehiDE images and model weights stay out of git
(`.gitignore`). A security pass over the tree and the full git history found no keys, tokens,
`.env` files, weights or personal data in file contents.

## 5. Models, algorithms, technologies

- **Python 3.11+, Pydantic v2** (schemas with invariants built in: an automatic route with a
  review flag, a covered decision without an amount, or accusatory wording cannot be
  constructed), pydantic-settings (every threshold in `config.py`, overridable with
  `VERICLAIM_*`).
- **Extraction:** label-anchored regular expressions (FR/EN), priority-ordered; pdfplumber for
  text PDFs.
- **Vision:** pixel analysis after rasterisation (resvg, so no system Cairo DLL is needed on
  Windows). Backends: `heuristic` (colour rule, offline, labelled `weak`, confidence 0.35),
  `yolo` (YOLOv8n-seg we trained on VehiDE, section 8.7; falls back to the heuristic and records why
  if the weights are missing), `vlm` slot. Quality gate: size, contrast, Laplacian-variance
  blur.
- **Retrieval:** BM25 (rank_bm25) over the clauses. The query is built from evidences,
  consistency issues and fraud signal ids.
- **Fraud:** 7 rule-based signals with fixed weights: `amount_mismatch` (0.35 if declared ≥ 3×
  the estimate, 0.15 from 1.5×), `estimate_before_incident` (0.35), `damage_location_mismatch`
  (0.25), `vague_description` (0.15), `recent_policy_start` (0.15), `duplicate_document`
  (0.15, same estimate hash in the batch), `late_declaration` (0.10). An **exposure gate**
  sets the score to 0 when the incident type is not covered (nothing can be paid); the signals
  stay visible as informational.
- **Decision:** rule table (section 3). Confidence = the lowest confidence among the cited
  evidences, so it names the evidence that limits it.
- **Tooling:** pytest (468 tests + 1 slow YOLO test), ruff, mypy (strict-ish, clean on `vericlaim/`),
  Streamlit + Plotly for the demo, matplotlib for evaluation plots.
- **LLM (optional, off by default):** `LLM_PROVIDER=anthropic` uses Claude through the
  official SDK (structured outputs, low effort, default `claude-opus-5-5`). It does two things
  only: (a) locate estimate fields the regex missed: it must return the exact source line and
  fragment, the line must exist in the document and our own parser reads the value, so it
  cannot invent an amount; (b) rephrase the letter, re-validated by the Phase 12 rules. Every
  answer is validated with Pydantic, retried at most twice with the reason, then the local
  path is used; an outage is not retried. Each claim's trace records LLM calls, regenerations,
  fallbacks, tokens and cost. All reported numbers use `LLM_PROVIDER=none`, except the 2 LLM
  fault cases, which run through fault-injection providers (no network).

## 6. Modifications to the starter project

The starter kit provided the brief and grading docs, `contracts/evidence-store.schema.json`,
the sample claim (3 SVGs, a TXT estimate) and the 4-claim synthetic dataset. We changed:

- **EvidenceStore schema extended only by adding optional fields** (ADR 0001):
  `fraud.risk_level`, `fraud.signal_details`, evidence `extractor` and `latency_ms`, decision
  `errors` and `trace`. The starter's expected store still validates.
- **Attachment type is decided by the file extension, not the declared type.** The sample
  declares `repair-estimate.txt` as `pdf`; the declared type is kept for traceability.
- **Contract clauses are evidences** (`ev-contract-c-01` …) so a clause citation can be
  checked against the store like any other (ADR 0002).
- Added a synthetic PDF estimate, the two 60-case holdouts, the evaluation pipeline, the demo,
  and the FR/EN letter. The starter docs are kept unchanged.
- `.gitignore` hardened (model weight formats, `kaggle.json`, `*.pem`).

## 7. Test cases and experimental protocol

1. **Dev set: the 4 public cases.** They must always match the expected results. They were
   used while writing rules, so they say nothing about generalisation.
2. **Holdouts.** `eval/make_holdout.py` builds 60 claims per seed from a scenario registry:
   44 base scenarios (normal collisions with various amounts and deductibles; policy-date
   edges; excluded types; missing / unreadable / unsupported files; estimate dated before the
   incident; amount ratios on both sides of the triggers; image contradicting the text;
   duplicate estimate; weak signals; blurred and intact images; an unlabelled table
   estimate), 14 **perturbations** of 2 clean claims (estimate removed, date shifted, image
   blurred, bytes corrupted, unsupported format, …) and 3 **runtime degradations** (YOLO
   weights missing, LLM invalid JSON, LLM unavailable). Difficulty: 34 easy, 17 borderline,
   9 hard; 13 suspicious claims. Labels are written by hand from the brief and the contract,
   never copied from a pipeline run. Some labels disagree with our own thresholds on purpose,
   so the metrics show the gap.
3. **One tuned choice, on validation only.** The fraud-review threshold was the one choice
   made from data. The rule was fixed before the test set existed: best validation F1 among
   the thresholds that keep every public fraud flag right; ties go to the higher threshold →
   **0.25** (ADR 0008). The unconstrained best (0.15) was excluded because CLM-SYN-001 scores
   0.15 and must stay automatic.
4. **Test set** (seed 2027) generated afterwards, never used for any choice. **Its numbers
   are the ones reported.** Claims and estimates never overlap between the two sets (checked
   by a test); 28 image files do, so image results on test are not independent.
5. Metrics follow EVALUATION.md (ADR 0007): decision and route accuracy, routing
   precision/recall per route, human-review rate, invalid-citation rate, fraud P/R/F1 with
   confusion matrix, score histogram and threshold sweep, extraction field accuracy, schema
   errors and regenerations, latency mean/p95 per claim and per step, failure rate per step,
   cost, behaviour under degradation.

Command: `python -m vericlaim eval --out results/metrics.json` (~20 s for 3 sets).

## 8. Results

### 8.1 Headline

| Metric | **Test (60, final)** | Validation (60) | Public (4) |
|---|---|---|---|
| Decision accuracy | **93.3 %** | 91.7 % | 100 % |
| Decision + route accuracy | **90.0 %** | 88.3 % | 100 % |
| Invalid-citation rate | **0.0 %** | 0.0 % | 0.0 % |
| Citations support the conclusion | 90.0 % | 88.3 % | 100 % |
| Fraud flag P / R / F1 (score ≥ 0.25) | **90.0 / 69.2 / 78.3 %** | 88.9 / 61.5 / 72.7 % | 100 / 100 / 100 % |
| Human-review rate, got (expected) | 51.7 % (58.3 %) | 50.0 % (58.3 %) | 50.0 % (50.0 %) |
| Eligible amount exact | 100 % | 100 % | n/a |
| Extraction field accuracy (micro) | 98.4 % | 98.4 % | n/a |
| Output schema errors / LLM regenerations | 0 / 4 * | 0 / 4 * | 0 / 0 |
| Latency per claim, mean / p95 | 72.7 / 92.2 ms | 73.8 / 91.6 ms | 98.0 / 139.4 ms |
| Cost per claim | 0 EUR | 0 EUR | 0 EUR |

Validation numbers are biased upward by the threshold choice; quote the test column.
\* The 4 regenerations come from the simulated invalid-JSON LLM case (2 letters x 2 retries);
its letters fall back to the template and the decision is unchanged.

### 8.2 Public cases

| Claim | Decision | Route | Fraud (score) | Eligible | Clauses | Expected |
|---|---|---|---|---|---|---|
| CLM-SYN-001 | covered | automatic | low (0.15) | 1550 EUR (1850 − 300) | C-01, C-05 | ✓ |
| CLM-SYN-002 | undetermined | human_review | unknown (0.00) | – | C-03 | ✓ |
| CLM-SYN-003 | undetermined | fraud_review | high (1.00) | – | C-01, C-04 | ✓ |
| CLM-SYN-004 | not_covered | automatic | low (0.00, gated) | – | C-02 | ✓ |

CLM-SYN-003's score: declared 9800 vs estimate 1850 = 5.3× (0.35) + estimate dated 7 days
before the incident (0.35) + "alleged" (0.15) + estimate file reused in 3 claims (0.15).
CLM-SYN-001 also carries `duplicate_document` (0.15): the starter data attaches the same
estimate to 3 claims. We left it visible; it stays under the threshold.

**Supplied sample claim** (`data/sample-claim/claim.json`, CLM-DEMO-001):

```bash
python -m vericlaim run data/sample-claim/claim.json --out results/ \
  --contract data/synthetic-dataset/contracts/auto-policy-synthetic.md \
  --policies data/synthetic-dataset/policies.json
```

Result: `undetermined` / `human_review`, citing C-03 (`results/CLM-DEMO-001.json`).
Its policy `POL-SYN-001` is not in the supplied `policies.json`, and the policy embedded in the
claim has no dates, coverage key or deductible, so no rule can confirm coverage. The pipeline
does not guess: it reports `invalid_input` and asks for a human review.

### 8.3 Decision accuracy and human review (test)

| expected \ got | automatic | human_review | fraud_review |
|---|---|---|---|
| automatic (25) | **25** | 0 | 0 |
| human_review (23) | 2 | **20** | 1 |
| fraud_review (12) | 2 | 1 | **9** |

| Route | Precision | Recall |
|---|---|---|
| automatic | 86.2 % | 100 % |
| human_review | 95.2 % | 87.0 % |
| fraud_review | 90.0 % | 75.0 % |

By difficulty: easy 34/34 (100 %), borderline 16/17 (94.1 %), hard 4/9 (44.4 %).
**Every clean claim is paid automatically, and no clean claim goes to fraud review.** The
weakness is in the other direction: **4 claims that needed review were paid automatically**
(HT-032, HT-033, HT-041, HT-042; section 8.5). The human-review rate (51.7 %) is below the
expected 58.3 % for the same reason.

**Behaviour when a component is unavailable** (test): all **21 simulated degradations**
reached the expected route. Document missing, corrupt or unsupported: 9/9 → human_review.
Image missing, blurred or unsupported: 9/9 → human_review. YOLO weights missing: 1/1 (falls
back to the heuristic, same decision). LLM returning invalid JSON: 1/1 (3 attempts, then the
template letter; 2 regenerations per letter). LLM unavailable: 1/1 (no retry, template).
Across the test set: 6 LLM calls, 4 regenerations, 4 fallbacks, 0 EUR.

### 8.4 Fraud-risk performance (test, threshold 0.25, 13 suspicious claims)

| | TP | FP | FN | TN | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| score ≥ 0.25 | 9 | 1 | 4 | 46 | 90.0 % | 69.2 % | 78.3 % |
| route = fraud_review | 9 | 1 | 4 | 46 | 90.0 % | 69.2 % | 78.3 % |

Fraud-risk level accuracy where the label fixes it: 100 % (n = 20). Plots:
`results/plots/fraud-score-histogram-test.png`, `fraud-threshold-sweep-validation.png`.

Why 0.25 (validation sweep): 0.20 and 0.25 both give P 88.9 % / R 61.5 % / F1 72.7 %; 0.15
gives the best F1 (75.9 %) but would send the normal public claim to fraud review; 0.30–0.35
drop recall to 53.8 %; ≥ 0.45 flags nothing. Before this choice the threshold was 0.60, set
by reasoning on 4 cases: on the holdout it flagged **nothing** (max score 0.40). That is the
main lesson of the evaluation.

With ~13 positives per set, one claim moves recall by about 8 points.

### 8.5 Examples

**Correct**

| Claim | Situation | Result |
|---|---|---|
| CLM-HT-001 | normal collision | covered, 760 − 300 = 460 EUR (C-01, C-05) |
| CLM-HT-007 | incident on the policy boundary day (2026-02-15) | covered: the boundary is inside the dates (C-01) |
| CLM-HT-012 | mechanical failure | not_covered (C-02) |
| CLM-HT-016 | no estimate | human_review, risk unknown, "missing evidence does not indicate fraud" (C-03) |
| CLM-HT-019 | unreadable estimate | human_review, `ev-pdf-estimate-unreadable` cited (C-03) |

**Errors (6 on test), each with its cause**

| Claim | Expected | Got | Cause |
|---|---|---|---|
| HT-028 | fraud_review | human_review | declared 2.5× the estimate: below the 3× "contradiction" ratio, so only "ambiguous" (score 0.15) |
| HT-032 | fraud_review | **automatic** | the photo shows rear damage, the text says left door: the heuristic gives a frame position, not a vehicle side |
| HT-033 | fraud_review | **automatic** | estimate reused across claims: the signal weighs 0.15 only |
| HT-038 | human_review | fraud_review | three weak signals (hedged wording, 10-day-old policy, 56-day-late declaration) add up to 0.40 |
| HT-041 | human_review | **automatic** | red car, no damage: the colour heuristic reads red paint as damage |
| HT-042 | human_review | **automatic** | intact car whose SVG `<desc>` claims damage: correctly ignored (rule 7), but nothing then blocks payment |

**Fraud false positive (1):** HT-023, estimate dated 1 day before the incident, most
likely a typo (score 0.35). The label still expects review, so the route is right.

**Fraud false negatives (4):** HT-026 (declared just under 1.5×; payout is capped at the
estimate anyway, C-05), HT-028, HT-032, HT-033 (above).

### 8.6 Other measurements

- **Extraction (test):** amount, date, reference 50/51 (98 %; the miss is the unlabelled
  table estimate HT-043), zone 50/50, image damage 49/50 (the red car).
- **Retrieval (public, `results/retrieval.json`):** recall@1 0.625, recall@3 1.0, recall@5 1.0;
  without the consistency and fraud findings in the query, recall@3 is 0.875.
- **Demo checks (public cases):** the blind proof gives the same decision on all 4 cases after
  the copied files are deleted; an injected invented citation is always rejected; removing
  the estimate moves CLM-SYN-001 to human_review (C-03, risk unknown) and CLM-SYN-003 from
  fraud_review to human_review (missing evidence is checked before fraud).

### 8.7 Damage-detection model (Phase 7)

We trained YOLOv8n-seg on VehiDE on our own GPU (Quadro RTX 4000, 25 epochs, 640 px,
batch 16, seed 42, 87.6 min; `training/train_vehide_local.py`). Train: 11,621 photos / 30,046
instances; validation: 2,324 photos / 6,035 instances, never seen in training.

| VehiDE val | Precision | Recall | mAP50 | mAP50-95 |
|---|---|---|---|---|
| Mask | 0.513 | 0.408 | **0.396** | **0.215** |
| Box | 0.526 | 0.436 | 0.436 | 0.269 |

Per class (mask mAP50): broken glass 0.706, missing part 0.601, puncture 0.423, broken lamp
0.378, tear 0.254, scratch 0.214, dent 0.199. Large, high-contrast damage is found well; thin
scratches and shallow dents are hard for a nano model. Inference 3.7 ms per image on GPU.
Plots: `results/plots/vision-confusion-matrix.png`, `vision-mask-pr-curve.png`. The sample-prediction
image (`vision-sample-predictions.png`) stays local: real photos with visible licence plates.

**On the claim images, the trained model does not help.** With `image_backend=yolo`
(`results/yolo/metrics.md`), decisions are identical (test decision + route 90.0 %, same 6
errors), but the image-damage reading falls from 49/50 (heuristic) to 3/50: the model finds no
damage on the synthetic SVG drawings, which look nothing like VehiDE photos. This is a domain
gap, not a pipeline bug, so we kept the heuristic as the benchmark default and report both.
The trained model is the right backend for real photos; the benchmark cannot measure it.

## 9. Processing time, cost, limits and risks

**Time.** Test set mean 72.7 ms, p95 92.2 ms per claim on a laptop CPU. The image agent
(SVG rendering) takes 67.9 ms of it; every other step is under 4 ms on average. With the YOLO
backend the image agent takes 78.5 ms (CPU inference). Runs vary between ~60
and ~220 ms on the same machine. Failure rate per step: 0 % (degradations are recorded as
error states on the claim, not as failed steps). Full evaluation: ~20 s; test suite ~32 s.

**Cost.** 0 EUR per claim in the reported (offline) runs. With `LLM_PROVIDER=anthropic`, each
claim's trace records its tokens and `llm_cost_eur` (prices in `config.py`); not measured with a
real model. Training the vision model cost 87.6 GPU-minutes on our own machine.

**Limits** (full list: [limits.md](limits.md)):

- **Vision on claim photos is not measured.** The heuristic cannot tell an intact red car
  from a damaged one; the trained YOLO model sees no damage on the synthetic drawings; neither
  gives the vehicle side, so image-vs-text location checks rarely fire. Rule 4 checks that a
  usable image exists, not what it shows. *Risk: an unrelated photo does not block an
  automatic payment.*
- **Duplicates only within one batch.** There is no claim-history store.
- **Regex extraction, no OCR, no document classifier.** Unlabelled or scanned estimates fail
  to `extraction_failed` / `low_quality` and go to review (safe, but more workload).
- **Synthetic data written by the team that wrote the rules.** The test set guards against
  overfitting drawn values, not against unseen fraud patterns. Real-world performance will
  be lower.
- **Confidence is not calibrated**: it is the minimum of partly hand-set evidence
  confidences. The 0.7 threshold and the fraud weights are reasoned, not fitted.
- **Threshold 0.25 side effects:** one strong signal alone now triggers fraud review; the
  "medium" band cannot be reached with the current weights; review workload grows.
- **LLM not measured with a real model** (no API key in our environment): its fallback paths
  are tested, its extraction accuracy (e.g. on the unlabelled table estimate HT-043), rewrite
  quality and real cost are not. The wording guard is lexical, not semantic.

## 10. Challenges and future work

**Challenges we hit**

- A threshold set by reasoning on 4 cases (0.60) detected nothing on new data. We moved to a
  validation/test split and a selection rule written before the test set existed.
- cairosvg needs a Cairo DLL that Windows does not have; we switched to resvg. An SVG blur
  filter renders differently in the two libraries, so blurred holdout images are Pillow PNGs.
- The blind-arbiter import test caught `pathlib` entering the arbiter's imports through the
  config. The setting became a string, converted to a path only in the YOLO factory.
- Our first metrics counted rejected *inputs* (missing files) as output schema errors (5);
  they are now reported separately (output schema errors: 0).
- The sample SVGs carry text descriptions of the damage. Reading them would have been easy,
  but it would not be vision. We strip them before rendering and test that.
- Our trained damage model scored 0.40 mask mAP50 on real photos but saw no damage on the
  benchmark's drawings. We report both instead of choosing the backend that looks better.
- The first evaluation with the LLM fault-injection provider priced its made-up token counts
  at Claude rates; a simulated provider calls no paid API, so it now reports 0 tokens.
- A fresh clone on Windows corrupted our generated PDFs (git line-ending conversion); a
  `.gitattributes` marking PDFs binary fixed it.

**Future work, by expected impact**

1. Real claim photos to measure the trained YOLO model end to end, a "no damage seen →
   review" rule once that is measured, and a side-aware model (VLM) → targets 3 of the 4 wrong
   automatic payments (HT-032, HT-041, HT-042).
2. Persistent claim history (hash index) → duplicate estimates across batches (HT-033).
3. Measure the LLM layer with a real model: extraction on messy and table-layout estimates,
   rewrite quality, token cost per claim.
4. Calibrated confidence and fitted fraud weights, once real labelled claims exist.
5. OCR for scanned estimates, a document-type classifier, embeddings retrieval for larger
   contracts.

## Appendix: answers to the defence questions (SUBMISSION.md)

- **Deterministic vs probabilistic:** everything that decides is deterministic (intake,
  extraction rules, consistency, fraud weights, arbiter, citation check, letter). Only
  perception is probabilistic: the image backend and the optional LLM extractor, and their output
  enters the store as an evidence with a confidence.
- **Keeping the arbiter away from raw files:** it receives only the frozen `EvidenceStore`;
  an import test forbids file-system modules in its import chain, and a test deletes the raw
  files and gets the same decision.
- **Detecting an invented citation:** `citations.validate` checks each cited id against the
  store (clauses through `ev-contract-c-0x`); a failure creates a rejected decision with
  `citation_invalid`, routed to human review. Measured rate on all sets: 0 %.
- **Cases that must go to a human:** missing or unusable evidence (C-03), inconsistent sources
  or fraud score ≥ 0.25 (C-04, fraud review), ambiguous sources, low confidence or medium
  risk, and any rejected output.
- **Measured vs not measured:** measured: everything in section 8 on synthetic data.
  Also measured: the trained model on VehiDE val, and the LLM fallback paths (fault injection).
  Not measured: real-claim performance, a real LLM's accuracy and cost, the trained model on
  real claim photos, calibration of the confidence.

## Appendix B: demo and figures

Demo: `streamlit run app/streamlit_app.py` (offline, no API key).

**Figure 1.** Normal claim CLM-SYN-001: covered, paid automatically (1850 − 300 = 1550 EUR);
clicking the citation C-05 shows the deductible clause it points to.

![Decision card CLM-SYN-001](img/demo-decision-CLM-SYN-001.png)

**Figure 2.** Suspicious claim CLM-SYN-003: fraud-risk score as a waterfall of explained
signals (0.35 + 0.35 + 0.15 + 0.15 = 1.00) against the 0.25 review threshold.

![Fraud waterfall CLM-SYN-003](img/demo-fraud-CLM-SYN-003.png)

**Figure 3.** Perturbation lab, degraded case: removing the estimate from CLM-SYN-003 moves it
from fraud review to human review with risk `unknown` (C-03): missing evidence is not fraud.

![Perturbation: estimate removed](img/demo-perturbation-remove-estimate.png)

**Figure 4.** Blind-arbiter proof: the raw files are deleted, the arbiter re-runs on the
EvidenceStore alone, and the decision is identical.

![Blind-arbiter proof](img/demo-blind-arbiter.png)

**Figure 5.** Fraud-score distribution on the test set (threshold 0.25).

![Fraud score histogram, test](../results/plots/fraud-score-histogram-test.png)

**Figure 6.** Threshold sweep on the validation set (precision, recall, F1 by threshold).

![Threshold sweep, validation](../results/plots/fraud-threshold-sweep-validation.png)

**Figure 7.** Route confusion on the test set (rows = expected).

![Route confusion, test](../results/plots/route-confusion-test.png)

**Figure 8.** Trained damage model on VehiDE val: normalised confusion matrix and mask
precision-recall curves.

![VehiDE confusion matrix](../results/plots/vision-confusion-matrix.png)

![VehiDE mask PR curve](../results/plots/vision-mask-pr-curve.png)
