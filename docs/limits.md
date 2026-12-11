# Limits

What VeriClaim does not do well, or does not do yet. Numbers come from the **test** holdout
(seed 2027, 60 cases, offline, heuristic image backend): see
[results/metrics.md](../results/metrics.md). The detailed running log is in
[report-notes.md](report-notes.md) (section "Limits").

## Measured failure cases (test set)

| Weakness | Evidence | Effect |
|---|---|---|
| Weak vision without YOLO | image_content 0/2 (CLM-HT-041 red intact car, HT-042 intact car whose SVG `<desc>` claims damage) | An intact or unrelated photo does not stop an automatic payment. The heuristic is a colour rule, fooled by red paint. |
| No vehicle side from the image | location_mismatch 1/2 (CLM-HT-032) | Heuristic and YOLO give a position in the frame, not "left door", so image-vs-text location checks rarely fire. A side-aware model (VLM) is needed. |
| Duplicates only within one batch | duplicate_document 1/2 (CLM-HT-033) | A reused estimate is found only if both claims are in the same run. There is no persistent claim history. |
| Amount padding below the trigger | CLM-HT-026 (fraud false negative) | A declared amount under 1.5× the estimate raises no signal. The payout is still capped at the estimate (C-05). |
| Ratio 1.5–3× goes to human review, not fraud review | CLM-HT-028 (2.5×) | Treated as ambiguous rather than contradictory. The route is safe, but it is the wrong review queue. |
| Weak signals add up | CLM-HT-038 (score 0.40) | Hedged wording + new policy + late declaration reach fraud_review, where the label expects human_review. |
| Typo-like date contradiction | CLM-HT-023 (fraud false positive) | An estimate dated 1 day before the incident is sent to fraud review. |
| Hard cases | 4/9 correct (44.4 %) vs easy 34/34, borderline 16/17 | The rules handle the planned situations. Novel combinations fall back to review or slip through. |
| Fraud recall | 69.2 % (9 of 13 suspicious claims flagged) | With ~13 positives, one case moves recall by about 8 points. |

## Not built yet

- **No LLM layer.** `vericlaim/llm/` is an interface stub. LLM extraction, the letter
  rewrite, regeneration counts and LLM cost are not measured; the 2 LLM-failure holdout
  cases cannot be simulated.
- **Trained YOLO model pending** (Colab). Every metric is measured with the heuristic image
  backend. VehiDE mAP will be measured on VehiDE's own val split, not on claim photos.
- **Letter** is a fixed template per outcome (FR/EN Phase 12 is not done).
- **Demo UI** in progress (`app/`, branch `feature/demo`).
- No persistence (Supabase) and no external tracing (Langfuse). The trace is in the JSON
  output only.

## Design limits

- **Extraction is regex-based**: it needs labelled FR/EN lines. Unlabelled or table-layout
  estimates come back partial (`extraction_failed`). There is no OCR, so a scanned PDF
  without a text layer is `low_quality`.
- Every document attachment is treated as a repair estimate (no document classifier), and
  only the first estimate feeds the cross-checks.
- `vague_description` is a hedge-word list (FR/EN) plus a minimum length: lexical, not semantic.
- The accusatory-wording guard is lexical, a safety net and not a semantic check.
- Decision confidence is the minimum of evidence confidences that are partly hand-set
  (form 1.0, labelled document field 0.95). It is not calibrated.
- Fraud weights, the 0.7 confidence threshold and the 30-day limits are reasoned, not fitted.
  Only the review threshold was selected on data (validation set).
- BM25 on 5 clauses: unstable IDF and lexical traps (recall@1 = 0.625). This is harmless
  because the arbiter cites by rule from the full clause set.
- Intake runs before the pipeline, so it is not in the per-claim trace.

## Data limits

- All claims are **synthetic**. Both holdouts were written by the team that wrote the rules,
  so they resemble the dev set: labelled estimates and side-view SVGs with red damage.
  The test set guards against overfitting to drawn values, not against unseen fraud
  patterns. **Real-world performance will be lower.**
- 28 image files are byte-identical across the validation and test sets (a small image
  space), so test-set image results are not independent. Claims and estimates never overlap.
- Small sample: 60 test cases, 13 suspicious, 4 public.
