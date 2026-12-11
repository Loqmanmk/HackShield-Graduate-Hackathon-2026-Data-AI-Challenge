# VeriClaim architecture

This file records what is **implemented** and the design choices behind it. The target
architecture from the organizers is in [ARCHITECTURE.md](../ARCHITECTURE.md). Why each choice was
made: [decisions.md](decisions.md). What it cannot do: [limits.md](limits.md).

## Pipeline overview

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

`orchestrator.Pipeline` runs these steps in a fixed order. No LLM ever chooses which step runs.

| # | Step | Input | Output | Error states it can raise |
|---|---|---|---|---|
| 0 | `intake` | claims file, policies, attachment paths | `ClaimContext` (claim + policy + classified attachments + sha256) | `invalid_input` (bad JSON, missing policy, file not found, unsupported type) |
| 1 | extraction agents (`form`, `document`, `attachment`, `image`) | `ClaimContext` | evidences (`ev-form-*`, `ev-policy-*`, `ev-pdf-*`, `ev-img-*`) | `extraction_failed`, `low_quality` (each agent catches its own exceptions) |
| 2 | `consistency` | evidences | status + issues | none: nothing comparable means `ambiguous` |
| 3 | `fraud` | evidences + consistency | score, level, signals | none: no estimate means risk `unknown` |
| 4 | `contract_agent` | evidences + issues + signal ids (`RetrievalInput`) | `ev-contract-c-01…05`, BM25-ranked | none |
| 5 | `EvidenceStore` | everything above | validated, frozen store (referential integrity) | `invalid_input` |
| 6 | `arbiter` | **store + settings only** | `Decision` | `needs_human_review` |
| 7 | `citations` | decision + store | accepted, or a new rejected decision | `citation_invalid` → human_review |
| 8 | `letter` | decision | one letter per `letter_languages` (en, fr), wording-checked; optional rewrite re-validated | none (`LetterError` on forbidden wording; an unfaithful rewrite falls back to the template) |

Each step is timed into the `Trace` (`latency_ms`, errors). A failed step pushes the claim
towards human review instead of crashing the batch.

### Blind-arbiter guarantee
`arbiter.decide(store, settings)` receives no paths and imports no loader.
`tests/test_arbiter_blind.py` proves this four ways: the allowed-imports graph, no file-access
calls in the arbiter's modules, the `decide` signature, and the same decision after the raw
attachment files are deleted.

### Offline and degraded behaviour
- No `.env` and no API key are needed. All defaults live in `config.py` (env prefix
  `VERICLAIM_`). Cost per claim: 0 EUR.
- `VERICLAIM_IMAGE_BACKEND=yolo` without weights falls back to the heuristic and records
  `fallback_reason` in each image evidence.
- Missing evidence → rule 4 (C-03, risk `unknown`), never fraud. Unusable evidence → rule 1.
  All 19 simulated degradations on the test set were routed correctly (`results/metrics.md`).

