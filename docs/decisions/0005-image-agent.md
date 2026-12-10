# ADR 0005 — Image agent: pixels only, pluggable backends, honest location

**Status:** accepted (phase 7) · **Code:** `vericlaim/agents/image_agent.py`,
`vericlaim/vision/{raster,quality,backends}.py`, `vericlaim/consistency.py`,
`vericlaim/arbiter.py` (`_basis_ids`), `training/vehide_train.ipynb` · **Tests:**
`tests/test_image_{raster,quality,backends,agent}.py`, `tests/test_consistency.py`

## Context
Rule 7 forbids reading the sample SVGs' `<title>`/`<desc>` as vision output. The image
agent must analyse pixels with a real model, still run offline with no weights, and report
damage present / type / location / severity / quality. Tiny, blurry or empty images must
become `low_quality`.

## Decision
- **Text never reaches a model.** `<title>`, `<desc>` and `<text>` (with its tspans) are
  removed from the SVG markup *before* rendering, so the labels are not even drawn as pixels.
  Title and desc are kept only in `ev-img-<slug>-quality.attributes.source_metadata`, with a
  note saying they are not used for prediction. Two tests prove this. If the title/desc are
  rewritten to claim rear damage, the reading does not change. If an intact car's desc claims
  damage, the reading is still `damage_present: false`.
- **Rendering:** cairosvg when it loads (it needs the Cairo DLL, often missing on Windows),
  else `resvg-py`, a self-contained wheel that is now a core dependency. Without a renderer the
  error is `extraction_failed` with no `-unreadable` evidence: a setup problem is not a bad photo.
- **Quality gate** (numpy only): min side < 64 px → too small; grey std < 8 → empty/flat;
  Laplacian variance < 15 → blurry. The sample SVGs measure 318–608 and 4 px blurred copies
  measure ≤ 2.1, so the threshold has a wide margin on both sides. Failure →
  `ev-img-<slug>-unreadable` + `low_quality`, and arbiter rule 1 then sends the claim to
  human review (C-03).
- **Backends** (Strategy, registry `IMAGE_BACKENDS`, `VERICLAIM_IMAGE_BACKEND`):
  - `heuristic` (default, offline): share of saturated-red pixels ≥ 0.5 % → damage. The
    damaged sample has 2.1 % and the intact ones 0.0 %. Severity comes from the area,
    `damage_types: ["unknown"]`, confidence 0.35, `weak: true`. A red car will fool it,
    and it says so in its own docstring and evidence.
  - `yolo`: an Ultralytics adapter over VehiDE-trained YOLO-seg weights
    (`models/vehide-best.pt`, never committed). VehiDE class names are mapped to English,
    severity uses the mask area (`retina_masks`), and confidence = the best detection score.
  - `vlm`: a registry slot only. It needs the Phase 8 LLM layer (validated JSON, retries).
  - A backend that cannot load (no weights, no ultralytics, vlm) **falls back to
    heuristic**. The fallback is logged and written on every prediction (`fallback_reason`).
- **Location honesty.** A detector sees where the damage is *in the frame*, not on which
  side of the car it is: the left of a photo taken from the front is the car's right. So the
  heuristic and YOLO fill `frame_region` (left/center/right of the photo) and never
  `zone_tags`. Only a backend that can state the vehicle side may emit zone tags. The new
  `ImageStatementZoneCheck` (image vs description) and the existing image-vs-estimate check
  are wired and unit-tested, but stay silent offline.
- **Arbiter basis.** `_basis_ids` used every `ev-img-*` id, so a 0.35 heuristic reading would
  have sent every covered claim to human review through the confidence rule. The basis is now
  the image *presence* evidences (`image_attachment_ids`). An image reading changes the
  decision only through quality (rule 1) and consistency (rules 5–6), never by being the
  weakest link of a payment.
- **Blindness kept.** `image_yolo_weights` is a `str`, not a `Path`: `config.py` is imported
  by the arbiter, and the blind-arbiter test rejected `pathlib` entering its import closure.

## Consequences
- The 4 public cases are unchanged (see report notes), and every image now carries measured
  quality and a pixel reading.
- Offline, the image agent cannot detect a location contradiction. That needs the VLM backend
  (Phase 8), or a view classifier that turns frame position into a vehicle side.
- YOLO metrics (mAP50 / mAP50-95 per class, confusion matrix) come from the Colab notebook
  into `results/vision_metrics.json`. They are not yet measured on claim photos.
