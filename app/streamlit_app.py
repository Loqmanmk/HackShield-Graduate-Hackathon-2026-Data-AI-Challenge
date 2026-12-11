"""Streamlit case-review workspace for the VeriClaim pipeline."""

from __future__ import annotations

import hashlib
import json
import logging
import tempfile
from dataclasses import dataclass
from datetime import date, timedelta
from html import escape
from pathlib import Path
from typing import Any
from unittest.mock import patch

import plotly.graph_objects as go
import streamlit as st
from PIL import Image, ImageDraw

from vericlaim import arbiter, citations
from vericlaim.config import Settings
from vericlaim.contract import ContractError
from vericlaim.intake import ClaimContext, IntakeError, load_claims
from vericlaim.letter import draft_letter
from vericlaim.orchestrator import ClaimResult, build_default_pipeline
from vericlaim.schemas import Decision
from vericlaim.vision.raster import RasterError, default_svg_renderer, load_raster

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
SYNTHETIC_DATA = ROOT / "data" / "synthetic-dataset"
CONTRACT_PATH = SYNTHETIC_DATA / "contracts" / "auto-policy-synthetic.md"
MAX_UPLOAD_FILE_BYTES = 25 * 1024 * 1024
MAX_UPLOAD_TOTAL_BYTES = 50 * 1024 * 1024
MUTATIONS = {
    "Remove repair estimate": "remove_estimate",
    "Shift incident date beyond policy": "shift_date",
    "Corrupt the first image": "corrupt_image",
    "Inject an invalid citation": "invalid_citation",
}


@dataclass(frozen=True)
class Dataset:
    claims: Path
    policies: Path


DATASETS = {
    "Public cases": Dataset(
        claims=SYNTHETIC_DATA / "claims.json",
        policies=SYNTHETIC_DATA / "policies.json",
    ),
    "Validation holdout": Dataset(
        claims=ROOT / "eval" / "holdout" / "claims.json",
        policies=ROOT / "eval" / "holdout" / "policies.json",
    ),
    "Held-out test set": Dataset(
        claims=ROOT / "eval" / "holdout_test" / "claims.json",
        policies=ROOT / "eval" / "holdout_test" / "policies.json",
    ),
}

