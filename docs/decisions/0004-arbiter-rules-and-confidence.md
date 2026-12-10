# ADR 0004 — Blind arbiter rules, decision confidence, image presence

**Status:** accepted (phase 6) · **Code:** `vericlaim/arbiter.py`, `vericlaim/citations.py`,
`vericlaim/orchestrator.py`, `vericlaim/agents/attachment_agent.py` · **Tests:**
`tests/test_arbiter.py`, `tests/test_arbiter_blind.py`, `tests/test_citations.py`,
`tests/test_public_cases.py`

## Context
The arbiter must decide from the `EvidenceStore` alone (rule 1), cite only ids that exist
(rule 2), never turn a fraud-risk signal into a verdict (rule 3), and send missing evidence
to human review, not to fraud review (rule 8). CLAUDE.md §4 fixes the rule order. This ADR
records how each rule reads the store, and the choices the order does not settle.

## Decision
Ordered rule objects (`RULES`). The first match wins, and every verdict lists its clause ids
plus the evidence ids it rests on.

| # | rule | applies when | outcome | cites |
|---|---|---|---|---|
| 1 | unreadable_evidence | a `*-unreadable` evidence exists; or an estimate was read but has no EUR total; or the incident date/type, policy dates, coverage or deductible are absent | undetermined · human_review | C-03 + the unusable ids |
| 2 | outside_policy_period | incident date not in [effective_from, effective_to] (inclusive) | not_covered · automatic | C-01 + incident date, policy dates |
| 3 | incident_not_covered | `coverage.incident_covered(...) is False` (same function as the fraud exposure gate) | not_covered · automatic | C-02 + incident type, coverage |
| 4 | missing_required_evidence | no estimate document, or no `ev-img-*` | undetermined · human_review | C-03 + what was provided |
| 5 | fraud_risk_review | score ≥ `fraud_review_threshold` (0.60), or consistency inconsistent | undetermined · fraud_review | C-01, C-04 + signal and issue evidence ids |
| 6 | needs_human_review | a basis evidence has confidence < `arbiter_min_confidence` (0.7); or consistency ambiguous; or risk medium (`fraud_medium_requires_review`); or risk unknown | undetermined · human_review | C-01, C-03 + the evidence ids behind each reason |
| 7 | covered | otherwise | covered · automatic, eligible = max(0, min(estimate, declared) − deductible) | C-01, C-05 + every basis evidence |

- **Confidence** of a decision is the lowest confidence among the evidences it cites
  (clause evidences included). A chain is only as reliable as its weakest link. This makes
  the number explainable: it names the evidence that limits it.
- **Medium risk goes to review.** The bands from ADR 0003 leave 0.30–0.60 between low and
  fraud review. Automatic payment of a medium-risk claim seemed wrong, so rule 6 catches it.
  A config flag can disable this for an experiment.
- **Unknown risk goes to review.** This normally can't reach rule 6, because rules 1 and 4
  catch a missing or unusable estimate first. It is a safety net if the fraud step fails.
- **Image presence.** The vision agent is Phase 7. Until then, `AttachmentAgent` records
  `ev-img-<file>-attachment`: file name, sha256, `analysed: false`, and no zone tags. It
  never reads SVG `<title>`/`<desc>` (rule 7), and there is a test for that. Rule 4 asks
  only that some `ev-img-*` evidence exists. Phase 7 adds the analysed evidences beside it (ADR 0005), and the confidence basis keeps
  only the presence evidences.
- **Unusable vs missing.** An estimate document that was read but yields no EUR amount
  goes to rule 1 (present but unusable), not rule 4 (never provided).
- **Citation validation** (`citations.py`): each `ev-*` id must be in the store. Each
  `C-xx` must have `ev-contract-c-xx` in the store. A contract evidence may be cited only
  together with its clause id. If any check fails, the result is a **new** Decision:
  `rejected`, undetermined, human_review, `citation_invalid`. The bad citations are kept
  as they were, so the rejection stays visible.
- **Degraded store.** If the `EvidenceStore` cannot be built (e.g. duplicate ids from two
  agents), the orchestrator builds one from the contract clauses only. Rule 1 then routes
  to C-03 human review, and the decision carries `invalid_input`.

## Consequences
- The 4 public cases match the ground truth. Each rule has a positive and a negative test,
  and the order is tested where rules compete (not covered beats inconsistent, missing
  evidence beats a high fraud score).
- Blindness is checked statically: arbiter.py's transitive `vericlaim.*` imports stay in an
  allow-list, and nothing calls `open`. It is also checked dynamically: the stores are
  rebuilt after every raw file is deleted, and the decisions are identical.
- The confidence threshold (0.7) and the medium-risk rule were set by reasoning, not by
  measurement. The holdout set (Phase 9/10) is where they get checked.
