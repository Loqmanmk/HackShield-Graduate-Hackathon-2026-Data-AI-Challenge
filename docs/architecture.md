# VeriClaim architecture

Target layout and rule order: see CLAUDE.md §4 and ARCHITECTURE.md. This file records what is
**implemented** and the design choices behind it.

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
| `agents/contract_agent.py` | done — every clause as `ev-contract-c-xx`, ranked by BM25 on a query built from **evidences** + consistency issues + fraud signal ids (`RetrievalInput`); top-k flagged `retrieved` (ADR 0002) |
| `evidence_view.py` | done — `EvidenceView`: typed `Fact(value, evidence_id)` getters; the one place that knows which evidence holds which fact |
| `crosschecks.py` | done — pure comparisons (amount ratio, estimate-vs-incident gap, zone overlap) shared by consistency and fraud |
| `coverage.py` | done — `incident_covered()` True/False/None from the config map (fraud gate + arbiter rule 3) |
| `consistency.py` | done — 3 checks (estimate date, amounts, zones), worst status wins, nothing comparable → ambiguous |
| `fraud.py` | done — 7 signal rules, clipped weighted score, exposure gate, `unknown` without estimate, batch duplicate registry (ADR 0003) |
| `money.py` | done — `format_eur`, shared by agents, arbiter, letter |
| `arbiter.py` | done — BLIND: 7 ordered rule objects over the `EvidenceStore`, confidence = weakest cited evidence (ADR 0004) |
| `citations.py` | done — existence + support checks; invalid → new rejected decision, `citation_invalid`, human_review |
| `orchestrator.py` | done — `Pipeline`: agents → consistency → fraud → retrieval → store → arbiter → citations → letter; per-step `Trace`; degraded paths; agent registry |
| `letter.py` | started — deterministic template per outcome, accusatory-wording guard (full letter: Phase 12) |
| `cli.py` | done — `run` / `batch` → `results/<claim_id>.json`, `example-decision.json`, summary table |
| `eval/retrieval_eval.py` | done — recall@1/3/5 of `required_citations`, on the real pipeline, with and without Phase 5 findings → `results/retrieval.json` |
| `eval/synth_pdf.py` | done — deterministic dependency-free text-PDF writer for fixtures/holdout |
| others | stubs |

### Evidence ids produced so far
| Agent | ids |
|---|---|
| form_agent | `ev-form-incident-date`, `ev-form-incident-type`, `ev-form-incident-description`, `ev-form-declared-amount`, `ev-form-declaration-delay`, `ev-policy-dates`, `ev-policy-coverage`, `ev-policy-deductible` (absent optional fields → no evidence) |
| document_agent | `ev-pdf-estimate-document`, `-amount`, `-date`, `-zone`, `-reference`; `ev-pdf-estimate-unreadable` (confidence 0.05) when the file cannot be used; a 2nd document uses `ev-pdf-estimate-2-…` |
| attachment_agent | `ev-img-<file-slug>-attachment` per usable image (`-2`, `-3` for repeated names) |
| contract_agent | `ev-contract-c-01` … `ev-contract-c-05` (one per clause, always all; attributes: `clause_id`, `title`, `text`, `retrieval_rank`, `retrieval_score`, `retrieved`, `query`) |

## Design
Patterns are used only where they make the code clearer. Planned entries are marked *(planned)*.

| Pattern | Where | Why |
|---|---|---|
| **Value Object** | `schemas.py`: `Claim`, `Policy`, `Evidence`, `EvidenceStore`, `Decision`, … (`frozen=True`) | Nothing downstream can alter what an earlier step produced; the arbiter sees exactly what agents wrote; rejection derives a new `Decision` instead of mutating. `Trace` is the one deliberate exception (append-only log built by the orchestrator). |
| **Invariants by construction** (one validator per rule) | `Decision` validators, `EvidenceStore._referential_integrity` | An invalid decision (automatic + review flag, covered without amount, accusatory wording, rejected without error state) cannot exist, so no later module has to re-check it. |
| **Template Method** | `agents/base.py` `BaseAgent[Input].run()` → `_extract()` | Timing, attribution (`extractor`, `latency_ms`) and error capture written once; an agent exception becomes `extraction_failed`, never a crash. Generic over the input, so extraction agents (`ClaimContext`) and the contract agent (`RetrievalInput`, evidences only) share it. |
| **Strategy** | `document_agent.EstimateExtractor` (`RegexEstimateExtractor` now, LLM later); `documents.SuffixDocumentReader` (reader per extension) | Swap the extraction method without touching the agent. |
| **Adapter** | `documents.PdfplumberReader` | pdfplumber imported in one place, lazily; all its failures become `DocumentReadError`. |
| **Strategy + Adapter** | `retrieval.ClauseRetriever` → `BM25Retriever` (only module importing `rank_bm25`) | Retrieval method swappable (embeddings later) without touching the contract agent. |
| **Strategy + Adapter** *(planned)* | image backends, LLM providers | Swap models without touching callers; external SDKs never imported outside their adapter. |
| **Null Object** *(planned)* | `NullProvider`, heuristic image backend | Offline mode without `if provider is None`. |
| **Factory + Registry** | `orchestrator.EXTRACTION_AGENTS` + `Settings.extraction_agents`, `build_default_pipeline` (backends / providers: planned) | Open/Closed: the Phase 7 image agent is a registry entry, not an orchestrator edit. |
| **Specification / Rule objects** | `consistency.py` checks, `fraud.py` signal rules (`SIGNAL_RULES`, `DEFAULT_CHECKS`) | Each check/signal is a small class tested alone; adding one is a registry entry (Open/Closed). |
| **Specification + Chain of Responsibility** | `arbiter.RULES` (`applies` / `result`) | Each rule is a small, independently tested class; ordered list, first match wins; each verdict carries its own citations. |
| **Pipeline** | `orchestrator.Pipeline` | Deterministic fixed steps; each step timed into the `Trace`; a failed step degrades the claim towards review instead of crashing the batch. Retries come with the LLM layer. |