CSS = """
<style>
    :root {
        color-scheme: light;
        --vc-ink: #0c4a6e;
        --vc-text: #123047;
        --vc-muted: #475569;
        --vc-blue: #0369a1;
        --vc-blue-soft: #e0f2fe;
        --vc-green: #166534;
        --vc-border: #cbd5e1;
        --vc-surface: #ffffff;
        --vc-background: #f0f9ff;
    }
    .stApp {
        background: var(--vc-background);
        color: var(--vc-text);
        color-scheme: light;
    }
    [data-testid="stHeader"],
    [data-testid="stToolbar"] {
        background: var(--vc-background) !important;
    }
    [data-testid="stToolbar"] button { color: var(--vc-ink) !important; }
    [data-testid="stSidebar"] {
        background: #e7eff5;
        border-right: 1px solid var(--vc-border);
    }
    [data-testid="stWidgetLabel"],
    [data-testid="stWidgetLabel"] * {
        color: var(--vc-muted) !important;
    }
    [data-testid="stSidebar"] [data-testid="stWidgetLabel"],
    [data-testid="stSidebar"] [data-testid="stWidgetLabel"] *,
    [data-testid="stSidebar"] [data-testid="stRadio"] label,
    [data-testid="stSidebar"] [data-testid="stRadio"] label * {
        color: var(--vc-ink) !important;
    }
    [data-testid="stRadioOption"]:not([data-selected="true"]) > div > div:first-child {
        background: var(--vc-surface) !important;
        border-color: var(--vc-muted) !important;
    }
    [data-testid="stRadioOption"][data-selected="true"] > div > div:first-child {
        background: var(--vc-blue) !important;
        border-color: var(--vc-blue) !important;
    }
    [data-testid="stRadioOption"][data-selected="true"] > div > div:first-child > div {
        background: var(--vc-surface) !important;
    }
    [data-testid="stSelectbox"] [role="group"] {
        background: var(--vc-surface);
        border-color: var(--vc-border);
    }
    [data-testid="stSelectbox"] [role="group"] *,
    [data-testid="stSelectbox"] [role="combobox"] {
        color: var(--vc-text) !important;
    }
    [role="listbox"],
    [role="option"] {
        background: var(--vc-surface);
        color: var(--vc-text) !important;
    }
    h1, h2, h3 { color: var(--vc-ink); letter-spacing: -0.025em; }
    [data-testid="stCaptionContainer"],
    [data-testid="stCaptionContainer"] * {
        color: var(--vc-muted) !important;
    }
    [data-testid="stMetric"] {
        background: var(--vc-surface); border: 1px solid var(--vc-border);
        border-radius: 12px; padding: 14px 16px;
    }
    [data-testid="stMetricLabel"],
    [data-testid="stMetricLabel"] * { color: var(--vc-muted) !important; }
    [data-testid="stMetricValue"],
    [data-testid="stMetricValue"] * { color: var(--vc-ink) !important; }
    [data-testid="stMetricValue"],
    [data-testid="stMetricValue"] * {
        font-size: clamp(1.125rem, 1.8vw, 1.5rem) !important;
        line-height: 1.2;
    }
    [data-testid="stMetricValue"] [data-testid="stMarkdownContainer"] p {
        overflow: visible;
        text-overflow: clip;
        white-space: normal;
        -webkit-line-clamp: unset;
        line-clamp: unset;
    }
    div[data-testid="stVerticalBlock"]:has([data-testid="stElementContainer"]) {
        border-color: var(--vc-border) !important;
    }
    [data-testid="stTabs"] [role="tab"] {
        color: var(--vc-muted) !important;
        background: transparent !important;
    }
    [data-testid="stTabs"] [role="tab"][aria-selected="true"] {
        color: var(--vc-blue) !important;
        font-weight: 700;
    }
    [data-testid="stTabs"] .react-aria-SelectionIndicator {
        background: var(--vc-blue) !important;
    }
    [data-testid="stTabs"] [role="tab"]:focus-visible {
        outline: 3px solid var(--vc-blue);
        outline-offset: 3px;
    }
    [data-testid="stButton"] button {
        min-height: 44px;
        color: var(--vc-blue);
        border-color: var(--vc-border);
        border-radius: 9px;
        transition: background-color 160ms ease,
        border-color 160ms ease, transform 160ms ease;
    }
    [data-testid="stButton"] button:hover {
        transform: translateY(-1px);
        border-color: var(--vc-blue);
        background: var(--vc-blue-soft);
    }
    [data-testid="stButton"] button[data-testid="stBaseButton-primary"] {
        background: var(--vc-blue) !important;
        border-color: var(--vc-blue) !important;
        color: #ffffff !important;
    }
    [data-testid="stButton"] button[data-testid="stBaseButton-primary"]:hover {
        background: #075985 !important;
        border-color: #075985 !important;
    }
    [data-testid="stButton"] button:focus-visible {
        outline: 3px solid var(--vc-blue); outline-offset: 2px;
    }
    div[data-testid="stExpander"] { border-color: var(--vc-border); border-radius: 10px; }
    .vc-kicker {
        color: var(--vc-blue); font-size: .78rem; font-weight: 700;
        letter-spacing: .12em; text-transform: uppercase;
    }
    .vc-subtitle { color: var(--vc-muted); margin-top: -.5rem; }
    .vc-case-summary {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: .5rem;
        margin: .2rem 0 1.25rem;
    }
    .vc-summary-chip {
        display: inline-flex;
        align-items: center;
        gap: .45rem;
        min-height: 34px;
        padding: .35rem .7rem;
        border: 1px solid var(--vc-border);
        border-radius: 999px;
        background: var(--vc-surface);
        color: var(--vc-ink);
        font-size: .85rem;
        line-height: 1.2;
    }
    .vc-summary-chip strong { color: inherit; font-weight: 600; }
    .vc-summary-label {
        color: var(--vc-muted);
        font-size: .66rem;
        font-weight: 700;
        letter-spacing: .06em;
        text-transform: uppercase;
    }
    .vc-summary-chip--success {
        background: #f0fdf4;
        border-color: #86efac;
        color: #166534;
    }
    .vc-summary-chip--warning {
        background: #fef3c7;
        border-color: #fcd34d;
        color: #92400e;
    }
    .vc-summary-chip--danger {
        background: #fee2e2;
        border-color: #fca5a5;
        color: #991b1b;
    }
    .vc-summary-duration {
        color: var(--vc-muted);
        font-size: .85rem;
        font-variant-numeric: tabular-nums;
    }
    @media (prefers-reduced-motion: reduce) {
        *, *::before, *::after {
            scroll-behavior: auto !important;
            transition-duration: .01ms !important;
        }
    }
</style>
"""


def build_upload_payload(
    claim_bytes: bytes,
    policy_bytes: bytes | None,
    attachment_files: list[tuple[str, bytes]],
) -> dict[str, Any]:
    """Normalize upload paths to safe basenames so intake cannot escape its temp directory."""
    if len(claim_bytes) > MAX_UPLOAD_FILE_BYTES:
        raise ValueError("Claim JSON exceeds the 25 MB upload limit.")
    if policy_bytes is not None and len(policy_bytes) > MAX_UPLOAD_FILE_BYTES:
        raise ValueError("Policy JSON exceeds the 25 MB upload limit.")
    if sum(len(payload) for _, payload in attachment_files) > MAX_UPLOAD_TOTAL_BYTES:
        raise ValueError("Attachments exceed the 50 MB total upload limit.")

    raw_claims = json.loads(claim_bytes.decode("utf-8"))
    records = raw_claims if isinstance(raw_claims, list) else [raw_claims]
    if not records or any(not isinstance(record, dict) for record in records):
        raise ValueError("Upload a claim object or a non-empty list of claim objects.")

    attachments: dict[str, bytes] = {}
    for original_name, content in attachment_files:
        filename = _safe_filename(original_name)
        if len(content) > MAX_UPLOAD_FILE_BYTES:
            raise ValueError(f"{filename} exceeds the 25 MB per-file upload limit.")
        if filename in attachments:
            raise ValueError(f"More than one uploaded file is named {filename}.")
        attachments[filename] = content

    normalized_records = []
    for record in records:
        normalized = dict(record)
        items = normalized.get("attachments", [])
        if not isinstance(items, list):
            raise ValueError("Each claim's attachments field must be a list.")
        normalized["attachments"] = [_normalize_attachment(item) for item in items]
        normalized_records.append(normalized)

    normalized_claims: Any = (
        normalized_records if isinstance(raw_claims, list) else normalized_records[0]
    )
    return {
        "claims": json.dumps(normalized_claims, ensure_ascii=False).encode("utf-8"),
        "policies": policy_bytes,
        "attachments": attachments,
    }