## Status
| Module | State |
|---|---|
| `errors.py` | done — `ErrorState` StrEnum (5 states) |
| `schemas.py` | done — inputs, EvidenceStore, Decision, Trace (ADR 0001) |
| `config.py` | done — `Settings` (pydantic-settings, `VERICLAIM_` env prefix): extensions, extraction agents, confidences, `contract_top_k`, coverage map, fraud weights/bands/threshold, amount ratios, arbiter confidence threshold + medium-risk review flag |
| `intake.py` | done — both claim layouts, policy join, attachment resolution + sha256, kind by extension; never raises (`invalid_input`) |
| `agents/base.py` | done — generic `Agent[Input]` protocol, `BaseAgent[Input]` template method, `AgentResult` (evidences + errors + latency) |
| `agents/form_agent.py` | done — `ev-form-*` and `ev-policy-*` evidences |
| `documents.py` | done — TXT (UTF-8 / cp1252) and PDF (pdfplumber adapter) text reading |
| `agents/document_agent.py` | done — regex extractor: amount, currency, estimate date, zone (+ tags), reference |
| `zones.py` | done — shared FR/EN damage-zone vocabulary |
| `contract.py` | done — Markdown contract → verbatim `Clause` value objects; strict parsing (`ContractError`) |
| `retrieval.py` | done — `ClauseRetriever` protocol, `BM25Retriever` (rank_bm25 adapter), `tokenize` |
| `agents/attachment_agent.py` | done — `ev-img-<file>-attachment` presence evidences (file + sha256, `analysed: false`, no zones; ADR 0004) |
| `agents/image_agent.py` | done — per image: `-quality` + `-damage` from pixels, or `-unreadable` + `low_quality`; backend injected (ADR 0005) |
| `vision/raster.py` | done — bitmap/SVG → RGB; SVG `<title>/<desc>/<text>` stripped before rendering (rule 7); cairosvg or resvg adapters |
| `vision/quality.py` | done — size, contrast, Laplacian-variance blur gate (numpy only) |
| `vision/backends.py` | done — `ImageBackend` protocol; `heuristic` (weak, offline), `yolo` (Ultralytics adapter), `vlm` slot (Phase 8); fallback to heuristic, recorded |
| `training/vehide_train.ipynb` | done — Colab: Kaggle download (secrets), VIA → YOLO-seg, train, per-class mAP, confusion matrix, export `best.pt` + `vision_metrics.json` |
| `agents/contract_agent.py` | done — every clause as `ev-contract-c-xx`, ranked by BM25 on a query built from **evidences** + consistency issues + fraud signal ids (`RetrievalInput`); top-k flagged `retrieved` (ADR 0002) |
| `evidence_view.py` | done — `EvidenceView`: typed `Fact(value, evidence_id)` getters; the one place that knows which evidence holds which fact |
| `crosschecks.py` | done — pure comparisons (amount ratio, estimate-vs-incident gap, zone overlap) shared by consistency and fraud |
| `coverage.py` | done — `incident_covered()` True/False/None from the config map (fraud gate + arbiter rule 3) |
| `consistency.py` | done — 4 checks (estimate date, amounts, zones vs estimate, image vs description), worst status wins, nothing comparable → ambiguous |
| `fraud.py` | done — 7 signal rules, clipped weighted score, exposure gate, `unknown` without estimate, batch duplicate registry (ADR 0003) |
| `money.py` | done — `format_eur`, shared by agents, arbiter, letter |
| `arbiter.py` | done — BLIND: 7 ordered rule objects over the `EvidenceStore`, confidence = weakest cited evidence (ADR 0004) |
| `citations.py` | done — existence + support checks; invalid → new rejected decision, `citation_invalid`, human_review |
| `orchestrator.py` | done — `Pipeline`: agents → consistency → fraud → retrieval → store → arbiter → citations → letter; per-step `Trace`; degraded paths; agent registry |
| `letter.py` | done — FR/EN `LetterTemplate` per outcome (covered, not covered, fraud review, missing documents, review, rejected); each cited clause restated in plain language; stricter guard than the explanation (no 'fraud'/'fraude' word at all); `LetterRewriter` hook + `NullRewriter`; `validate_rewrite` keeps a rewrite only with the same claim id, amounts and clause ids |
| `cli.py` | done — `run` / `batch` → `results/<claim_id>.json`, `example-decision.json`, summary table |
| `eval/retrieval_eval.py` | done — recall@1/3/5 of `required_citations`, on the real pipeline, with and without Phase 5 findings → `results/retrieval.json` |
| `eval/synth_pdf.py` | done — deterministic dependency-free text-PDF writer for fixtures/holdout |
| `eval/make_holdout.py` | done — seeded holdout generator: 60 cases (scenario registry + perturbation operators), hand-written labels, manifest hashes (ADR 0006) |
| `eval/holdout_labels.py` | done — `HoldoutLabel` schema (+ `ExpectedFields` extraction truth, generator v2) + `load_labels` |
| `eval/evaluate.py` | done — Phase 10 entry point (`python -m eval.evaluate` / `python -m vericlaim eval`): holdout + public metrics → `results/metrics.json`, `metrics.md`, `plots/`, report-notes block (ADR 0007) |
| `eval/threshold.py` | done — fraud-threshold selection rule (best validation F1 keeping the public flags right, ties → higher), re-applied on each run (ADR 0008) |
| `eval/holdout/`, `eval/holdout_test/` | validation set (seed 2026, `CLM-HO-*`) and test set (seed 2027, `CLM-HT-*`, never used for any choice) |
| `eval/truth.py`, `eval/runner.py` | done — one `CaseTruth` for both sets (adapter); runs a set as one batch, re-runs it for each applicable runtime simulation (`SIMULATIONS` registry) |
| `eval/metrics.py`, `eval/scoring.py` | done — pure maths (accuracy, confusion, P/R/F1, sweep, p95); one scoring function per metric section |
| `eval/examples.py`, `eval/report.py`, `eval/plots.py` | done — examples with reasons; markdown tables; matplotlib PNGs (optional `eval` extra, Agg) |
| `llm/provider.py` | done — `LLMProvider` protocol, `NullProvider` (offline default), `AnthropicProvider` (SDK adapter, structured outputs, low effort), fault-injection `InvalidJsonProvider` / `UnavailableProvider`, `PROVIDERS` registry; an unbuildable provider falls back to `NullProvider` |
| `llm/structured.py` | done — `complete_structured`: Pydantic parse + optional semantic check, max `llm_max_retries` (2) regenerations with feedback, outage not retried; `UsageMeter` (calls, regenerations, fallbacks, tokens, cost) |
| `agents/llm_extractor.py` | done — `RuleFirstExtractor` (regex, then LLM for missing fields only), `LLMEstimateExtractor` (LLM locates line + fragment; values re-parsed by `FIELD_PARSERS`) |
| `llm/letter_rewriter.py` | done — `LLMLetterRewriter` (template returned unchanged on failure; `letter.finalize_letter` re-validates) |
| `app/demo_service.py` | done — UI-free facade over the pipeline: case catalogue + ground truth, perturbations and counterfactual what-ifs as `ClaimEdit` strategies (temporary copies only), blind-arbiter proof, invented-citation injection, fraud waterfall data, model-view image |
| `app/streamlit_app.py` | done — Streamlit layout only (7 tabs); imports `app.demo_service`, never decides anything |
| others | stubs |

