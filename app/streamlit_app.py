"""VeriClaim demo UI. Run: `streamlit run app/streamlit_app.py`.

Layout only: every number, decision and what-if comes from `app/demo_service.py`, which runs
the real offline pipeline. Nothing here decides anything.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # `streamlit run` puts app/ on the path, not the repo root
    sys.path.insert(0, str(ROOT))

from app.demo_service import (  # noqa: E402
    COMPARED_FIELDS,
    PERTURBATIONS,
    SOURCES,
    CaseRef,
    CaseSource,
    DemoService,
    EditOutcome,
    fraud_bars,
    inject_invented_citation,
    list_cases,
    model_view,
    resolve_citation,
)
from vericlaim.orchestrator import ClaimResult  # noqa: E402
from vericlaim.schemas import Decision, Evidence  # noqa: E402

RESULTS = ROOT / "results"
ROUTE_STYLE = {
    "automatic": ("#15803d", "Automatic"),
    "human_review": ("#b45309", "Human review"),
    "fraud_review": ("#b91c1c", "Fraud-risk review"),
}
DECISION_LABEL = {
    "covered": "Covered",
    "not_covered": "Not covered",
    "undetermined": "Undetermined",
}
LETTER_NAMES = {"en": "English", "fr": "Français"}
SOURCE_ICON = {"form": "📝", "policy": "📄", "pdf": "🧾", "image": "🖼️", "contract": "⚖️"}

st.set_page_config(page_title="VeriClaim demo", page_icon="🛡️", layout="wide")
st.markdown(
    """
    <style>
      .vc-card {border:1px solid rgba(128,128,128,.25); border-radius:12px; padding:16px 20px;}
      .vc-route {display:inline-block; padding:4px 12px; border-radius:999px; color:white;
                 font-weight:600; font-size:0.9rem;}
      .vc-big {font-size:1.9rem; font-weight:700; margin:0;}
      .vc-muted {opacity:.7; font-size:.85rem;}
    </style>
    """,
    unsafe_allow_html=True,
)


# --------------------------------------------------------------------------- cache


@st.cache_resource
def service() -> DemoService:
    return DemoService()


@st.cache_resource(show_spinner="Running the pipeline on the whole file…")
def source_results(source_name: str) -> list[ClaimResult]:
    return service().run_source(SOURCES[source_name])


@st.cache_resource(show_spinner="Re-running the pipeline on the edited claim…")
def edit_outcome(
    source_name: str, index: int, edit_key: str, _baseline: ClaimResult
) -> EditOutcome:
    case = list_cases(SOURCES[source_name])[index]
    edit = next(e for e in PERTURBATIONS if e.key == edit_key)
    return service().run_edit(case, edit, _baseline)


@st.cache_resource(show_spinner="Trying what-if scenarios…")
def counterfactuals(source_name: str, index: int, _baseline: ClaimResult) -> list[EditOutcome]:
    return service().counterfactuals(list_cases(SOURCES[source_name])[index], _baseline)


# ------------------------------------------------------------------------ helpers


def route_badge(route: str) -> str:
    colour, label = ROUTE_STYLE.get(route, ("#475569", route))
    return f'<span class="vc-route" style="background:{colour}">{label}</span>'


def money(value: float | None) -> str:
    return "-" if value is None else f"{value:,.0f} EUR".replace(",", " ")


def _cell(value: object) -> str:
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def comparison_table(before: Decision, after: Decision) -> pd.DataFrame:
    rows = []
    for name in COMPARED_FIELDS:
        old, new = getattr(before, name), getattr(after, name)
        rows.append(
            {
                "field": name,
                "before": _cell(old),
                "after": _cell(new),
                "changed": "●" if old != new else "",
            }
        )
    return pd.DataFrame(rows)


def evidence_card(evidence: Evidence, highlight: bool = False) -> None:
    with st.container(border=True):
        icon = SOURCE_ICON.get(evidence.source_type, "•")
        title = f"{icon} `{evidence.evidence_id}`"
        st.markdown(f"**{title}** {'⬅️ cited' if highlight else ''}")
        st.write(evidence.claim)
        cols = st.columns([2, 2, 3])
        cols[0].progress(evidence.confidence, text=f"confidence {evidence.confidence:.2f}")
        cols[1].caption(f"source: {evidence.source_type}")
        cols[2].caption(f"extractor: {evidence.extractor or '-'}")
        if evidence.source_type == "contract":
            st.info(evidence.attributes.get("text", ""))
        elif evidence.attributes:
            with st.expander("attributes"):
                st.json(evidence.attributes, expanded=False)


# ------------------------------------------------------------------------- panels


def decision_panel(case: CaseRef | None, result: ClaimResult) -> None:
    d = result.decision
    left, right = st.columns([3, 2])
    with left, st.container(border=True):
        st.markdown(
            f'<p class="vc-big">{DECISION_LABEL.get(d.decision, d.decision)}</p>',
            unsafe_allow_html=True,
        )
        st.markdown(
            route_badge(d.route) + f' &nbsp; <span class="vc-muted">status: {d.status}</span>',
            unsafe_allow_html=True,
        )
        cols = st.columns(3)
        cols[0].metric("Eligible amount", money(d.eligible_amount_eur))
        cols[1].metric("Confidence", f"{d.confidence:.2f}")
        cols[2].metric(
            "Fraud risk", d.fraud_risk, f"score {d.fraud_score or 0:.2f}", delta_color="off"
        )
        st.write(d.explanation)
        for error in d.errors:
            st.warning(f"`{error.state}` at **{error.step}**: {error.message}")
    with right:
        expected_panel(case, d)
    citations_panel(result)
    with st.expander("✉️ Draft letter (EN / FR)"):
        letters = result.letters or ({"en": result.letter} if result.letter else {})
        if not letters:
            st.warning("No letter could be drafted for this claim.")
        for tab, (language, text) in zip(st.tabs(list(letters)), letters.items(), strict=True):
            tab.caption(LETTER_NAMES.get(language, language))
            tab.text(text)
    counterfactual_panel(case, result)


def expected_panel(case: CaseRef | None, d: Decision) -> None:
    with st.container(border=True):
        st.markdown("**Ground truth**")
        if case is None or case.expected is None:
            st.caption("Uploaded claim: no label.")
            return
        e = case.expected
        ok = (d.decision, d.route) == (e.decision, e.route)
        st.markdown(
            f"{'✅ match' if ok else '❌ differs'} · expected **{e.decision}** / "
            f"**{e.route}** · fraud risk **{e.fraud_risk}**"
        )
        if e.note:
            st.caption(e.note)


def citations_panel(result: ClaimResult) -> None:
    st.subheader("Citations")
    st.caption("Every citation exists in the EvidenceStore — click one to see what it points to.")
    chosen = st.pills(
        "citations",
        result.decision.citations,
        selection_mode="single",
        label_visibility="collapsed",
        key=f"cite-{result.decision.claim_id}",
    )
    if chosen:
        evidence = resolve_citation(chosen, result.store)
        if evidence is None:
            st.error(f"`{chosen}` does not exist in the store: this decision would be rejected.")
        else:
            evidence_card(evidence, highlight=True)


def counterfactual_panel(case: CaseRef | None, result: ClaimResult) -> None:
    st.subheader("What would change the decision?")
    if case is None:
        st.caption("Available for the listed cases.")
        return
    if not st.button("Try what-if scenarios", key=f"cf-{case.source.name}-{case.index}"):
        return
    outcomes = counterfactuals(case.source.name, case.index, result)
    if not outcomes:
        st.info(
            "None of the what-ifs changes the outcome: the decision does not hinge on a "
            "missing or inconsistent document (e.g. the incident type is excluded)."
        )
    for outcome in outcomes:
        new = outcome.result.decision
        st.success(
            f"**{outcome.edit.label}** → {DECISION_LABEL[new.decision]}, "
            f"{ROUTE_STYLE[new.route][1]}, eligible {money(new.eligible_amount_eur)}  \n"
            f"{outcome.edit.description}"
        )


def evidence_panel(result: ClaimResult, folder: Path) -> None:
    cited = set(result.decision.citations)
    images = [e for e in result.store.evidences if e.evidence_id.endswith("-damage")]
    if images:
        st.subheader("Images, as the model saw them")
        st.caption(
            "SVG title/desc/text stripped before rendering (rule 7). Red frame = "
            "detected damage region (third of the frame, not a vehicle side)."
        )
        cols = st.columns(3)
        for col, evidence in zip(cols, images, strict=False):
            path = folder / (evidence.source_ref or "")
            image = model_view(path, evidence.attributes.get("frame_region"), service().settings)
            if image is not None:
                col.image(image, caption=evidence.claim, width="stretch")
    st.subheader(f"Evidence store ({len(result.store.evidences)} evidences)")
    for source_type in ("form", "policy", "pdf", "image", "contract"):
        group = [e for e in result.store.evidences if e.source_type == source_type]
        if not group:
            continue
        with st.expander(
            f"{SOURCE_ICON.get(source_type, '')} {source_type} ({len(group)})",
            expanded=source_type != "contract",
        ):
            for evidence in group:
                evidence_card(evidence, highlight=evidence.evidence_id in cited)
    c = result.store.consistency
    st.markdown(f"**Cross-modal consistency: `{c.status}`**")
    for issue in c.issues:
        st.write(f"- {issue}")


def fraud_panel(result: ClaimResult) -> None:
    store, threshold = result.store, service().settings.fraud_review_threshold
    bars = fraud_bars(store)
    st.caption("Fraud is a **risk**, never a verdict: signals send a claim to review (C-04).")
    cols = st.columns(3)
    cols[0].metric("Score", f"{store.fraud.score:.2f}")
    cols[1].metric("Risk level", store.fraud.risk_level)
    cols[2].metric("Review threshold", f"{threshold:.2f}")
    if not bars:
        st.info(
            "No fraud-risk signal fired."
            if store.fraud.risk_level != "unknown"
            else "Risk unknown: evidence is missing, which is never treated as fraud."
        )
        return
    figure = go.Figure(
        go.Waterfall(
            x=[b.signal_id for b in bars] + ["score"],
            y=[b.weight for b in bars] + [0],
            measure=["relative"] * len(bars) + ["total"],
            text=[f"+{b.weight:.2f}" for b in bars] + [f"{store.fraud.score:.2f}"],
            connector={"line": {"color": "rgba(128,128,128,.4)"}},
            increasing={"marker": {"color": "#dc2626"}},
            totals={"marker": {"color": "#334155"}},
        )
    )
    figure.add_hline(
        y=threshold,
        line_dash="dash",
        line_color="#b45309",
        annotation_text=f"review threshold {threshold:.2f}",
        annotation_position="top left",
    )
    figure.update_layout(
        height=360, margin={"t": 20, "b": 20}, yaxis_title="contribution", showlegend=False
    )
    st.plotly_chart(figure, width="stretch")
    st.caption("Score = min(1, sum of weights). Weights live in config.py (ADR 0003).")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "signal": b.signal_id,
                    "weight": b.weight,
                    "reason": b.reason,
                    "evidence": ", ".join(b.evidence_ids),
                }
                for b in bars
            ]
        ),
        hide_index=True,
        width="stretch",
    )


def trace_panel(result: ClaimResult) -> None:
    trace = result.decision.trace
    if trace is None:
        st.info("No trace.")
        return
    steps = trace.steps
    st.caption(
        f"Fixed, deterministic order. Total {trace.total_latency_ms:.1f} ms · "
        f"LLM calls: {trace.llm_calls} · regenerations: {trace.llm_regenerations} · "
        f"fallbacks: {trace.llm_fallbacks} · cost: {trace.llm_cost_eur:.4f} EUR "
        f"(provider: {service().settings.llm_provider})"
    )
    figure = go.Figure(
        go.Bar(
            y=[s.step for s in steps][::-1],
            x=[s.latency_ms for s in steps][::-1],
            orientation="h",
            marker_color=["#15803d" if s.status == "ok" else "#b91c1c" for s in steps][::-1],
            text=[f"{s.latency_ms:.2f} ms" for s in steps][::-1],
            textposition="outside",
            cliponaxis=False,
        )
    )
    figure.update_layout(
        height=40 * len(steps) + 60, margin={"t": 10, "b": 10, "r": 60}, xaxis_title="latency (ms)"
    )
    st.plotly_chart(figure, width="stretch")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "step": s.step,
                    "status": "✅ ok" if s.status == "ok" else f"❌ {s.status}",
                    "latency ms": round(s.latency_ms, 2),
                    "error": f"{s.error.state}: {s.error.message}" if s.error else "",
                }
                for s in steps
            ]
        ),
        hide_index=True,
        width="stretch",
    )


def perturbation_panel(case: CaseRef | None, result: ClaimResult) -> None:
    st.caption(
        "Each button edits a temporary copy of the claim and re-runs the real pipeline. "
        "The original files are never touched."
    )
    if case is None:
        st.info("Pick a listed case to use the perturbation lab.")
        return
    cols = st.columns(len(PERTURBATIONS) + 1)
    state_key = f"lab-{case.source.name}-{case.index}"
    for col, edit in zip(cols, PERTURBATIONS, strict=False):
        if col.button(edit.label, width="stretch", help=edit.description):
            st.session_state[state_key] = edit.key
    if cols[-1].button(
        "Inject an invented citation",
        width="stretch",
        help="Adds a citation no agent produced; the validator must reject it.",
    ):
        st.session_state[state_key] = "inject"
    chosen = st.session_state.get(state_key)
    if chosen is None:
        return
    if chosen == "inject":
        after = inject_invented_citation(result)
        st.markdown("**Invented citation injected** — the decision is rejected, not repaired:")
    else:
        outcome = edit_outcome(case.source.name, case.index, chosen, result)
        after = outcome.result.decision
        st.markdown(f"**{outcome.edit.label}** — {outcome.edit.description}")
    left, right = st.columns(2)
    left.markdown("Before " + route_badge(result.decision.route), unsafe_allow_html=True)
    right.markdown("After " + route_badge(after.route), unsafe_allow_html=True)
    st.dataframe(comparison_table(result.decision, after), hide_index=True, width="stretch")
    st.write(after.explanation)


def blind_panel(case: CaseRef | None) -> None:
    st.markdown(
        "The arbiter receives **only** the validated EvidenceStore — never paths or "
        "files. Proof: decide from copies of the files, delete them, re-run the "
        "arbiter and the citation validator on the store alone."
    )
    if case is None:
        st.info("Pick a listed case.")
        return
    if not st.toggle("Run the blind-arbiter proof", key=f"blind-{case.source.name}-{case.index}"):
        return
    proof = service().blind_proof(case)
    cols = st.columns(3)
    cols[0].metric("Raw files deleted", len(proof.deleted_files))
    cols[1].metric("Files still on disk", "yes" if proof.files_exist_after else "no")
    cols[2].metric("Same decision", "✅ yes" if proof.same else "❌ no")
    st.dataframe(comparison_table(proof.before, proof.after), hide_index=True, width="stretch")
    with st.expander("Deleted files"):
        st.code("\n".join(proof.deleted_files) or "(no attachment)")


def metrics_panel() -> None:
    path = RESULTS / "metrics.md"
    if not path.is_file():
        st.info("Run `python -m vericlaim eval` to produce results/metrics.md.")
        return
    sections = path.read_text(encoding="utf-8").split("\n## ")
    by_title = {s.splitlines()[0].strip("# "): s for s in sections}
    st.markdown("## " + by_title.get("Headline", sections[0]))
    plots = sorted((RESULTS / "plots").glob("*.png"))
    for row in range(0, len(plots), 2):
        cols = st.columns(2)
        for col, plot in zip(cols, plots[row : row + 2], strict=False):
            col.image(str(plot), caption=plot.stem, width="stretch")
    for title, body in by_title.items():
        if title != "Headline" and not body.startswith("#"):
            with st.expander(title):
                st.markdown("## " + body)


# -------------------------------------------------------------------------- shell


def pick_case() -> tuple[CaseRef | None, ClaimResult | None, Path]:
    st.sidebar.title("🛡️ VeriClaim")
    st.sidebar.caption("Traceable motor-claim triage · runs offline, no API key")
    mode = st.sidebar.radio("Input", ["Listed case", "Upload a claim"], horizontal=True)
    if mode == "Upload a claim":
        return upload_case()
    source_name = st.sidebar.selectbox("Dataset", list(SOURCES))
    cases = list_cases(SOURCES[source_name])
    index = st.sidebar.selectbox("Claim", range(len(cases)), format_func=lambda i: cases[i].label)
    result = source_results(source_name)[index]
    return cases[index], result, SOURCES[source_name].folder


def upload_case() -> tuple[None, ClaimResult | None, Path]:
    source: CaseSource = SOURCES["Public cases (dev set)"]
    st.sidebar.caption(
        "Claim JSON (synthetic layout) + its attachments, matched by file name. "
        "Policies and contract: the public dataset's."
    )
    claim = st.sidebar.file_uploader("Claim JSON", type=["json"])
    files = st.sidebar.file_uploader("Attachments", accept_multiple_files=True)
    if claim is None:
        st.info("Upload a claim JSON in the sidebar.")
        return None, None, source.folder
    workdir = Path(st.session_state.setdefault("upload_dir", tempfile.mkdtemp(prefix="vc-up-")))
    try:
        result = service().run_upload(
            claim.getvalue(), {f.name: f.getvalue() for f in files or []}, workdir, source
        )
    except (json.JSONDecodeError, UnicodeDecodeError, KeyError, TypeError) as exc:
        st.error(f"Unusable claim file: {exc}")
        return None, None, source.folder
    return None, result, workdir


def sidebar_settings() -> None:
    settings: Any = service().settings
    with st.sidebar.expander("Settings in use"):
        st.write(f"image backend: `{settings.image_backend}`")
        st.write(f"fraud review threshold: `{settings.fraud_review_threshold}`")
        st.write(f"min confidence: `{settings.arbiter_min_confidence}`")
        st.caption("Change with VERICLAIM_* environment variables.")


def main() -> None:
    case, result, folder = pick_case()
    sidebar_settings()
    if result is None:
        return
    st.title(f"Claim {result.decision.claim_id}")
    tabs = st.tabs(
        [
            "⚖️ Decision",
            "🔎 Evidence",
            "🚩 Fraud risk",
            "⏱️ Pipeline",
            "🧪 Perturbation lab",
            "🙈 Blind arbiter",
            "📊 Metrics",
        ]
    )
    with tabs[0]:
        decision_panel(case, result)
    with tabs[1]:
        evidence_panel(result, folder)
    with tabs[2]:
        fraud_panel(result)
    with tabs[3]:
        trace_panel(result)
    with tabs[4]:
        perturbation_panel(case, result)
    with tabs[5]:
        blind_panel(case)
    with tabs[6]:
        metrics_panel()


main()