def _safe_filename(name: str) -> str:
    filename = Path(name.replace("\\", "/")).name
    if filename in {"", ".", ".."} or "\x00" in filename:
        raise ValueError("An uploaded file has an invalid filename.")
    return filename


def _normalize_attachment(item: Any) -> Any:
    if isinstance(item, str):
        return _safe_filename(item)
    if isinstance(item, dict):
        normalized = dict(item)
        if "path" in normalized:
            normalized["path"] = _safe_filename(str(normalized["path"]))
        return normalized
    return item


def _contract_file() -> Path:
    contracts = sorted((SYNTHETIC_DATA / "contracts").glob("*.md"))
    if not contracts:
        raise ContractError(f"No contract markdown file found in {SYNTHETIC_DATA / 'contracts'}.")
    return contracts[0]


@st.cache_data(show_spinner=False)
def _run_dataset(dataset_name: str) -> list[dict[str, Any]]:
    dataset = DATASETS[dataset_name]
    contexts = load_claims(dataset.claims, dataset.policies)
    pipeline = build_default_pipeline(_contract_file(), Settings())
    return [
        {"claim_id": result.decision.claim_id, "result": result.model_dump(mode="json")}
        for result in pipeline.run_batch(contexts)
    ]


def _run_uploaded(
    payload: dict[str, Any],
    mutation: str | None = None,
    claim_id: str | None = None,
) -> list[dict[str, Any]]:
    claims_data = json.loads(payload["claims"].decode("utf-8"))
    records = claims_data if isinstance(claims_data, list) else [claims_data]
    if mutation and mutation != "invalid_citation":
        _mutate_claim_records(records, mutation, claim_id)

    attachments = dict(payload["attachments"])
    if mutation == "corrupt_image":
        selected_claim = next(
            (record for record in records if record.get("claim_id") == claim_id),
            records[0],
        )
        image_name = next(
            (
                Path(_attachment_path(item)).name
                for item in selected_claim.get("attachments", [])
                if Path(_attachment_path(item)).suffix.lower() in Settings().image_extensions
                and Path(_attachment_path(item)).name in attachments
            ),
            None,
        )
        if image_name is None:
            raise ValueError("This claim has no uploaded image attachment to corrupt.")
        attachments[image_name] = b"not a decodable image"

    with tempfile.TemporaryDirectory(prefix="vericlaim-upload-") as directory:
        temp_root = Path(directory)
        claims_path = temp_root / "claims.json"
        claims_path.write_text(json.dumps(claims_data, ensure_ascii=False), encoding="utf-8")
        for filename, content in attachments.items():
            (temp_root / _safe_filename(filename)).write_bytes(content)
        if payload["policies"] is not None:
            policies_path = temp_root / "policies.json"
            policies_path.write_bytes(payload["policies"])
        else:
            policies_path = SYNTHETIC_DATA / "policies.json"

        contexts = load_claims(claims_path, policies_path)
        pipeline = build_default_pipeline(_contract_file(), Settings())
        results = pipeline.run_batch(contexts)

    serialized = [
        {"claim_id": result.decision.claim_id, "result": result.model_dump(mode="json")}
        for result in results
    ]
    if mutation == "invalid_citation" and serialized:
        serialized = [_inject_invalid_citation(item) for item in serialized]
    return serialized


def _mutate_claim_records(
    records: list[dict[str, Any]], mutation: str, claim_id: str | None
) -> None:
    if not records:
        raise ValueError("No claim is available to perturb.")
    claim = next(
        (record for record in records if record.get("claim_id") == claim_id),
        records[0],
    )
    if mutation == "remove_estimate":
        claim["attachments"] = [
            item
            for item in claim.get("attachments", [])
            if Path(_attachment_path(item)).suffix.lower() not in {".txt", ".pdf"}
        ]
    elif mutation == "shift_date":
        incident = dict(claim.get("incident", {}))
        current_date = date.fromisoformat(incident["date"])
        incident["date"] = (current_date + timedelta(days=400)).isoformat()
        claim["incident"] = incident


def _attachment_path(item: Any) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return str(item.get("path", ""))
    return ""


