"""Demo service: everything the Streamlit UI shows, computed without Streamlit.

The UI (`app/streamlit_app.py`) only lays out what this module returns, so every demo
behaviour (perturbations, counterfactuals, the blind-arbiter proof) is plain Python that
`tests/test_demo_service.py` checks. Nothing here changes how the pipeline decides: the demo
edits *inputs* (a copy of the claim record and its files, in a temporary folder) and runs the
real pipeline on them.

Design:
- **Strategy + Registry**: a `ClaimEdit` rewrites one claim record. Perturbations
  (`PERTURBATIONS`) and counterfactual what-ifs (`COUNTERFACTUALS`) are both edits, so adding
  one is a registry entry.
- **Facade**: `DemoService` hides intake, the pipeline factory and the temporary files behind
  a few calls sized for the UI.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from vericlaim import arbiter, citations
from vericlaim.config import Settings
from vericlaim.evidence_view import EvidenceView
from vericlaim.intake import load_claims
from vericlaim.orchestrator import ClaimResult, build_default_pipeline
from vericlaim.schemas import Decision, Evidence, EvidenceStore
from vericlaim.vision.raster import (
    RasterError,
    RendererUnavailable,
    default_svg_renderer,
    load_raster,
)

ROOT = Path(__file__).resolve().parents[1]
INVENTED_EVIDENCE_ID = "ev-invented-witness-statement"
"""A citation that no agent ever produced: the validator must reject the decision."""
CORRUPT_IMAGE_BYTES = b"this is not an image"
COMPARED_FIELDS = ("decision", "route", "eligible_amount_eur", "fraud_risk", "citations", "status")
"""Decision fields compared by the blind-arbiter proof and the what-if table."""

Record = dict[str, Any]


# ------------------------------------------------------------------------ sources


@dataclass(frozen=True)
class CaseSource:
    """A claims file with its policies, contract and ground truth."""

    name: str
    folder: Path
    claims_file: str = "claims.json"
    truth_file: str = "labels.json"

    @property
    def claims_path(self) -> Path:
        return self.folder / self.claims_file

    @property
    def policies_path(self) -> Path:
        return self.folder / "policies.json"

    @property
    def contract_path(self) -> Path:
        return sorted((self.folder / "contracts").glob("*.md"))[0]


@dataclass(frozen=True)
class Expected:
    """Ground truth of one case, normalised across the public and holdout formats."""

    decision: str
    route: str
    fraud_risk: str
    note: str = ""


@dataclass(frozen=True)
class CaseRef:
    source: CaseSource
    index: int
    claim_id: str
    expected: Expected | None

    @property
    def label(self) -> str:
        if self.expected is None:
            return self.claim_id
        return f"{self.claim_id} · expected {self.expected.decision} / {self.expected.route}"


SOURCES: dict[str, CaseSource] = {
    source.name: source
    for source in (
        CaseSource(
            "Public cases (dev set)",
            ROOT / "data" / "synthetic-dataset",
            truth_file="expected-results.json",
        ),
        CaseSource("Holdout: test (seed 2027, never tuned on)", ROOT / "eval" / "holdout_test"),
        CaseSource("Holdout: validation (seed 2026)", ROOT / "eval" / "holdout"),
    )
}


def read_records(source: CaseSource) -> list[Record]:
    raw = json.loads(source.claims_path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, list) else [raw]


def list_cases(source: CaseSource) -> list[CaseRef]:
    truth = _read_truth(source)
    return [
        CaseRef(source, i, str(r.get("claim_id", f"#{i}")), truth.get(str(r.get("claim_id"))))
        for i, r in enumerate(read_records(source))
    ]


def _read_truth(source: CaseSource) -> dict[str, Expected]:
    path = source.folder / source.truth_file
    if not path.is_file():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8"))
    return {row["claim_id"]: _expected(row) for row in rows}


def _expected(row: dict[str, Any]) -> Expected:
    """Public rows use `coverage_decision`, holdout labels `expected_decision`. A holdout label
    leaves the fraud-risk level empty when the scenario does not fix it."""
    holdout = "expected_decision" in row
    return Expected(
        decision=row["expected_decision"] if holdout else row["coverage_decision"],
        route=row["expected_route"] if holdout else row["route"],
        fraud_risk=(row.get("expected_fraud_risk") if holdout else row["fraud_risk"]) or "any",
        note=row.get("rationale", ""),
    )


# -------------------------------------------------------------------------- edits


@dataclass(frozen=True)
class EditContext:
    """What an edit may read: the original record's folder, a scratch folder, the baseline."""

    workdir: Path
    baseline: ClaimResult
    policies: dict[str, Any]
    settings: Settings


