# ADR 0003 — Fraud-risk scoring, review threshold and exposure gate

**Status:** accepted (phase 5); the threshold (0.60) and bands (0.30) are superseded by
[ADR 0008](0008-fraud-threshold-selection.md): 0.25 and 0.20. · **Code:** `vericlaim/fraud.py`, `vericlaim/consistency.py`,
`vericlaim/coverage.py` · **Tests:** `tests/test_fraud.py`, `tests/test_public_cases_fraud.py`

## Context
Fraud is a risk, never a verdict (C-04). Each signal must be explainable and point to the
evidence that triggered it. Missing evidence is not fraud (C-03). The evaluator guide expects
CLM-SYN-004 (mechanical failure, declined on C-02) at **low** risk, although its attached
estimate predates the incident and its declared amount is 1.7x the estimate.

## Decision
- Score = min(1, Σ signal weights); all weights, ratios and day limits live in `config.py`.

  | signal | trigger | weight |
  |---|---|---|
  | amount_mismatch | declared / estimate ≥ 1.5 (mild) · ≥ 3.0 (strong) | 0.15 · 0.35 |
  | estimate_before_incident | estimate date < incident date | 0.35 |
  | damage_location_mismatch | stated or image zones disjoint from estimate zones | 0.25 |
  | vague_description | hedging words, or < 3 words | 0.15 |
  | recent_policy_start | incident < 30 days after policy start | 0.15 |
  | late_declaration | declared > 30 days after the incident | 0.10 |
  | duplicate_document | same estimate sha256 on another claim (batch registry) | 0.15 |

- Bands: low < 0.30 ≤ medium < 0.60 ≤ high. **`fraud_review_threshold = 0.60`**: a single
  strong signal (0.35) is medium, not review. Review needs corroboration (two strong signals,
  or one strong signal plus two mild ones).
- **Exposure gate:** if the declared incident type is definitively not covered by the policy
  (`coverage.incident_covered` is False), nothing can be paid. Then risk = low and score = 0,
  and the signals that fired stay visible, prefixed "Informational (no covered exposure)".
  Unknown coverage (None) is never gated.
- **Unknown:** no usable estimate amount → risk `unknown`. Missing data adds no weight;
  signals that did fire on the available evidence are still listed.
- Signal reasons state facts only. The "fraud-risk signals require review" wording is used
  only by the decision and letter once a claim is actually routed to review.

## Consequences
- + Generic rules reproduce all 4 public fraud levels (low / unknown / high / low) with no
  claim IDs in the code.
- + The gate avoids putting fraud-review language on a claim that is declined on the
  contract anyway. Arbiter rule 3 (not covered) runs before rule 5 (fraud), so the gate
  never hides a payable claim.
- − Weights and the threshold were chosen on 4 dev cases. They are re-checked against the
  holdout score distribution in Phase 10, without tuning on the holdout.
