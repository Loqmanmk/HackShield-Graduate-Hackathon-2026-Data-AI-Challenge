# Key technical decisions

A one-page summary of why VeriClaim is built the way it is. Each section links to the full
ADR in [docs/decisions/](decisions/), which records the context, the alternatives and the
consequences. Every threshold named here lives in `vericlaim/config.py`, nowhere else.

| ADR | Decision |
|---|---|
| [0001](decisions/0001-evidence-store-extensions.md) | EvidenceStore schema; the starter contract is extended only by adding optional fields |
| [0002](decisions/0002-contract-clauses-as-evidence.md) | Contract clauses stored as evidences; BM25 ranks them |
| [0003](decisions/0003-fraud-scoring-and-exposure-gate.md) | Weighted, explainable fraud signals; exposure gate (threshold superseded by 0008) |
| [0004](decisions/0004-arbiter-rules-and-confidence.md) | Blind rule-table arbiter, weakest-link confidence, citation validation |
| [0005](decisions/0005-image-agent.md) | Image agent: pixels only, pluggable backends, honest about location |
| [0006](decisions/0006-holdout-design.md) | Holdout: hand-written labels, seeded files, hard cases kept |
| [0007](decisions/0007-evaluation-protocol.md) | Evaluation protocol and metric definitions |
| [0008](decisions/0008-fraud-threshold-selection.md) | Fraud threshold chosen on validation, measured on a separate test set |

## 1. Why a rule table for the arbiter, not a model or an LLM

- **Auditable.** The arbiter is 7 small rule objects (`applies` / `result`), evaluated in a
  fixed order; the first match wins. Each branch names its clause and evidence ids, so a reviewer
  can follow any decision back to a line of the contract and a fact in the store.
- **Deterministic.** The same store always gives the same decision. A sampled LLM can't
  promise that. With 4 public cases there is also nothing to train a decision model on.
- **Blind by construction.** The arbiter takes only the `EvidenceStore` and `Settings`.
  `tests/test_arbiter_blind.py` checks its imports and signature. It also re-runs the
  decision after the raw files are deleted.
- **Safe ordering.** Data that can't be used (rule 1) and hard contract exclusions (rules 2–3)
  come before fraud (rule 5). A claim outside the policy dates is `not_covered` whatever its
  fraud score, and **missing evidence is never fraud** (rule 4 → C-03, risk `unknown`).
- **Confidence = weakest cited evidence.** It is explainable because it names the evidence
  that limits it. It is not a calibrated probability (see [limits.md](limits.md)).
  Below `arbiter_min_confidence = 0.7` a claim goes to human review.
- **Citations are validated, never repaired.** `citations.py` rejects any decision that cites
  an id missing from the store and gives it `citation_invalid` → `human_review`. The measured
  invalid-citation rate is 0 %.

Trade-off: rules only know the situations we wrote down. Ambiguous cases go to review, and
there is no learned generalisation. That is the right trade for a decision that pays money.

## 2. Why BM25 for clause retrieval

- The contract has **5 short clauses**. BM25 runs offline, needs no model download, runs in
  under 1 ms, and its scores can be explained as term overlap.
- Retrieval only **ranks**. Every clause is stored as an `ev-contract-c-0x` evidence, so every
  clause stays citable, and the arbiter cites by rule. A retrieval miss can never produce a
  wrong citation.
- Measured on the public cases (`results/retrieval.json`): recall@1 = 0.625, **recall@3 = 1.0**,
  recall@5 = 1.0. The query is built from evidences, consistency issues and fraud signal ids.
  Without those findings, recall@3 is 0.875.
- Known weakness: IDF is unstable on 5 documents, and lexical overlap misleads (C-02 mentions
  `collision_damage`). Embeddings stay possible behind the `ClauseRetriever` Strategy, but
  with 5 clauses they would add a dependency for no measurable gain.

## 3. Thresholds and how they were set

