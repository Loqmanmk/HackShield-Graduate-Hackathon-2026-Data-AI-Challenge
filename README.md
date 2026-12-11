# VeriClaim: traceable automobile-claim triage

VeriClaim reads an automobile insurance claim file: the claim form (JSON), damage images, a
repair estimate (TXT/PDF), the policy and the contract clauses. It returns a decision that can
be audited:

- a **decision**: `covered` / `not_covered` / `undetermined`
- a **route**: `automatic` / `human_review` / `fraud_review`
- an explainable **fraud-risk score** with the signals behind it (a risk, never a verdict)
- **citations**: every evidence id and contract clause (`C-01` … `C-05`) used, each checked to exist
- a **confidence**, a per-step **trace** (latency, errors) and a **draft letter** in French and English

The whole pipeline runs **offline, with no API key**. Orchestration is plain Python with fixed
steps. The arbiter is **blind**: it sees only the validated `EvidenceStore`, never the raw files.

> HackShield Graduate Hackathon 2026, Data & AI Challenge. The organizers' starter docs (in
> French) are kept: [BRIEF.md](BRIEF.md), [ARCHITECTURE.md](ARCHITECTURE.md),
> [EVALUATION.md](EVALUATION.md), [RESULTS_EXPECTATIONS.md](RESULTS_EXPECTATIONS.md),
> [EVALUATOR_GUIDE.md](EVALUATOR_GUIDE.md), [SUBMISSION.md](SUBMISSION.md),
> [COLLABORATION.md](COLLABORATION.md), [DATASETS.md](DATASETS.md).

## Architecture

```mermaid
flowchart LR
    subgraph RAW["Raw claim file (paths, bytes)"]
        F[claim form JSON]
        P[policy]
        D[estimate TXT/PDF]
        I[damage images]
        K[contract clauses .md]
    end

    F & P & D & I --> IN[intake<br/>validate + resolve + sha256]
    IN --> FA[form agent]
    IN --> DA[document agent<br/>regex extractor]
    IN --> AA[attachment agent]
    IN --> IA[image agent<br/>pixels only]
    FA & DA & AA & IA --> CO[consistency<br/>cross-modal checks]
    CO --> FR[fraud<br/>weighted signals]
    K --> CA[contract agent<br/>BM25 ranking]
    FR --> CA
    CA --> ES[(EvidenceStore<br/>validated, frozen)]
    FA & DA & AA & IA & CO & FR --> ES

    ES --> AR{{blind arbiter<br/>7 ordered rules}}
    AR --> CV[citations validator]
    CV -->|valid| LE[draft letter]
    CV -->|invalid id| RJ[REJECTED<br/>citation_invalid → human_review]
    LE --> OUT[Decision + Trace + letter<br/>results/CLAIM_ID.json]

    RAW -. no access .-x AR
```

| Step | Module | Produces |
|---|---|---|
| Intake | `vericlaim/intake.py` | validated `Claim` + `Policy`, attachments classified by type, `invalid_input` on bad input (never raises) |
| Form agent | `vericlaim/agents/form_agent.py` | `ev-form-*`, `ev-policy-*` |
| Document agent | `vericlaim/agents/document_agent.py` | `ev-pdf-estimate-amount / -date / -zone / -reference` |
| Image agent | `vericlaim/agents/image_agent.py` | `ev-img-<file>-quality`, `-damage` (from pixels; SVG text is stripped before rendering) |
| Consistency | `vericlaim/consistency.py` | `consistent` / `ambiguous` / `inconsistent` + issues |
| Fraud | `vericlaim/fraud.py` | score in [0, 1], level, signal list (id, weight, evidence ids, reason) |
| Contract agent | `vericlaim/agents/contract_agent.py` | `ev-contract-c-01` … `c-05`, ranked by BM25 |
| Arbiter | `vericlaim/arbiter.py` | `Decision`; reads only the `EvidenceStore` |
| Citations | `vericlaim/citations.py` | rejects any decision that cites an id missing from the store |
| Letter | `vericlaim/letter.py` | FR + EN letter per outcome, cited clauses restated in plain language, never names fraud; an optional rewrite is kept only if amounts, clauses and claim id are unchanged |

Arbiter rules, first match wins. Each branch carries its own citations:

1. Store invalid or required evidence unreadable → `undetermined`, `human_review` (C-03)
2. Incident date outside the policy dates → `not_covered` (C-01)
3. Incident type not covered by the policy → `not_covered` (C-02)
4. Required evidence missing (estimate or image) → `undetermined`, `human_review` (C-03)
5. Fraud score ≥ 0.25 or sources inconsistent → `undetermined`, `fraud_review` (C-01, C-04)
6. Low confidence or ambiguous sources → `human_review`
7. Otherwise → `covered`, `automatic`, eligible = min(estimate, declared) − deductible (C-01, C-05)

