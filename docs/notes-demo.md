# VeriClaim demo notes

## Running the demo

From the repository root, run:

```powershell
streamlit run app/streamlit_app.py
```

The sidebar selects one of four public examples, the 60-claim validation holdout,
the 60-claim held-out test set, or an uploaded claim. The case-review tab shows
the decision, routing, fraud signals, pipeline timeline, citations, evidence,
image previews, and a concise counterfactual. The other tabs provide controlled
input perturbations and the saved evaluation metrics and plots.

The decision card includes a draft letter in English or French. Letters use
deterministic templates with plain-language explanations for cited contract
clauses; no LLM rewrite is enabled.

## Input handling and display limits

- Uploaded claims, optional policies, and attachments are processed from a
  temporary directory. Attachment paths are reduced to safe filenames; uploads
  are limited to 25 MB per file and 50 MB total for attachments.
- Perturbations operate on temporary input copies and leave the original claim
  files unchanged.
- The blind-arbiter control replays the arbiter with common file-reading APIs
  blocked and compares the decision, route, citations, and eligible amount. It
  does not delete or modify source files.
- The image view draws detection boxes only when evidence includes actual box
  coordinates. Current evidence may include damage labels without coordinates,
  in which case the UI says that no boxes were inferred.

## Recorded evaluation snapshot

The current held-out test metrics in `results/metrics.json` cover 60 claims:

- Decision accuracy: 93.3%
- Route accuracy: 90.0%
- Citation support rate: 90.0%
- Invalid citation rate: 0.0%
- Human-review rate: 51.7%
- Fraud-review threshold: 25.0%

These are the saved project evaluation results, not a new evaluation performed
by the demo.

## Validation

The Phase 11 demo was checked with:

```powershell
python -m pytest -q tests app/test_streamlit_app.py
ruff check app
```