| Setting | Value | How it was set |
|---|---|---|
| `fraud_review_threshold` | **0.25** | Rule fixed in advance (ADR 0008): best F1 on the **validation** holdout (seed 2026) among the thresholds that keep every public fraud flag right; on a tie, the higher one wins. The 0.20 vs 0.25 tie went to 0.25. Measured on the **test** holdout (seed 2027): P 90.0 %, R 69.2 %, F1 78.3 %. |
| `fraud_band_medium` | 0.20 | Must stay below the review threshold (a config validator enforces it). With the current weights the medium band [0.20, 0.25) is empty. |
| Fraud signal weights | 0.10–0.35 | Reasoned (ADR 0003): strong contradictions (estimate before incident, declared ≥ 3× the estimate) 0.35; location mismatch 0.25; context signals (vague wording, recent policy, duplicate) 0.15; late declaration 0.10. Score = min(1, Σ). Not fitted, to avoid overfitting 4 cases. |
| `amount_ratio_mild` / `_strong` | 1.5 / 3.0 | Declared / estimate ratio: ≥ 1.5 makes the sources ambiguous (human review), ≥ 3.0 makes them a contradiction (fraud review). |
| `recent_policy_days` / `late_declaration_days` | 30 / 30 | Common industry heuristics, reasoned, not measured. |
| `arbiter_min_confidence` | 0.7 | Reasoned: below it, the weakest evidence is too uncertain to pay automatically. |
| `fraud_medium_requires_review` | true | A medium risk is never paid automatically. |

The threshold sweep and the score distribution are in [results/metrics.md](../results/metrics.md)
and `results/plots/`. `python -m vericlaim eval` re-applies the selection rule on every run and
reports its choice next to the configured value, so any drift is visible.

## 4. Evaluation protocol

- Two seeded holdouts of 60 cases each (ADR 0006). Their labels are written by hand from the
  scenario, not taken from the pipeline. They include perturbations (estimate removed, date
  shifted, image blurred, corrupt file) and runtime degradations (missing weights).
- **Validation** (seed 2026) was used for the one tuned choice, the fraud threshold.
  **Test** (seed 2027) was generated afterwards and never used for any choice. Its figures
  are the ones reported (ADR 0007, 0008).
- The 4 public cases are a dev set. They must stay right, but they are never the only test.

## 5. Other choices

- **Image agent reads pixels only** (ADR 0005). SVG `<title>`, `<desc>` and `<text>` are
  stripped before rasterising, so the sample's text descriptions can never become a
  "vision" output. The offline heuristic is labelled `weak`. YOLO-seg trained on VehiDE is
  the real backend, and if its weights are missing the agent falls back to the heuristic and
  records why.
- **The heuristic stays the default image backend; YOLO is for real photos.** The VehiDE
  model (mask mAP50 0.396 on real photos) finds no damage on the benchmark's SVG drawings
  (3/50), while decisions are identical with both backends. Reporting the benchmark with YOLO
  would make the image evidence worse without changing any decision.
- **Fraud is a risk, never a verdict.** Signal reasons state facts. Decisions and letters
  use "fraud-risk signals require review" (C-04), and a lexical guard in `schemas.py` /
  `letter.py` rejects accusatory wording. The claimant letter is stricter: it never uses the
  word "fraud"/"fraude" at all and calls C-04 "a routine check, not an accusation".
- **Letter rewrite is validated, not trusted.** An optional rewriter (the LLM) may only
  rephrase: same claim id, same euro amounts, same clause ids, no forbidden word, at most 3×
  longer. Otherwise the template is sent and the reason is logged.
- **Exposure gate** (ADR 0003): when the incident type is definitely not covered, nothing
  can be paid, so the fraud score is 0. The signals stay visible, marked informational.
- **Offline first, LLM optional and untrusted.** No step needs an API key (default
  `LLM_PROVIDER=none`, cost 0 EUR). With a provider, the LLM only (a) locates estimate fields
  the rules missed: it returns the source line and fragment, which must exist in the
  document, and our rule parsers read the value; and (b) rephrases the letter, re-validated.
  At most 2 regenerations with feedback, then the local path; an outage is not retried.
  Default model `claude-opus-5-5` at low effort; the model is one setting (`LLM_MODEL`).
