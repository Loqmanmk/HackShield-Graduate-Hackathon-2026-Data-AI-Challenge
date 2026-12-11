# VeriClaim: traceable automobile-claim triage

VeriClaim reads an automobile insurance claim file: the claim form (JSON), damage images, a
repair estimate (TXT/PDF), the policy and the contract clauses. It returns a decision that can
be audited:

- a **decision**: `covered` / `not_covered` / `undetermined`
- a **route**: `automatic` / `human_review` / `fraud_review`
- an explainable **fraud-risk score** with the signals behind it (a risk, never a verdict)
- **citations**: every evidence id and contract clause (`C-01` … `C-05`) used, each checked to exist
- a **confidence**, a per-step **trace** (latency, errors) and a **draft letter**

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
| Letter | `vericlaim/letter.py` | template letter, accusatory-wording guard |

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
[docs/limits.md](docs/limits.md).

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

**Not available yet.** `vericlaim/llm/` holds only the `LLMProvider` interface stubs. No LLM is
called anywhere, and every number below comes from the offline path. When the LLM layer lands,
it will be optional and sit behind that interface. Its outputs will be parsed with Pydantic,
retried at most twice, and replaced by the local path on failure.

## Image model: VehiDE

The default `heuristic` image backend runs offline. It is deliberately weak and labelled
`weak` in every evidence it writes. For real photos the image agent uses a YOLO segmentation
model trained on **VehiDE**: about 13,945 images and 32,000+ annotated damage instances,
Apache 2.0 license.
[Kaggle page](https://www.kaggle.com/datasets/hendrichscullen/vehide-dataset-automatic-vehicle-damage-detection),
download steps in [data/vehide/README.md](data/vehide/README.md). Images and weights are never committed.

1. Open [training/vehide_train.ipynb](training/vehide_train.ipynb) in Google Colab (T4 GPU).
   Add the Colab secret `KAGGLE_API_TOKEN`, or `KAGGLE_USERNAME` + `KAGGLE_KEY`, and enable
   notebook access. Then use `Run all`: about 2–2.5 h for 40 epochs.
2. Put `vehide-best.pt` in `models/` (gitignored) and `vision_metrics.json` in `results/`.
3. `pip install -e ".[vision]"`, then run with `VERICLAIM_IMAGE_BACKEND=yolo`.
   If the weights are missing, the agent falls back to the heuristic and records
   `fallback_reason` in each evidence.

<!-- TODO(YOLO): fill in when Colab training finishes ─────────────────────────── -->
> **🚧 PLACEHOLDER: trained YOLO model results (training in progress on Colab)**
>
> | Metric (VehiDE val split) | Value |
> |---|---|
> | mAP50 (mask) | _TBD_ |
> | mAP50-95 (mask) | _TBD_ |
> | Per-class mAP50 | _TBD (see `results/vision_metrics.json`)_ |
> | Epochs / image size / base model | _TBD_ |
> | Inference latency per image (CPU) | _TBD_ |
>
> - Weights: `models/vehide-best.pt`, _where to download them: TBD_
> - Pipeline metrics with `VERICLAIM_IMAGE_BACKEND=yolo`: _TBD (re-run `python -m vericlaim eval`)_
<!-- /TODO(YOLO) ─────────────────────────────────────────────────────────────── -->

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
| Output schema errors / LLM regenerations | 0 / 0 | 0 / 0 |
| Latency per claim, mean / p95 | 62.9 / 78.2 ms | 82.8 / 114.1 ms |
| Cost per claim | 0 EUR (no paid API) | 0 EUR |

Accuracy by difficulty on test: easy 100 % (34), borderline 94.1 % (17), hard 44.4 % (9).
All 19 simulated degradations were routed correctly: 18 missing, corrupt, blurred or
unsupported estimates or images, plus 1 run with the YOLO weights missing. The 2 LLM-failure
cases (invalid JSON, LLM unavailable) cannot be simulated until the LLM layer exists.

## Demo (Streamlit)

<!-- TODO(DEMO): fill in when feature/demo is merged ──────────────────────────── -->
> **🚧 PLACEHOLDER: Streamlit demo (in progress on branch `feature/demo`, `app/`)**
>
> ```bash
> pip install -e ".[app]"
> streamlit run app/streamlit_app.py
> ```
>
> | Scenario | Claim | What to show |
> |---|---|---|
> | Normal case | _TBD_ | _TBD_ |
> | Suspicious case | _TBD_ | _TBD_ |
> | Degraded case | _TBD_ | _TBD_ |
>
> _Screenshots: TBD (`docs/img/…`)_
<!-- /TODO(DEMO) ─────────────────────────────────────────────────────────────── -->

## Limits (short)

- The vision is weak without YOLO. The heuristic cannot tell an intact car from a damaged one
  reliably (image_content cases: 0/2 on test). It also knows no vehicle side, so image-vs-text
  location checks rarely fire.
- Duplicate estimates are detected within one batch only. There is no claim history store.
- Extraction is regex-based (labelled FR/EN lines). There is no OCR and no LLM extractor yet.
- All data is synthetic, and the holdout was written by the team that wrote the rules. Expect
  lower real-world performance.
- No LLM layer yet, and the letter is a fixed template per outcome.

Full list with the measured cases: [docs/limits.md](docs/limits.md).

## Repository layout

```text
vericlaim/            core package (intake, agents/, vision/, consistency, fraud, arbiter,
                      citations, letter, orchestrator, cli, config)
eval/                 holdout generator, evaluation runner, metrics, plots
tests/                pytest suite (fast; heavy model tests marked slow)
training/             VehiDE YOLO-seg Colab notebook
results/              public-case outputs, metrics.json/.md, plots
docs/                 architecture, decisions (+ ADRs in docs/decisions/), limits, report notes
contracts/            EvidenceStore JSON schema (extended additively, ADR 0001)
data/                 synthetic claims, policies, contract; VehiDE download instructions
app/                  Streamlit demo (in progress)
```

## Team

<!-- TODO(TEAM): fill in -->
| Name | Role | GitHub |
|---|---|---|
| _TBD_ | _TBD_ | _TBD_ |
| _TBD_ | _TBD_ | _TBD_ |
| _TBD_ | _TBD_ | _TBD_ |

## Data and security

- All claim data in this repository is **synthetic**. No real personal data is included.
- VehiDE images and model weights are downloaded locally and never committed (`.gitignore`).
- Secrets belong in a local `.env` (gitignored). The pipeline needs none of them.
- Data licenses: VehiDE is Apache 2.0, as stated on its Kaggle page. The synthetic dataset and
  sample claim come from the organizers' starter kit.