### Evidence ids produced so far
| Agent | ids |
|---|---|
| form_agent | `ev-form-incident-date`, `ev-form-incident-type`, `ev-form-incident-description`, `ev-form-declared-amount`, `ev-form-declaration-delay`, `ev-policy-dates`, `ev-policy-coverage`, `ev-policy-deductible` (absent optional fields → no evidence) |
| document_agent | `ev-pdf-estimate-document`, `-amount`, `-date`, `-zone`, `-reference`; `ev-pdf-estimate-unreadable` (confidence 0.05) when the file cannot be used; a 2nd document uses `ev-pdf-estimate-2-…` |
| attachment_agent | `ev-img-<file-slug>-attachment` per usable image (`-2`, `-3` for repeated names) |
| image_agent | `ev-img-<file-slug>-quality` (size, contrast, sharpness, renderer, labelled `source_metadata`), `ev-img-<file-slug>-damage` (`damage_present`, `damage_types`, `severity`, `frame_region`, `backend`, `weak`, `fallback_reason`; `zone_tags` only from a backend that knows the vehicle side), or `ev-img-<file-slug>-unreadable` (confidence 0.05) |
| contract_agent | `ev-contract-c-01` … `ev-contract-c-05` (one per clause, always all; attributes: `clause_id`, `title`, `text`, `retrieval_rank`, `retrieval_score`, `retrieved`, `query`) |

## Design
Patterns are used only where they make the code clearer. Planned entries are marked *(planned)*.