The blind-arbiter guarantee is a test, not a promise. `tests/test_arbiter_blind.py` checks the
arbiter's imports and its signature. It also re-runs the decision after the raw files are deleted.

More detail: [docs/architecture.md](docs/architecture.md) (design patterns, evidence ids),
[docs/decisions.md](docs/decisions.md) (why rules, why BM25, thresholds), and
[docs/limits.md](docs/limits.md). The project report (draft): [docs/report-draft.md](docs/report-draft.md).

## Install

Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"            # core + tests/lint (pdfplumber is a core dependency)
pip install -e ".[eval]"           # matplotlib, for the evaluation plots
pip install -e ".[vision]"         # Ultralytics + cairosvg, for the YOLO image backend
pytest -q
```

## Run (offline, no API key)

No `.env` is needed. Every setting has a default in `vericlaim/config.py`. To override one, set
it as `VERICLAIM_<NAME>`, for example `VERICLAIM_IMAGE_BACKEND=yolo`. See [.env.example](.env.example).

```bash
# the 4 public cases -> results/<claim_id>.json + results/example-decision.json + summary table
python -m vericlaim batch data/synthetic-dataset/claims.json --out results/

# one claim
python -m vericlaim run data/synthetic-dataset/claims.json --index 2

# evaluation: validation (seed 2026) + test (seed 2027) + public cases
python -m eval.make_holdout --out eval/holdout --seed 2026
python -m eval.make_holdout --out eval/holdout_test --seed 2027 --role test
python -m vericlaim eval --out results/metrics.json   # also metrics.md, plots/, report notes