@dataclass(frozen=True)
class ClaimEdit:
    """One change to a claim record (Strategy). `apply` returns a new record."""

    key: str
    label: str
    description: str
    apply: Callable[[Record, EditContext], Record]


def _attachment_path(entry: Any) -> str:
    return str(entry["path"] if isinstance(entry, dict) else entry)


def _with_attachments(record: Record, attachments: list[Any]) -> Record:
    return {**record, "attachments": attachments}


def _is_kind(entry: Any, extensions: frozenset[str]) -> bool:
    return Path(_attachment_path(entry)).suffix.lower() in extensions


def _remove_estimate(record: Record, ctx: EditContext) -> Record:
    docs = ctx.settings.document_extensions
    kept = [a for a in record.get("attachments", []) if not _is_kind(a, docs)]
    return _with_attachments(record, kept)


def _shift_incident_date(record: Record, _ctx: EditContext) -> Record:
    incident = dict(record["incident"])
    incident["date"] = (date.fromisoformat(incident["date"]) + timedelta(days=365)).isoformat()
    return {**record, "incident": incident}


def _corrupt_image(record: Record, ctx: EditContext) -> Record:
    """Replace the first image with a file of the same extension that holds no image."""
    images = ctx.settings.image_extensions
    attachments = list(record.get("attachments", []))
    for position, entry in enumerate(attachments):
        if _is_kind(entry, images):
            name = Path(_attachment_path(entry)).name
            target = ctx.workdir / f"corrupt-{name}"
            target.write_bytes(CORRUPT_IMAGE_BYTES)
            attachments[position] = str(target)
            return _with_attachments(record, attachments)
    return record


def _clean_estimate(record: Record, ctx: EditContext) -> Record:
    """A consistent estimate: declared amount, dated on the incident day, same zone wording."""
    incident = record["incident"]
    amount = record.get("estimated_amount_eur") or 1000
    target = ctx.workdir / "estimate-what-if.txt"
    target.write_text(
        "DEVIS DE REPARATION (what-if)\n"
        "Reference: DEV-WHAT-IF\n"
        f"Zone: {incident.get('description', '')}\n"
        f"Montant total TTC: {amount:g} EUR\n"
        f"Date du devis: {incident['date']}\n",
        encoding="utf-8",
    )
    kept = _remove_estimate(record, ctx)["attachments"]
    return _with_attachments(record, [*kept, str(target)])


def _align_declared_amount(record: Record, ctx: EditContext) -> Record:
    estimate = EvidenceView(ctx.baseline.store.evidences).estimate_amount()
    if estimate is None:
        return record
    return {**record, "estimated_amount_eur": estimate.value}


def _date_inside_policy(record: Record, ctx: EditContext) -> Record:
    policy = ctx.policies.get(record.get("policy_id", ""))
    if policy is None:
        return record
    start = date.fromisoformat(policy["effective_from"])
    end = date.fromisoformat(policy["effective_to"])
    incident = {**record["incident"], "date": (start + (end - start) / 2).isoformat()}
    return {**record, "incident": incident}


PERTURBATIONS: tuple[ClaimEdit, ...] = (
    ClaimEdit(
        "remove_estimate",
        "Remove the estimate",
        "Drops every document attachment: missing evidence must go to review (C-03), not fraud.",
        _remove_estimate,
    ),
    ClaimEdit(
        "shift_date",
        "Shift incident date +1 year",
        "Moves the incident outside the policy period: the claim must be not covered (C-01).",
        _shift_incident_date,
    ),
    ClaimEdit(
        "corrupt_image",
        "Corrupt the image",
        "Replaces the first damage image with bytes that are not an image (low_quality).",
        _corrupt_image,
    ),
)