def _inject_invalid_citation(record: dict[str, Any]) -> dict[str, Any]:
    result = ClaimResult.model_validate(record["result"])
    decision = result.decision.model_copy(
        update={"citations": [*result.decision.citations, "ev-invented-evidence"]}
    )
    rejected = citations.enforce(decision, result.store)
    return {
        "claim_id": result.decision.claim_id,
        "result": result.model_copy(update={"decision": rejected}).model_dump(mode="json"),
    }


def _context_for_claim(dataset_name: str, claim_id: str) -> ClaimContext:
    dataset = DATASETS[dataset_name]
    contexts = load_claims(dataset.claims, dataset.policies)
    for context in contexts:
        if context.claim_id == claim_id:
            return context
    raise ValueError(f"Could not reload claim {claim_id} from {dataset_name}.")


def _run_builtin_perturbation(dataset_name: str, claim_id: str, mutation: str) -> ClaimResult:
    context = _context_for_claim(dataset_name, claim_id)
    if context.claim is None and mutation != "invalid_citation":
        raise ValueError("This claim could not be validated and cannot be perturbed.")
    if mutation == "remove_estimate":
        attachments = [item for item in context.attachments if item.kind != "document"]
        context = context.model_copy(update={"attachments": attachments})
        result = _run_context(context)
    elif mutation == "shift_date":
        incident = context.claim.incident.model_copy(
            update={"date": context.claim.incident.date + timedelta(days=400)}
        )
        claim = context.claim.model_copy(update={"incident": incident})
        result = _run_context(context.model_copy(update={"claim": claim}))
    elif mutation == "corrupt_image":
        image = next(
            (item for item in context.attachments if item.kind == "image" and item.exists), None
        )
        if image is None:
            raise ValueError("This claim has no available image attachment to corrupt.")
        with tempfile.TemporaryDirectory(prefix="vericlaim-corrupt-") as directory:
            corrupt_path = Path(directory) / _safe_filename(image.path.name)
            corrupt_path.write_bytes(b"not a decodable image")
            digest = hashlib.sha256(corrupt_path.read_bytes()).hexdigest()
            replacements = [
                item.model_copy(update={"path": corrupt_path, "exists": True, "sha256": digest})
                if item is image
                else item
                for item in context.attachments
            ]
            result = _run_context(context.model_copy(update={"attachments": replacements}))
    elif mutation == "invalid_citation":
        result = _inject_invalid_citation(
            {"claim_id": claim_id, "result": _run_context(context).model_dump(mode="json")}
        )
        return ClaimResult.model_validate(result["result"])
    else:
        raise ValueError(f"Unknown perturbation: {mutation}")
    return result


def _run_context(context: ClaimContext) -> ClaimResult:
    return build_default_pipeline(_contract_file(), Settings()).run_claim(context)