# clause-retrieval recall@k
python -m eval.retrieval_eval
```

Policies and the contract are read next to the claims file (`policies.json`, `contracts/*.md`).
Use `--policies` / `--contract` to point elsewhere.

## Run with an LLM

Optional. The default (`LLM_PROVIDER=none`) calls nothing, and every reported number comes
from that offline path. To enable Claude:

```bash
pip install -e ".[llm]"
ant auth login                     # or set ANTHROPIC_API_KEY in .env
# .env: LLM_PROVIDER=anthropic, LLM_MODEL=claude-opus-5-5 (default)
python -m vericlaim batch data/synthetic-dataset/claims.json --out results/
```

The LLM is used for two things only, and never decides anything:

| Use | When | Guard |
|---|---|---|
| Estimate extraction | only for fields the regex rules **missed** (unlabelled tables, odd wording) | the LLM returns the exact source line and fragment; the line must exist in the document and our own rule parser must read the value from the fragment, so it cannot invent an amount or a date. LLM-located fields get confidence 0.8 and extractor `document_agent/llm` |
| Letter rewrite | every letter, if `llm_rewrite_letters` | kept only with the same claim id, amounts, clause ids, no forbidden word (Phase 12 check) |

Every call uses structured outputs and is validated with Pydantic. An invalid answer is
retried at most twice, with the reason; then the local path is used. An outage is not retried.
Each claim's trace records `llm_calls`, `llm_regenerations`, `llm_fallbacks`, tokens and
`llm_cost_eur` (token prices in `config.py`). Design: `vericlaim/llm/` (provider Strategy,
`NullProvider`, Anthropic adapter, structured calls), `vericlaim/agents/llm_extractor.py`.

## Image model: VehiDE

The default `heuristic` image backend runs offline. It is deliberately weak and labelled
`weak` in every evidence it writes. For real photos the image agent uses a YOLO segmentation
model trained on **VehiDE**: about 13,945 images and 32,000+ annotated damage instances,
Apache 2.0 license.
[Kaggle page](https://www.kaggle.com/datasets/hendrichscullen/vehide-dataset-automatic-vehicle-damage-detection),
download steps in [data/vehide/README.md](data/vehide/README.md). Images and weights are never committed.

Two ways to train (same conversion, hyper-parameters and output files):

- **Local GPU** (what we used): `pip install -e ".[vision]"` with a CUDA build of PyTorch, a
  Kaggle token (`KAGGLE_API_TOKEN`), then
  `python -I training/train_vehide_local.py all` (download with the Kaggle CLI first, see
  [data/vehide/README.md](data/vehide/README.md)).
- **Colab**: open [training/vehide_train.ipynb](training/vehide_train.ipynb) (T4 GPU), add the
  Colab secret `KAGGLE_API_TOKEN`, `Run all`.

Both write `models/vehide-best.pt` (gitignored) and `results/vision_metrics.json`. Run the
pipeline with it: `VERICLAIM_IMAGE_BACKEND=yolo`. If the weights are missing, the agent falls
back to the heuristic and records `fallback_reason` in each evidence.

**Trained model** (YOLOv8n-seg, 25 epochs, 640 px, batch 16, seed 42; 87.6 min on a Quadro
RTX 4000, Ultralytics 8.4.234). Measured on VehiDE's own **val** split (2,324 real photos,
6,035 instances, never seen in training):

| VehiDE val | Precision | Recall | mAP50 | mAP50-95 |
|---|---|---|---|---|
| Mask | 0.513 | 0.408 | **0.396** | **0.215** |
| Box | 0.526 | 0.436 | 0.436 | 0.269 |

| Class | Mask mAP50 | Mask mAP50-95 |
|---|---|---|
| broken_glass (`vo_kinh`) | 0.706 | 0.451 |
| missing_part (`mat_bo_phan`) | 0.601 | 0.388 |
| puncture (`thung`) | 0.423 | 0.229 |
| broken_lamp (`be_den`) | 0.378 | 0.177 |
| tear (`rach`) | 0.254 | 0.106 |
| scratch (`tray_son`) | 0.214 | 0.078 |
| dent (`mop_lom`) | 0.199 | 0.077 |

Inference: 3.7 ms per image on the GPU (+3.4 ms pre/post-processing). Plots:
`results/plots/vision-confusion-matrix.png`, `vision-mask-pr-curve.png`. The sample-prediction
image (`vision-sample-predictions.png`) stays local: real photos with visible licence plates.

**On the claim images it does not help, and we kept the heuristic as default.** With
`VERICLAIM_IMAGE_BACKEND=yolo` ([results/yolo/metrics.md](results/yolo/metrics.md)), decisions
are identical (test decision + route 90.0 %, same 6 errors), but image-damage reading drops
from 49/50 to **3/50**: the model finds no damage on the synthetic SVG drawings, which look
nothing like VehiDE photos (domain gap). It is the backend for real photos; the synthetic
benchmark cannot measure it. The weights (7 MB) are not committed; ask the team for
`vehide-best.pt` or retrain with the script above.

Design and limits of the image agent: [ADR 0005](docs/decisions/0005-image-agent.md).

## Results: the 4 public cases

Command: `python -m vericlaim batch data/synthetic-dataset/claims.json --out results/` (offline,
heuristic image backend). All 4 match the expected results.

| Claim | Decision | Route | Fraud risk (score) | Eligible | Clauses cited | Why |
|---|---|---|---|---|---|---|
| CLM-SYN-001 | covered | automatic | low (0.15) | 1550 EUR | C-01, C-05 | Collision within the policy dates; 1850 − 300 deductible |
| CLM-SYN-002 | undetermined | human_review | unknown (0.00) | – | C-03 | No repair estimate: missing evidence, not fraud |
| CLM-SYN-003 | undetermined | fraud_review | high (1.00) | – | C-01, C-04 | Declared 9800 vs estimate 1850; estimate dated before the incident; hedged description |
| CLM-SYN-004 | not_covered | automatic | low (0.00) | – | C-02 | Mechanical failure; the policy covers only third-party liability |

Full output with evidences, trace and letter: [results/example-decision.json](results/example-decision.json)
and `results/CLM-SYN-00*.json`.

**Supplied sample claim** (`data/sample-claim/claim.json`, CLM-DEMO-001):

```bash
python -m vericlaim run data/sample-claim/claim.json --out results/ \
  --contract data/synthetic-dataset/contracts/auto-policy-synthetic.md \
  --policies data/synthetic-dataset/policies.json
```

Result: `undetermined` / `human_review`, citing C-03 ([results/CLM-DEMO-001.json](results/CLM-DEMO-001.json)).
Its policy `POL-SYN-001` is not in the supplied `policies.json`, and the policy embedded in the
claim has no dates, coverage key or deductible, so no rule can confirm coverage. The pipeline
does not guess: it reports `invalid_input` and asks for a human review.

## Key metrics

Measured offline with the heuristic image backend. The **test** set (seed 2027, 60 cases) was
never used for any choice. The fraud threshold 0.25 was selected on the separate validation
set (seed 2026) ([ADR 0008](docs/decisions/0008-fraud-threshold-selection.md)). Full tables,
confusion matrices and examples: [results/metrics.md](results/metrics.md), plots in
[results/plots/](results/plots/).

| Metric | Test (60) | Public (4) |
|---|---|---|
| Decision accuracy | 93.3 % | 100 % |
| Decision + route accuracy | 90.0 % | 100 % |
| Invalid-citation rate | **0.0 %** | **0.0 %** |
| Fraud flag precision / recall / F1 | 90.0 % / 69.2 % / 78.3 % | 100 % / 100 % / 100 % |
| Human-review rate (expected) | 51.7 % (58.3 %) | 50.0 % (50.0 %) |
| Extraction field accuracy (micro) | 98.4 % | n/a |
| Output schema errors / LLM regenerations | 0 / 4 (simulated invalid-JSON LLM) | 0 / 0 |
| Latency per claim, mean / p95 | 62.9 / 78.2 ms | 82.8 / 114.1 ms |
| Cost per claim | 0 EUR (no paid API) | 0 EUR |

Accuracy by difficulty on test: easy 100 % (34), borderline 94.1 % (17), hard 44.4 % (9).
All 21 simulated degradations were routed correctly: 18 missing, corrupt, blurred or
unsupported estimates or images, 1 run with the YOLO weights missing, and the 2 LLM faults
(invalid JSON: retried twice then the template letter is used; LLM unavailable: no retry,
template used). The LLM never changes a decision.

## Demo (Streamlit)

```bash
pip install -e ".[app]"
streamlit run app/streamlit_app.py
```

The demo runs the real offline pipeline. `app/demo_service.py` computes everything the UI shows
(tested in `tests/test_demo_service.py`), and `app/streamlit_app.py` only lays it out. The core
package never imports the UI. Pick a case from the 4 public cases or either holdout set (the
expected decision is shown next to the result), or upload a claim JSON with its attachments.

| Tab | What it shows |
|---|---|
| Decision | decision, route, eligible amount, confidence, ground truth; clickable citations open the evidence or the clause text; draft letter; **"What would change the decision?"** re-runs what-ifs (consistent estimate, declared = estimate amount, date inside the policy) and lists those that change the outcome |
| Evidence | each image **as the model saw it** (SVG text stripped, detected frame third outlined); every evidence card with id, source, confidence, extractor; consistency issues |
| Fraud risk | waterfall of signal weights up to the score, review threshold line, reasons and evidence ids |
| Pipeline | per-step status, latency and error of the fixed pipeline |
| Perturbation lab | remove the estimate, shift the incident date +1 year, corrupt the image, inject an invented citation: before/after table of the decision |
| Blind arbiter | decides from copies of the files, deletes them, re-runs the arbiter on the store alone: same decision |
| Metrics | `results/metrics.md` headline + plots |

Edits always work on a temporary copy; the original files are never touched.

| Scenario | Claim | What to show |
|---|---|---|
| Normal case | CLM-SYN-001 | Covered, automatic, 1850 − 300 = 1550 EUR; click C-05 to see the deductible clause |
| Suspicious case | CLM-SYN-003 | Fraud-risk review; waterfall 0.35 + 0.35 + 0.15 + 0.15 → 1.00 over the 0.25 threshold; what-if "consistent estimate" → covered |
| Degraded case | CLM-SYN-002 | No estimate → human review (C-03), risk `unknown`, not fraud; what-if "consistent estimate" → covered. Or any case + "Corrupt the image" |

## Limits (short)

- Vision: the default heuristic cannot tell an intact red car from a damaged one
  (image_content cases: 0/2 on test). The trained YOLO model (mask mAP50 0.40 on real VehiDE
  photos) finds no damage on the synthetic SVG drawings, so on this benchmark neither backend
  stops an intact photo from being paid. Neither knows the vehicle side, so image-vs-text
  location checks rarely fire.
- Duplicate estimates are detected within one batch only. There is no claim history store.
- Extraction is regex-based (labelled FR/EN lines), with an optional LLM for missing fields
  that was not measured with a real model. There is no OCR.
- All data is synthetic, and the holdout was written by the team that wrote the rules. Expect
  lower real-world performance.
- No LLM layer yet: the letter rewrite hook exists and is validated, but nothing calls an LLM.

Full list with the measured cases: [docs/limits.md](docs/limits.md).

## Repository layout

```text
vericlaim/            core package (intake, agents/, vision/, consistency, fraud, arbiter,
                      citations, letter, orchestrator, cli, config)
eval/                 holdout generator, evaluation runner, metrics, plots
tests/                pytest suite (fast; heavy model tests marked slow)
training/             VehiDE YOLO-seg Colab notebook
results/              public-case outputs, metrics.json/.md, plots
docs/                 architecture, decisions (+ ADRs in docs/decisions/), limits, report notes, report draft
contracts/            EvidenceStore JSON schema (extended additively, ADR 0001)
data/                 synthetic claims, policies, contract; VehiDE download instructions
app/                  Streamlit demo (UI + tested demo service)
```

## Team

Team **NeuroLens** (branch `BRANCH_NeuroLens`).

| Member |
|---|
| Loqman Makouri |
| Rida Darrai |

## Data and security

- All claim data in this repository is **synthetic**. No real personal data is included.
- VehiDE images and model weights are downloaded locally and never committed (`.gitignore`).
- Secrets belong in a local `.env` (gitignored). The pipeline needs none of them.
- Data licenses: VehiDE is Apache 2.0, as stated on its Kaggle page. The synthetic dataset and
  sample claim come from the organizers' starter kit.