COUNTERFACTUALS: tuple[ClaimEdit, ...] = (
    ClaimEdit(
        "clean_estimate",
        "Provide a consistent estimate",
        "An estimate for the declared amount, dated on the incident day, same damage wording.",
        _clean_estimate,
    ),
    ClaimEdit(
        "align_amount",
        "Declare the estimate amount",
        "The declared amount set to the amount read from the estimate.",
        _align_declared_amount,
    ),
    ClaimEdit(
        "date_inside_policy",
        "Incident inside the policy period",
        "The incident date moved to the middle of the policy period.",
        _date_inside_policy,
    ),
)


# ---------------------------------------------------------------------- results


@dataclass(frozen=True)
class EditOutcome:
    edit: ClaimEdit
    result: ClaimResult
    changed: list[str]
    """Names of the COMPARED_FIELDS that differ from the baseline."""


@dataclass(frozen=True)
class BlindProof:
    before: Decision
    after: Decision
    deleted_files: list[str]
    files_exist_after: bool
    differences: list[str]

    @property
    def same(self) -> bool:
        return not self.differences and not self.files_exist_after


@dataclass(frozen=True)
class FraudBar:
    signal_id: str
    weight: float
    reason: str
    evidence_ids: list[str] = field(default_factory=list)


def compare(a: Decision, b: Decision) -> list[str]:
    return [name for name in COMPARED_FIELDS if getattr(a, name) != getattr(b, name)]


def fraud_bars(store: EvidenceStore) -> list[FraudBar]:
    """Signal contributions, in score order, for the waterfall (score = min(1, sum))."""
    return [
        FraudBar(s.signal_id, s.weight, s.reason, list(s.evidence_ids))
        for s in store.fraud.signal_details
    ]


def resolve_citation(citation: str, store: EvidenceStore) -> Evidence | None:
    """The evidence a citation points to: a clause id `C-0x` maps to `ev-contract-c-0x`."""
    target = citations.clause_evidence_id(citation) if citation.startswith("C-") else citation
    return next((e for e in store.evidences if e.evidence_id == target), None)


REGION_THIRDS = {"left": 0, "center": 1, "right": 2}


def model_view(path: Path, frame_region: str | None, settings: Settings) -> Image.Image | None:
    """The image as the model received it (SVG text stripped), with the detected frame third
    outlined. None when the file cannot be rasterised (the evidence already says why)."""
    try:
        raster = load_raster(path, settings.image_max_side_px, default_svg_renderer())
    except (RasterError, RendererUnavailable, OSError):
        return None
    image = Image.fromarray(raster.pixels).convert("RGB")
    third = REGION_THIRDS.get(frame_region or "")
    if third is not None:
        width, height = image.size
        left, right = third * width // 3, (third + 1) * width // 3
        draw = ImageDraw.Draw(image)
        draw.rectangle((left + 3, 3, right - 3, height - 3), outline=(220, 38, 38), width=6)
    return image


def inject_invented_citation(result: ClaimResult, invented: str = INVENTED_EVIDENCE_ID) -> Decision:
    """The decision with a citation no agent produced, passed through the real validator."""
    fields = result.decision.model_dump()
    fields["citations"] = [*result.decision.citations, invented]
    return citations.enforce(Decision.model_validate(fields), result.store)


# ----------------------------------------------------------------------- facade