def _render_detection_image(image_bytes: bytes, filename: str, evidence: list[Any]) -> None:
    suffix = Path(filename).suffix.lower()
    try:
        with tempfile.TemporaryDirectory(prefix="vericlaim-preview-") as directory:
            image_path = Path(directory) / _safe_filename(filename)
            image_path.write_bytes(image_bytes)
            raster = load_raster(image_path, max_side=1600, svg_renderer=default_svg_renderer())
        image = Image.fromarray(raster.pixels)
        bounds = _detection_bounds(evidence, image.width, image.height)
        if bounds:
            draw = ImageDraw.Draw(image)
            for box in bounds:
                draw.rectangle(box, outline="#c43b3b", width=max(3, image.width // 300))
        st.image(
            image,
            caption=None,
            width="stretch",
            alt=f"Submitted damage image preview: {Path(filename).name}",
        )
        if suffix == ".svg":
            st.caption("SVG text is stripped for pixel analysis; predictions use pixels only.")
        if not bounds:
            st.caption(
                "The current image evidence has no box coordinates; "
                "no detection boxes are inferred."
            )
    except (OSError, RasterError, ValueError, RuntimeError) as exc:
        st.warning(f"Could not preview {filename}: {exc}")


def _detection_bounds(
    evidence: list[Any], width: int, height: int
) -> list[tuple[int, int, int, int]]:
    boxes = []
    for item in evidence:
        attrs = item.attributes
        raw_box = attrs.get("bbox_xyxy") or attrs.get("bbox")
        if (
            isinstance(raw_box, (list, tuple))
            and len(raw_box) == 4
            and all(isinstance(value, (int, float)) for value in raw_box)
        ):
            x1, y1, x2, y2 = (float(value) for value in raw_box)
            if max(abs(x1), abs(y1), abs(x2), abs(y2)) <= 1:
                x1, x2 = x1 * width, x2 * width
                y1, y2 = y1 * height, y2 * height
            box = (
                max(0, min(width, int(x1))),
                max(0, min(height, int(y1))),
                max(0, min(width, int(x2))),
                max(0, min(height, int(y2))),
            )
            if box[2] > box[0] and box[3] > box[1]:
                boxes.append(box)
    return boxes


def _image_payloads(
    context: ClaimContext | None, uploaded: dict[str, bytes] | None
) -> dict[str, bytes]:
    if uploaded is not None:
        return {
            name: content
            for name, content in uploaded.items()
            if Path(name).suffix.lower() in Settings().image_extensions
        }
    if context is None:
        return {}
    images: dict[str, bytes] = {}
    for attachment in context.attachments:
        if attachment.kind == "image" and attachment.exists:
            try:
                images[attachment.path.name] = attachment.path.read_bytes()
            except OSError as exc:
                logger.warning("Cannot load image preview %s: %s", attachment.path, exc)
    return images


def _run_blind_arbiter(store: Any) -> Decision:
    """Re-run the arbiter with every common file-reading entry point blocked."""

    def blocked(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Raw-file access is blocked during the blind-arbiter proof.")

    settings = Settings()
    with (
        patch("builtins.open", side_effect=blocked),
        patch.object(Path, "open", side_effect=blocked),
        patch.object(Path, "read_bytes", side_effect=blocked),
        patch.object(Path, "read_text", side_effect=blocked),
    ):
        return arbiter.decide(store, settings)


def _citation_evidence_id(citation: str) -> str:
    if citation.startswith("C-"):
        return f"ev-contract-{citation.lower().replace('-', '-')}"
    return citation


def _format_money(amount: float | None) -> str:
    return "Not determined" if amount is None else f"{amount:,.2f} EUR"


def _render_timeline(result: ClaimResult) -> None:
    trace = result.decision.trace
    if trace is None:
        st.info("No pipeline trace was emitted for this result.")
        return
    if result.decision.errors:
        st.warning("The pipeline reported input or processing issues.")
        for error in result.decision.errors:
            st.text(f"{error.state}: {error.message}")
    for step in trace.steps:
        with st.container(border=True):
            left, status, latency = st.columns([3, 1, 1])
            left.markdown(f"**{step.step.replace('_', ' ').title()}**")
            status.write(step.status.replace("_", " ").title())
            latency.write(f"{step.latency_ms:.1f} ms")
            if step.error:
                st.caption(step.error.message)


def _render_decision(result: ClaimResult) -> None:
    decision = result.decision
    left, right = st.columns([1.45, 1], gap="large")
    with left:
        st.markdown("### Decision")
        with st.container(border=True):
            st.markdown(f"**{decision.decision.replace('_', ' ').title()}**")
            st.caption(f"Route: {decision.route.replace('_', ' ').title()}")
            st.write(decision.explanation)
            amount, confidence = st.columns(2)
            amount.metric("Eligible amount", _format_money(decision.eligible_amount_eur))
            confidence.metric("Confidence", f"{decision.confidence:.0%}")
            if decision.needs_human_review:
                st.warning("Human review is required before action.")
            if result.letter is not None:
                with st.expander("Draft decision letter"):
                    language = st.selectbox(
                        "Letter language",
                        ["English", "Français"],
                        key=f"letter-language:{decision.claim_id}",
                    )
                    letter = (
                        result.letter
                        if language == "English"
                        else draft_letter(decision, language="fr")
                    )
                    st.text(letter)
            elif any(error.step == "letter" for error in decision.errors):
                st.warning("Draft letter generation failed. See the pipeline timeline for details.")
    with right:
        st.markdown("### Fraud-risk signals")
        with st.container(border=True):
            score, risk = st.columns(2)
            score.metric("Risk score", f"{decision.fraud_score:.0%}")
            risk.metric("Risk band", decision.fraud_risk.title())
            st.caption("Risk signals are for review only; they are not a finding of fraud.")
            _render_fraud_chart(result)
            for signal in result.store.fraud.signal_details:
                with st.expander(signal.signal_id.replace("_", " ").title()):
                    st.write(signal.reason)
                    st.caption(f"Weight {signal.weight:.0%} · " + ", ".join(signal.evidence_ids))


def _render_fraud_chart(result: ClaimResult) -> None:
    signals = result.store.fraud.signal_details
    if not signals:
        st.caption("No scored signals for this claim.")
        return
    labels = [signal.signal_id.replace("_", " ") for signal in signals]
    values = [signal.weight for signal in signals]
    labels.append("Final score")
    values.append(result.store.fraud.score)
    measures = ["relative"] * len(signals) + ["total"]
    figure = go.Figure(
        go.Waterfall(
            x=labels,
            y=values,
            measure=measures,
            connector={"line": {"color": "#a7b8c2"}},
            increasing={"marker": {"color": "#0369a1"}},
            totals={"marker": {"color": "#166534"}},
            hovertemplate="%{x}<br>%{y:.0%}<extra></extra>",
        )
    )
    figure.add_hline(
        y=Settings().fraud_review_threshold,
        line_dash="dash",
        line_color="#b91c1c",
        annotation_text="Review threshold",
        annotation_font_color="#991b1b",
    )
    figure.update_layout(
        height=250,
        margin={"l": 8, "r": 8, "t": 28, "b": 50},
        showlegend=False,
        template="plotly_white",
        paper_bgcolor="#ffffff",
        plot_bgcolor="#ffffff",
        yaxis={
            "range": [0, 1],
            "tickformat": ".0%",
            "title": None,
            "gridcolor": "#e2e8f0",
            "tickfont": {"color": "#475569"},
        },
        xaxis={"title": None, "tickfont": {"color": "#475569"}},
        font={"color": "#123047", "family": "Source Sans, sans-serif"},
    )
    st.plotly_chart(figure, width="stretch", config={"displayModeBar": False})


def _render_citations_and_evidence(
    result: ClaimResult,
    context: ClaimContext | None,
    uploaded_files: dict[str, bytes] | None,
    claim_key: str,
) -> None:
    evidences = result.store.evidences
    st.markdown("### Decision citations")
    selected_key = f"selected_evidence:{claim_key}"
    citations_list = result.decision.citations
    if not citations_list:
        st.caption("This decision has no citations.")
    for start in range(0, len(citations_list), 3):
        columns = st.columns(3)
        for column, citation in zip(columns, citations_list[start : start + 3], strict=False):
            with column:
                if st.button(citation, key=f"cite:{claim_key}:{citation}", width="stretch"):
                    st.session_state[selected_key] = _citation_evidence_id(citation)

    selected_id = st.session_state.get(selected_key)
    if selected_id:
        selected = next((item for item in evidences if item.evidence_id == selected_id), None)
        if selected:
            st.info(f"Selected citation: {selected.evidence_id} — {selected.claim}")

    image_payloads = _image_payloads(context, uploaded_files)
    if image_payloads:
        st.markdown("### Submitted damage images")
        for filename, content in image_payloads.items():
            image_evidence = [
                item
                for item in evidences
                if item.source_type == "image" and item.attributes.get("file") == filename
            ]
            _render_detection_image(content, filename, image_evidence)
            for item in image_evidence:
                if item.attributes.get("damage_present") is True:
                    damage_types = (
                        ", ".join(item.attributes.get("damage_types", [])) or "not specified"
                    )
                    st.caption(
                        f"{filename}: {damage_types}, "
                        f"{item.attributes.get('severity', 'severity unknown')}; "
                        f"backend {item.attributes.get('backend', 'not specified')}."
                    )

    st.markdown("### Evidence store")
    for item in evidences:
        expanded = item.evidence_id == selected_id
        with st.expander(
            f"{item.evidence_id}  ·  {item.source_type}  ·  {item.confidence:.0%} confidence",
            expanded=expanded,
        ):
            st.write(item.claim)
            st.caption(f"Source: {item.source_ref or 'not supplied'}")
            if item.extractor:
                st.caption(f"Produced by {item.extractor}")
            st.json(item.attributes)


def _render_blind_proof(result: ClaimResult, claim_key: str) -> None:
    if not st.checkbox(
        "Re-run arbiter with raw-file access blocked",
        key=f"blind:{claim_key}",
        help="Only the validated EvidenceStore is passed to the arbiter.",
    ):
        return
    try:
        replay = _run_blind_arbiter(result.store)
    except (AssertionError, OSError, RuntimeError, ValueError) as exc:
        st.error(f"Blind-arbiter proof failed: {exc}")
        return
    same = (
        replay.decision == result.decision.decision
        and replay.route == result.decision.route
        and replay.citations == result.decision.citations
        and replay.eligible_amount_eur == result.decision.eligible_amount_eur
    )
    if same:
        st.success("Pass: the arbiter returned the same decision while file reads were blocked.")
    else:
        st.error("The arbiter replay differs from the original pipeline decision.")
    st.caption(
        f"Replay: {replay.decision} / {replay.route} · citations {', '.join(replay.citations)}"
    )


def _counterfactual(result: ClaimResult) -> str:
    view = result.store
    if result.decision.route == "human_review":
        missing = []
        if not any(item.evidence_id.endswith("-estimate-amount") for item in view.evidences):
            missing.append("a readable repair estimate with a EUR amount")
        if not any(
            item.source_type == "image"
            and (item.attributes.get("usable") is True or "damage_present" in item.attributes)
            for item in view.evidences
        ):
            missing.append("a usable damage image")
        if missing:
            return (
                "Provide "
                + " and ".join(missing)
                + " for reassessment; human review may still be needed."
            )
        return "Review the cited evidence and resolve the ambiguity before making a final decision."
    if result.decision.route == "fraud_review":
        return (
            "A reviewer should compare the cited signals with the source documents; "
            "the score is not a finding."
        )
    return (
        "No additional evidence is required by the current rule path; "
        "review the citations before acting."
    )


def _render_metrics() -> None:
    metrics_path = ROOT / "results" / "metrics.json"
    if not metrics_path.is_file():
        st.warning("Evaluation metrics are not available yet. Run `python -m vericlaim eval`.")
        return
    try:
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        st.error(f"Could not load metrics: {exc}")
        return

    dataset_name = st.selectbox(
        "Evaluation set",
        ["public", "validation", "test"],
        index=2,
        format_func=lambda value: {
            "public": "Four public cases",
            "validation": "Validation holdout",
            "test": "Held-out test set",
        }[value],
    )
    section = metrics.get("sets", {}).get(dataset_name)
    if not isinstance(section, dict):
        st.warning(f"No {dataset_name} metrics were found in the report.")
        return
    decision = section.get("decision", {})
    routing = section.get("routing", {})
    citations_data = section.get("citations", {})
    fraud = section.get("fraud", {})
    cost = section.get("cost", {})
    columns = st.columns(4)
    columns[0].metric("Cases", str(decision.get("n", "—")))
    columns[1].metric("Decision accuracy", _percent(decision.get("accuracy")))
    columns[2].metric("Route accuracy", _percent(routing.get("accuracy")))
    columns[3].metric(
        "Invalid citation rate", _percent(citations_data.get("invalid_citation_rate"))
    )
    columns = st.columns(4)
    columns[0].metric("Human-review rate", _percent(routing.get("human_review_rate")))
    columns[1].metric(
        "Citation support rate", _percent(citations_data.get("supports_conclusion_rate"))
    )
    columns[2].metric("Fraud review threshold", _percent(fraud.get("threshold")))
    columns[3].metric("Estimated cost / claim", f"{cost.get('eur_per_claim', 0):.2f} EUR")

    confusion = decision.get("confusion_matrix")
    if isinstance(confusion, dict):
        st.markdown("### Decision confusion matrix")
        rows = [
            {"Expected": expected, **{f"Predicted {key}": count for key, count in values.items()}}
            for expected, values in confusion.items()
        ]
        st.dataframe(rows, hide_index=True, width="stretch")

    plot_dir = ROOT / "results" / "plots"
    plot_files = sorted(plot_dir.glob(f"*-{dataset_name}.png"))
    if not plot_files and dataset_name == "test":
        plot_files = sorted(plot_dir.glob("*-test.png"))
    if plot_files:
        st.markdown("### Evaluation plots")
        for start in range(0, len(plot_files), 2):
            columns = st.columns(2)
            for column, path in zip(columns, plot_files[start : start + 2], strict=False):
                with column:
                    plot_name = path.stem.replace("-", " ")
                    st.image(
                        str(path),
                        caption=None,
                        width="stretch",
                        alt=f"Evaluation chart: {plot_name}",
                    )
                    st.caption(path.stem.replace("-", " ").title())

    with st.expander("Full evaluation record"):
        st.json(section)


def _percent(value: Any) -> str:
    return "—" if not isinstance(value, (int, float)) else f"{value:.1%}"


def _upload_sidebar() -> tuple[dict[str, Any] | None, list[dict[str, Any]] | None]:
    st.sidebar.markdown("### Upload a claim")
    claim_file = st.sidebar.file_uploader("Claim JSON", type=["json"], key="upload_claim_json")
    policy_file = st.sidebar.file_uploader(
        "Optional policies JSON", type=["json"], key="upload_policy_json"
    )
    attachment_files = st.sidebar.file_uploader(
        "Claim attachments",
        type=["pdf", "txt", "png", "jpg", "jpeg", "webp", "bmp", "svg"],
        accept_multiple_files=True,
        key="upload_attachments",
    )
    st.sidebar.caption(
        "JSON attachment paths are matched by filename. Without a policies file, "
        "the synthetic policy list is used."
    )
    if st.sidebar.button("Run uploaded claim", type="primary", width="stretch"):
        if claim_file is None:
            st.sidebar.error("Choose a claim JSON file first.")
            return None, None
        try:
            payload = build_upload_payload(
                claim_file.getvalue(),
                policy_file.getvalue() if policy_file else None,
                [(item.name, item.getvalue()) for item in attachment_files],
            )
            with st.spinner("Running the deterministic claim pipeline..."):
                results = _run_uploaded(payload)
            st.session_state["uploaded_payload"] = payload
            st.session_state["uploaded_results"] = results
            st.session_state.pop("perturbation_result", None)
        except (ValueError, IntakeError, ContractError, OSError, UnicodeDecodeError) as exc:
            st.sidebar.error(f"Upload could not be processed: {exc}")
            return None, None
    return (
        st.session_state.get("uploaded_payload"),
        st.session_state.get("uploaded_results"),
    )


def _render_perturbation_lab(
    dataset_name: str | None,
    claim_id: str,
    result: ClaimResult,
    upload_payload: dict[str, Any] | None,
) -> None:
    st.markdown("### Controlled perturbations")
    st.write(
        "Each experiment changes a temporary copy of the input. "
        "The original claim files are untouched."
    )
    label = st.selectbox("Experiment", list(MUTATIONS), key=f"mutation:{claim_id}")
    mutation = MUTATIONS[label]
    if st.button("Run perturbation", type="primary", key=f"run-mutation:{claim_id}"):
        try:
            with st.spinner("Re-running the affected pipeline steps..."):
                if upload_payload is not None:
                    records = _run_uploaded(upload_payload, mutation, claim_id)
                    record = next(
                        (item for item in records if item["claim_id"] == claim_id),
                        records[0] if records else None,
                    )
                    if record is None:
                        raise ValueError("No result was emitted for this uploaded claim.")
                    perturbed = ClaimResult.model_validate(record["result"])
                elif dataset_name is not None:
                    perturbed = _run_builtin_perturbation(dataset_name, claim_id, mutation)
                else:
                    raise ValueError("Select a built-in claim or upload a claim first.")
            st.session_state["perturbation_result"] = perturbed.model_dump(mode="json")
            st.session_state["perturbation_label"] = label
        except (ValueError, IntakeError, ContractError, OSError, KeyError) as exc:
            st.error(f"Perturbation could not run: {exc}")

    payload = st.session_state.get("perturbation_result")
    if payload:
        perturbed = ClaimResult.model_validate(payload)
        st.markdown(f"#### Result: {st.session_state.get('perturbation_label', label)}")
        old, new = st.columns(2)
        old.metric("Original route", result.decision.route.replace("_", " ").title())
        new.metric(
            "Perturbed route",
            perturbed.decision.route.replace("_", " ").title(),
            delta=perturbed.decision.decision.replace("_", " ").title(),
        )
        st.write(perturbed.decision.explanation)
        st.caption(
            f"Risk: {perturbed.decision.fraud_risk} · "
            f"Score: {perturbed.decision.fraud_score:.0%} · "
            f"Citations: {', '.join(perturbed.decision.citations)}"
        )


def main() -> None:
    st.set_page_config(
        page_title="VeriClaim | Claim review",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.html(CSS)
    st.markdown('<div class="vc-kicker">Evidence-led claim triage</div>', unsafe_allow_html=True)
    st.title("VeriClaim")
    st.markdown(
        '<p class="vc-subtitle">A clear, auditable view of each motor claim decision.</p>',
        unsafe_allow_html=True,
    )

    dataset_choice = st.sidebar.radio(
        "Claim source",
        [*DATASETS, "Upload a claim"],
        index=0,
    )
    dataset_name: str | None = None
    upload_payload: dict[str, Any] | None = None
    if dataset_choice == "Upload a claim":
        upload_payload, upload_results = _upload_sidebar()
        if not upload_results:
            st.info("Upload a claim JSON and its attachments, then run the pipeline.")
            return
        options = [item["claim_id"] for item in upload_results]
        claim_id = st.sidebar.selectbox("Claim", options)
        selected_record = next(item for item in upload_results if item["claim_id"] == claim_id)
        result = ClaimResult.model_validate(selected_record["result"])
        uploaded_files = upload_payload["attachments"] if upload_payload else {}
        context = None
        claim_key = f"upload:{claim_id}"
    else:
        dataset_name = dataset_choice
        try:
            with st.spinner(f"Loading {dataset_name.lower()}..."):
                records = _run_dataset(dataset_name)
        except (ContractError, IntakeError, OSError, ValueError) as exc:
            st.error(f"Could not run this dataset: {exc}")
            return
        if not records:
            st.warning("This dataset has no claims.")
            return
        options = [item["claim_id"] for item in records]
        claim_id = st.sidebar.selectbox("Claim", options)
        selected_record = next(item for item in records if item["claim_id"] == claim_id)
        result = ClaimResult.model_validate(selected_record["result"])
        try:
            context = _context_for_claim(dataset_name, claim_id)
        except (ValueError, IntakeError, OSError) as exc:
            st.warning(f"Original attachment context is unavailable: {exc}")
            context = None
        uploaded_files = None
        claim_key = f"{dataset_name}:{claim_id}"

    st.markdown(f"## Claim {claim_id}")
    status_text = result.decision.status.replace("_", " ").title()
    route_text = result.decision.route.replace("_", " ").title()
    status_tone = {
        "accepted": "success",
        "rejected": "danger",
    }.get(result.decision.status.lower(), "warning")
    route_tone = {
        "automatic": "success",
        "human_review": "warning",
        "fraud_review": "danger",
    }.get(result.decision.route.lower(), "warning")
    pipeline_duration = (
        f"{result.decision.trace.total_latency_ms:.0f} ms"
        if result.decision.trace
        else "Unavailable"
    )
    st.markdown(
        '<div class="vc-case-summary" role="group" aria-label="Claim summary">'
        f'<span class="vc-summary-chip"><span class="vc-summary-label">Source</span>'
        f'<strong>{escape(dataset_choice)}</strong></span>'
        f'<span class="vc-summary-chip vc-summary-chip--{status_tone}">'
        f'<span class="vc-summary-label">Decision</span>'
        f'<strong>{escape(status_text)}</strong></span>'
        f'<span class="vc-summary-chip vc-summary-chip--{route_tone}">'
        f'<span class="vc-summary-label">Route</span><strong>{escape(route_text)}</strong></span>'
        f'<span class="vc-summary-duration">Pipeline {escape(pipeline_duration)}</span>'
        '</div>',
        unsafe_allow_html=True,
    )
    tabs = st.tabs(["Case review", "Perturbation lab", "Metrics"])
    with tabs[0]:
        _render_decision(result)
        st.divider()
        st.markdown("### Pipeline timeline")
        _render_timeline(result)
        st.divider()
        _render_citations_and_evidence(result, context, uploaded_files, claim_key)
        st.divider()
        st.markdown("### What could change the decision")
        st.info(_counterfactual(result))
        st.divider()
        _render_blind_proof(result, claim_key)
    with tabs[1]:
        _render_perturbation_lab(dataset_name, claim_id, result, upload_payload)
    with tabs[2]:
        _render_metrics()


if __name__ == "__main__":
    main()
