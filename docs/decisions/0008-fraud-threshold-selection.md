# ADR 0008: fraud-review threshold chosen on a validation set, measured on a test set

**Status:** accepted (phase 10b). It supersedes the threshold and bands of ADR 0003 and
amends ADR 0006: the seed-2026 holdout is now the validation set.
**Code:** `eval/threshold.py`, `vericlaim/config.py` · **Tests:** `tests/test_eval_threshold.py`,
`tests/test_fraud.py`, `tests/test_arbiter.py`

## Context
ADR 0003 set `fraud_review_threshold = 0.60` from the 4 public cases. The first Phase 10 run
(ADR 0007) showed that no holdout claim reaches 0.60: the scores top out at 0.40. Single
strong signals weigh 0.35 and rarely combine, so the score alone flagged nothing (recall
0 %). Every fraud review came from the consistency audit. The threshold was not grounded
in data.

## Decision
- **Split.** The seed-2026 holdout (`eval/holdout/`, `CLM-HO-*`) becomes the **validation**
  set: the threshold is chosen on it, so it no longer gives an unbiased estimate. A new
  holdout generated with seed 2027 (`eval/holdout_test/`, `CLM-HT-*`) is the **test** set.
  It was generated only after this ADR and the config change were written, and it is never
  used to choose anything. The final metrics are the test-set metrics.
- **Rule, fixed before the test set existed** (`eval/threshold.py`):
  1. Sweep the thresholds 0.00, 0.05, …, 1.00 on the validation scores.
     Positive = `fraud_score >= t`; truth = `suspicious`.
  2. Keep only the thresholds that leave every public case's fraud flag right. This
     constraint excludes 0.00–0.15, because CLM-SYN-001 scores 0.15 (its estimate file is
     reused by other public claims) and must stay `covered / automatic`.
  3. Take the best F1. On a tie, take the higher threshold: it flags fewer claimants,
     which fits "fraud is a risk, never a verdict" (C-04).
- **Result: `fraud_review_threshold = 0.25`.** Validation sweep (Phase 10 run):

  | t | public OK | flagged | precision | recall | F1 |
  |---|---|---|---|---|---|
  | 0.15 (unconstrained best) | ✗ | 16 | 68.8 % | 84.6 % | 75.9 % |
  | 0.20 | ✓ | 9 | 88.9 % | 61.5 % | 72.7 % |
  | **0.25** (tie, higher wins) | ✓ | 9 | 88.9 % | 61.5 % | 72.7 % |
  | 0.30 / 0.35 | ✓ | 8 | 87.5 % | 53.8 % | 66.7 % |
  | 0.60 (old) | ✓ | 0 | n/a | 0 % | n/a |

- **Bands.** The threshold is also the lower edge of the `high` band, so
  `fraud_band_medium` moves from 0.30 to **0.20**. A config check now refuses a medium
  band at or above the threshold.
- `evaluate` re-applies the rule on every run and reports the rule's choice next to the
  configured value, so any drift is visible.

## Side effects (accepted)
- **Corroboration is no longer required.** One strong signal (estimate before incident
  0.35, strong amount mismatch 0.35) or a damage-location mismatch alone (0.25) now sends a
  claim to fraud review. ADR 0003 deliberately required two signals. Two weak signals
  (0.15 + 0.10 = 0.25) are also enough.
- **The `medium` band is unreachable with the current weights.** The weights are 0.10,
  0.15, 0.25 and 0.35, so sums land on 0.10, 0.15, 0.25, …; nothing falls in
  [0.20, 0.25). `fraud_medium_requires_review` therefore never fires. It is kept so a
  future weight change keeps "medium → human review" without a code change.
- **Validation routes change both ways.** HO-031 (zone contradiction, 0.25) now reaches
  the expected fraud_review. HO-038 (three weak signals, 0.40; labelled suspicious, expected
  human_review) now goes to fraud_review: a right fraud flag, a wrong route. HO-023 (one-day
  estimate typo, 0.35, not suspicious) stays a fraud-flag false positive, and its label
  does expect a review.
- **More fraud reviews.** The human-review workload and the number of claimants told
  "fraud-risk signals require review" both go up. Wording rule 3 is unchanged: still a
  risk, never a verdict.
- The public cases are unchanged (4/4): SYN-001 0.15 → low/automatic, SYN-003 1.00 →
  high/fraud_review, SYN-002 unknown, SYN-004 gated.

## Measured after the change (`python -m vericlaim eval`)

| | validation (seed 2026) | **test (seed 2027, final)** | public |
|---|---|---|---|
| Decision + route accuracy | 88.3 % (was 88.3 % at 0.60) | **90.0 %** | 4/4 |
| Fraud flag by score P / R / F1 | 88.9 / 61.5 / 72.7 % (was n/a / 0 / n/a) | **90.0 / 69.2 / 78.3 %** | 4/4 |
| fraud_review route P / R | 88.9 / 66.7 % (was 100 / 58.3 %) | **90.0 / 75.0 %** | 1/1 |
| Invalid citations | 0 | **0** | 0 |

On the test set, the score flag and the route flag agree. The only fraud false positive
is again the one-day estimate typo (HT-023). The false negatives are the same scenario
types as in validation: ×1.45 padding paid automatically, ×2.5 over-declaration, image-only
side contradiction, one duplicate estimate. Test catches one duplicate (HT-034) that
validation missed, and only by chance: its random draw also placed the incident 19 days
after the policy start (0.15 + 0.15 = 0.30). The gain from validation to test (+1 case)
is noise, not a sign of better generalisation.

## Limits
- **The test set has the same distribution as validation.** Seed 2027 runs the same
  scenario builders as seed 2026; only amounts, dates, scenes, image placement and
  references are drawn differently. With fixed weights a scenario mostly fixes its score,
  so the test scores sit on the same values as validation. The test set protects against
  overfitting to particular values, not against fraud patterns the generator does not
  have. Real-world performance is expected to be lower.
- **28 image files are byte-identical between the two sets.** The image space is small:
  3 positions × 3 sizes × 6 body colours, plus fixed blank, blurred, red-car, trap and HEIC
  images. No claim and no estimate file is shared (checked by a test). The threshold
  choice does not depend on images, so nothing leaks into the selection. But the
  image-agent results on test are not independent of validation.
- Small samples: about 13 suspicious cases per set, so one case moves recall by about
  8 points. The choice between 0.20 and 0.25 is a tie, decided by the stated rule, not by
  evidence.
- The selection uses the score flag. The route also depends on the consistency audit
  (inconsistent → fraud review), which this threshold does not control.