class DemoService:
    """Runs the real pipeline for the UI. Stateless apart from the injected settings."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()

    def run_source(self, source: CaseSource) -> list[ClaimResult]:
        """The whole file as one batch, like the CLI, so duplicate documents are seen."""
        pipeline = build_default_pipeline(source.contract_path, self.settings)
        contexts = load_claims(source.claims_path, source.policies_path, self.settings)
        return pipeline.run_batch(contexts)

    def run_edit(self, case: CaseRef, edit: ClaimEdit, baseline: ClaimResult) -> EditOutcome:
        """Re-run one case with an edited copy of its record, batched with its duplicate peers."""
        records = [self._absolute(r, case.source) for r in read_records(case.source)]
        with tempfile.TemporaryDirectory(prefix="vericlaim-demo-") as tmp:
            workdir = Path(tmp)
            ctx = EditContext(workdir, baseline, self._policies(case.source), self.settings)
            edited = edit.apply(records[case.index], ctx)
            peers = [records[i] for i in self._peers(records, case.index)]
            result = self._run_records([edited, *peers], case.source, workdir)[0]
        return EditOutcome(edit, result, compare(baseline.decision, result.decision))

    def counterfactuals(self, case: CaseRef, baseline: ClaimResult) -> list[EditOutcome]:
        """Every what-if that would change the outcome; an empty list means none does."""
        outcomes = [self.run_edit(case, edit, baseline) for edit in COUNTERFACTUALS]
        return [o for o in outcomes if {"decision", "route"} & set(o.changed)]

    def blind_proof(self, case: CaseRef) -> BlindProof:
        """Decide from copies of the files, delete them, then re-run only the arbiter."""
        record = self._absolute(read_records(case.source)[case.index], case.source)
        with tempfile.TemporaryDirectory(prefix="vericlaim-blind-") as tmp:
            workdir = Path(tmp)
            copied = self._copy_attachments(record, workdir)
            result = self._run_records([copied], case.source, workdir)[0]
            deleted = [_attachment_path(a) for a in copied.get("attachments", [])]
        still_there = any(Path(p).exists() for p in deleted)
        ruled = arbiter.decide(result.store, self.settings)
        after = citations.enforce(ruled, result.store)
        before = result.decision
        return BlindProof(before, after, deleted, still_there, compare(before, after))

    def run_upload(
        self, claim_json: bytes, files: dict[str, bytes], workdir: Path, source: CaseSource
    ) -> ClaimResult:
        """An uploaded claim: attachments are matched by file name in `workdir` (kept by the UI
        so the images can still be shown)."""
        raw = json.loads(claim_json.decode("utf-8"))
        record = raw[0] if isinstance(raw, list) else raw
        for name, payload in files.items():
            (workdir / Path(name).name).write_bytes(payload)
        attachments = [
            str(workdir / Path(_attachment_path(a)).name) for a in record.get("attachments", [])
        ]
        return self._run_records([_with_attachments(record, attachments)], source, workdir)[0]

    # ---------------------------------------------------------------- helpers

    def _run_records(
        self, records: Sequence[Record], source: CaseSource, workdir: Path
    ) -> list[ClaimResult]:
        claims_path = workdir / "claims.json"
        claims_path.write_text(json.dumps(list(records)), encoding="utf-8")
        pipeline = build_default_pipeline(source.contract_path, self.settings)
        return pipeline.run_batch(load_claims(claims_path, source.policies_path, self.settings))

    @staticmethod
    def _absolute(record: Record, source: CaseSource) -> Record:
        """Attachment paths made absolute, so the record can be written anywhere."""
        paths = [
            str((source.folder / _attachment_path(a)).resolve())
            for a in record.get("attachments", [])
        ]
        return _with_attachments(record, paths)

    @staticmethod
    def _copy_attachments(record: Record, workdir: Path) -> Record:
        copied = []
        for position, entry in enumerate(record.get("attachments", [])):
            original = Path(_attachment_path(entry))
            target = workdir / f"{position}-{original.name}"
            if original.is_file():
                shutil.copyfile(original, target)
            copied.append(str(target))
        return _with_attachments(record, copied)

    def _peers(self, records: Sequence[Record], index: int) -> list[int]:
        """Other claims sharing a document file with this one: the duplicate signal needs them."""
        mine = self._document_hashes(records[index])
        return [i for i, r in enumerate(records) if i != index and mine & self._document_hashes(r)]

    def _document_hashes(self, record: Record) -> set[str]:
        docs = self.settings.document_extensions
        paths = [Path(_attachment_path(a)) for a in record.get("attachments", [])]
        return {
            hashlib.sha256(p.read_bytes()).hexdigest()
            for p in paths
            if p.suffix.lower() in docs and p.is_file()
        }

    @staticmethod
    def _policies(source: CaseSource) -> dict[str, Any]:
        rows = json.loads(source.policies_path.read_text(encoding="utf-8"))
        return {row["policy_id"]: row for row in rows}
