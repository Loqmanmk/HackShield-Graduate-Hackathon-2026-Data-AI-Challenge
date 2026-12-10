# ADR 0002 — Contract clauses as evidence: store all, rank with BM25

**Status:** accepted (phase 4) · **Code:** `vericlaim/contract.py`, `vericlaim/retrieval.py`,
`vericlaim/agents/contract_agent.py` · **Tests:** `tests/test_contract*.py`, `tests/test_retrieval*.py`

## Context
The arbiter is blind: it sees only the EvidenceStore. Every clause it cites (`C-0x`) must be
verifiable there, or the decision is rejected as `citation_invalid` (rule 2). PROMPTS.md asks
for retrieval (BM25) over the contract clauses and a recall@k measurement.

## Decision
- Each clause becomes one evidence `ev-contract-c-0x` with the verbatim text
  (`source_type="contract"`, confidence 1.0, `source_ref="<file>#clause-c-0x"`).
- **All clauses are emitted**, not just the top-k. BM25 ranks them; attributes record
  `retrieval_rank`, `retrieval_score`, `retrieved` (rank ≤ `contract_top_k`) and the `query`.
- The arbiter (Phase 6) cites clauses by rule, not by retrieval rank.
- Retrieval is a Strategy (`ClauseRetriever`); `BM25Retriever` is the offline default and
  the only importer of `rank_bm25` (Adapter).

## Consequences
- + 0 % invalid clause citations caused by retrieval misses; retrieval stays explainable and
  measurable (recall@k in `results/retrieval.json`).
- − With a large contract, storing every clause would bloat the store; then store top-k plus
  every clause referenced by an arbiter rule. Not needed for a 5-clause contract.
