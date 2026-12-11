# ADR 0006 — Holdout set: hand-written labels, seeded files, honest hard cases

**Status:** accepted (phase 9) · **Code:** `eval/make_holdout.py`, `eval/holdout_labels.py`
· **Data:** `eval/holdout/` · **Tests:** `tests/test_make_holdout.py`

## Context
The rules, weights and thresholds were set on the 4 public cases. EVALUATION.md asks for a
measurement on cases that were not used for tuning, plus robustness to degraded input.

## Decision
- **Labels come from the scenario, never from a run.** Each builder states the expected
  decision, route and clauses from the brief and the contract (C-01..C-05). This is checked
  by `HoldoutLabel` (coherence: automatic ⇔ covered/not_covered; eligible amount ⇔ covered).
  The eligible amount is the C-05 arithmetic: min(estimate, declared) − deductible.
- **`suspicious` is separate from the route.** It marks an injected fraud pattern and is the
  ground truth for fraud precision/recall. A review is not an accusation. A one-day
  estimate-date typo goes to fraud review under C-04 but is labelled not suspicious. A padded
  claim (×1.45) is paid automatically, capped at the estimate, but is labelled suspicious.
- **Labels may disagree with our own thresholds on purpose.** Examples: ×2.5 over-declaration
  is labelled fraud_review (a material contradiction for C-04), while the config puts the
  inconsistent level at ×3. Duplicate estimates and image-only location contradictions are
  labelled fraud_review, but the offline pipeline cannot see them strongly enough. These are
  expected misses, reported in Phase 10, not fixed by tuning.
- **One seed, byte-identical output.** One `random.Random(seed)` is consumed in a fixed
  order. The PDFs come from `eval/synth_pdf.py` and the blurred bitmaps from Pillow, so they
  do not depend on which SVG renderer is installed (cairosvg ignores SVG filters).
  `manifest.json` stores the sha256 of every file; a test regenerates the set and compares.
- **Rule 7 hygiene.** Generated SVGs have no `<title>`/`<desc>`/`<text>`, except one labelled
  metadata trap: an intact car whose desc claims damage.
- **Perturbations** derive from clean cases (`perturbation_of`): drop estimate, drop image,
  corrupt bytes, blur, unsupported extension, backdated estimate, ×3.5 declared amount.
  **Runtime degradations** (`simulation`): YOLO weights missing, LLM invalid JSON, LLM
  unavailable. The expected outcome is the base case's, because the fallback must reach it.
  The LLM layer (Phase 8) does not exist yet, so for now those cases run as offline cases.
- **Layout = the public dataset's** (`claims.json`, `policies.json`, `contracts/`), so the
  existing CLI runs it unchanged. The generator refuses to wipe a folder that has no
  `manifest.json`.

## Consequences
- 60 cases (44 base + 14 file perturbations + 3 runtime degradations): 34 easy,
  17 borderline, 9 hard; 13 suspicious; expected routes
  25 automatic, 23 human_review, 12 fraud_review.
- The holdout is small and synthetic: it tests rule logic and robustness, not real-world
  extraction accuracy or real photos.
- The contract has no general exclusion clause, so every "type not covered" refusal cites
  C-02 (as the arbiter spec does), even for theft on a collision-only policy.

## Addendum (phase 10b, ADR 0008)
The seed-2026 set (`eval/holdout/`, `CLM-HO-*`) is now the **validation** set: the
fraud-review threshold was selected on its sweep, so it is no longer an unbiased estimate.
The final metrics come from a **test** set: seed 2027, `eval/holdout_test/`, `CLM-HT-*`,
estimate references `DEV-HT-*`, generated with `--role test` after the threshold was fixed.
It uses the same scenario builders, so it has the same distribution. The generator's
`--role` only changes the id tag and the README wording. The seed-2026 data is
byte-identical; only its README changed.