| Pattern | Where | Why |
|---|---|---|
| **Value Object** | `schemas.py`: `Claim`, `Policy`, `Evidence`, `EvidenceStore`, `Decision`, … (`frozen=True`) | Nothing downstream can alter what an earlier step produced; the arbiter sees exactly what agents wrote; rejection derives a new `Decision` instead of mutating. `Trace` is the one deliberate exception (append-only log built by the orchestrator). |
| **Invariants by construction** (one validator per rule) | `Decision` validators, `EvidenceStore._referential_integrity` | An invalid decision (automatic + review flag, covered without amount, accusatory wording, rejected without error state) cannot exist, so no later module has to re-check it. |
| **Template Method** | `agents/base.py` `BaseAgent[Input].run()` → `_extract()` | Timing, attribution (`extractor`, `latency_ms`) and error capture written once; an agent exception becomes `extraction_failed`, never a crash. Generic over the input, so extraction agents (`ClaimContext`) and the contract agent (`RetrievalInput`, evidences only) share it. |
| **Strategy + Decorator** | `document_agent.EstimateExtractor`: `RegexEstimateExtractor`, wrapped by `llm_extractor.RuleFirstExtractor` (LLM fills gaps only); `documents.SuffixDocumentReader` (reader per extension) | Swap the extraction method without touching the agent. |
| **Adapter** | `documents.PdfplumberReader` | pdfplumber imported in one place, lazily; all its failures become `DocumentReadError`. |
| **Strategy + Adapter** | `retrieval.ClauseRetriever` → `BM25Retriever` (only module importing `rank_bm25`) | Retrieval method swappable (embeddings later) without touching the contract agent. |
| **Strategy + Adapter** | `vision.backends.ImageBackend` (`HeuristicBackend`, `YoloBackend` over Ultralytics), `vision.raster.SvgRenderer` (cairosvg / resvg); `llm.provider.AnthropicProvider` (only module importing `anthropic`) | Swap models without touching the agent; Ultralytics, cairosvg and resvg are imported only inside their adapter. |
| **Null Object** | `HeuristicBackend` as the fallback of every image backend; `llm.provider.NullProvider` (offline LLM) | Offline mode without `if backend is None`; the fallback is recorded on each prediction. |
| **Factory + Registry** | `orchestrator.EXTRACTION_AGENTS` + `Settings.extraction_agents`, `build_default_pipeline`; `vision.backends.IMAGE_BACKENDS` + `build_backend` (providers: planned) | Open/Closed: the image agent was a registry entry, not an orchestrator edit; a new image backend is one more entry. |
| **Specification / Rule objects** | `consistency.py` checks, `fraud.py` signal rules (`SIGNAL_RULES`, `DEFAULT_CHECKS`) | Each check/signal is a small class tested alone; adding one is a registry entry (Open/Closed). |
| **Specification + Chain of Responsibility** | `arbiter.RULES` (`applies` / `result`) | Each rule is a small, independently tested class; ordered list, first match wins; each verdict carries its own citations. |
| **Adapter** (evaluation) | `eval/truth.py` (`from_label`, `from_public` → `CaseTruth`), `eval/plots.py` (only module importing matplotlib) | One scoring path for two ground-truth formats; plots are optional and skipped without matplotlib. |
| **Registry** (evaluation) | `eval/runner.SIMULATIONS` | A runtime degradation is one entry (Settings override); one not reproducible yet maps to None and is reported, not faked. |
| **Facade + Strategy/Registry** (demo) | `app/demo_service.DemoService`; `ClaimEdit` in `PERTURBATIONS` / `COUNTERFACTUALS` | The UI calls a few methods and never touches intake or temp files; a new perturbation or what-if is one registry entry. Keeps the UI testable without Streamlit. |
| **Strategy + Null Object** (letter) | `letter.LetterRewriter` injected into `Pipeline`, `NullRewriter` by default; templates as data (`TEMPLATES[language]`) | A rewrite model can be plugged in without touching the templates; its output is untrusted and re-validated, so a bad rewrite can only cost style, never a fact. A new language is one more template. |
| **Pipeline** | `orchestrator.Pipeline` | Deterministic fixed steps; each step timed into the `Trace`; a failed step degrades the claim towards review instead of crashing the batch. Retries exist only around LLM answers (`llm/structured.py`), never around control steps. |
