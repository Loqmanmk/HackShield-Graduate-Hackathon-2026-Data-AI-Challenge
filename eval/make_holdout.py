"""Generate a seeded synthetic holdout set and perturbation cases, never used for tuning.

    python -m eval.make_holdout --out eval/holdout --seed 2026                        # validation
    python -m eval.make_holdout --out eval/holdout_test --seed 2027 --role test       # test

Writes `claims.json`, `policies.json`, `contracts/`, `labels.json`, `attachments/`,
`manifest.json` and `README.md` into `--out`. The CLI then runs the holdout like the public
set: `python -m vericlaim batch eval/holdout/claims.json --out results/holdout/`.

Labels are written by hand per scenario from the brief and the contract (C-01..C-05), never
read back from a pipeline run (see eval/holdout_labels.py). Rules and thresholds must not be
changed to fit these cases: they measure, they do not train.

Design: Registry of scenario builders (`BASE_SCENARIOS`) and of perturbation operators
(`PERTURBATIONS`): a new scenario is a new entry. Builders are pure functions of a seeded
`Draw`, so one seed always gives byte-identical files (checked by manifest hashes).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import itertools
import json
import random
import shutil
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

from eval.holdout_labels import ExpectedFields, HoldoutLabel
from eval.synth_pdf import text_pdf_bytes

GENERATOR_VERSION = "2"
"""v2: labels carry `expected_fields` (extraction truth); attachment bytes unchanged."""
DEFAULT_SEED = 2026
ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "data" / "synthetic-dataset" / "contracts" / "auto-policy-synthetic.md"
EXIT_OK, EXIT_USAGE = 0, 2

# ----------------------------------------------------------------------- policies

POLICIES: tuple[dict[str, Any], ...] = (
    {"policy_id": "POL-HO-001", "product": "auto-premium", "effective_from": "2026-01-01",
     "effective_to": "2026-12-31", "coverage": ["collision_damage", "theft", "glass"],
     "deductible_eur": 300},
    {"policy_id": "POL-HO-002", "product": "auto-premium", "effective_from": "2026-01-01",
     "effective_to": "2026-12-31", "coverage": ["collision_damage", "theft", "glass"],
     "deductible_eur": 500},
    {"policy_id": "POL-HO-003", "product": "auto-standard", "effective_from": "2026-03-01",
     "effective_to": "2027-02-28", "coverage": ["collision_damage"], "deductible_eur": 750},
    {"policy_id": "POL-HO-004", "product": "auto-basic", "effective_from": "2026-01-01",
     "effective_to": "2026-12-31", "coverage": ["third_party_liability"], "deductible_eur": 0},
    {"policy_id": "POL-HO-005", "product": "auto-premium", "effective_from": "2025-07-01",
     "effective_to": "2026-06-30", "coverage": ["collision_damage", "glass"],
     "deductible_eur": 0},
    {"policy_id": "POL-HO-006", "product": "auto-standard", "effective_from": "2026-09-15",
     "effective_to": "2027-09-14", "coverage": ["collision_damage"], "deductible_eur": 400},
    {"policy_id": "POL-HO-007", "product": "auto-premium", "effective_from": "2026-02-15",
     "effective_to": "2027-02-14", "coverage": ["collision_damage", "theft", "glass"],
     "deductible_eur": 250},
)  # fmt: skip
_POLICY = {p["policy_id"]: p for p in POLICIES}
COLLISION_POLICIES = ("POL-HO-001", "POL-HO-002", "POL-HO-003", "POL-HO-005", "POL-HO-007")
LAST_INCIDENT_DAY = date(2026, 11, 30)
"""Holdout incidents happen before the hackathon date, like real claims."""

# -------------------------------------------------------------------------- scenes


@dataclass(frozen=True)
class Scene:
    """A damage story told consistently by the description and the estimate."""

    description_en: str
    description_fr: str
    zone_fr: str
    zone_en: str


SCENES: tuple[Scene, ...] = (
    Scene("Low-speed front impact against a bollard while parking.",
          "Choc avant contre un poteau lors d'une manoeuvre de stationnement.",
          "pare-choc avant et capot", "front bumper and hood"),
    Scene("Another car hit my vehicle from the rear at a red light.",
          "Vehicule percute a l'arriere par un autre conducteur a un feu rouge.",
          "pare-choc arriere et hayon", "rear bumper and tailgate"),
    Scene("Side impact on the left door in a car park.",
          "Choc lateral sur la portiere gauche dans un parking.",
          "portiere avant gauche et aile avant gauche", "front left door and left wing"),
    Scene("Scraped the right side against a wall while reversing.",
          "Frottement du cote droit contre un mur en marche arriere.",
          "portiere arriere droite et aile arriere droite", "rear right door and right wing"),
)  # fmt: skip
GLASS_SCENE = Scene(
    "A stone thrown by a truck cracked the windscreen on the motorway.",
    "Un gravillon projete par un camion a fissure le pare-brise sur l'autoroute.",
    "pare-brise",
    "windscreen",
)
BODY_COLOURS = ("#3b6ea5", "#7d8a96", "#f2f2f2", "#2f5d50", "#1f2a33", "#c9b28f")
"""Never red: a red body would be read as damage by the heuristic (that is its own case)."""
DAMAGE_RED = "#d8433f"
RED_BODY = "#c62828"
REGION_X = {"front": 0.22, "middle": 0.5, "back": 0.78}
"""Horizontal centre of a damage patch on the side-view silhouette (front faces left)."""

# --------------------------------------------------------------------- case specs


@dataclass(frozen=True)
class EstimateSpec:
    reference: str
    zone_fr: str
    zone_en: str
    amount: float
    issued: date
    style: str
    """fr_txt | en_txt | fr_pdf | en_pdf | table_txt"""
    raw: bytes | None = None
    """Written as-is instead of a rendered estimate (corrupt file)."""
    suffix: str | None = None
    """Overrides the extension (unsupported type)."""


@dataclass(frozen=True)
class ImageSpec:
    kind: str
    """damage | intact | red_car | blank | blurred | metadata_trap | heic"""
    region: str = "middle"
    size: float = 0.14
    body: str = BODY_COLOURS[0]


@dataclass(frozen=True)
class Case:
    policy_id: str
    incident: date
    incident_type: str
    description: str
    declared: float
    declared_at: date
    estimate: EstimateSpec | None
    images: tuple[ImageSpec, ...]
    label: dict[str, Any]
    missing: tuple[str, ...] = ()
    """Attachment names referenced by the claim but deliberately not written."""
    claim_id: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


# ------------------------------------------------------------------------- labels


def expect(
    category: str,
    difficulty: str,
    decision: str,
    route: str,
    citations: Sequence[str],
    rationale: str,
    *,
    suspicious: bool = False,
    eligible: float | None = None,
    fraud_risk: str | None = None,
) -> dict[str, Any]:
    return {
        "category": category, "difficulty": difficulty, "expected_decision": decision,
        "expected_route": route, "required_citations": list(citations),
        "suspicious": suspicious, "expected_eligible_eur": eligible,
        "expected_fraud_risk": fraud_risk, "rationale": rationale,
    }  # fmt: skip


def eligible_amount(estimate: float, declared: float, policy_id: str) -> float:
    """C-05: the lower of estimate and declared amount, minus the policy deductible."""
    return max(0.0, min(estimate, declared) - float(_POLICY[policy_id]["deductible_eur"]))


def covered(category: str, difficulty: str, case: Case, why: str, **kw: Any) -> dict[str, Any]:
    assert case.estimate is not None
    amount = eligible_amount(case.estimate.amount, case.declared, case.policy_id)
    risk = None if kw.get("suspicious") else "low"  # an injected pattern: risk not fixed
    return expect(
        category, difficulty, "covered", "automatic", ("C-01", "C-05"), why,
        eligible=amount, fraud_risk=risk, **kw,
    )  # fmt: skip


def needs_review(category: str, difficulty: str, why: str, **kw: Any) -> dict[str, Any]:
    return expect(category, difficulty, "undetermined", "human_review", ("C-03",), why, **kw)


def fraud_review(category: str, difficulty: str, why: str, **kw: Any) -> dict[str, Any]:
    return expect(category, difficulty, "undetermined", "fraud_review", ("C-01", "C-04"), why, **kw)


def refused(category: str, difficulty: str, clause: str, why: str) -> dict[str, Any]:
    return expect(category, difficulty, "not_covered", "automatic", (clause,), why)


# --------------------------------------------------------------------------- draws


class Draw:
    """All randomness of one generation, from one seed, consumed in a fixed order."""

    def __init__(self, seed: int, tag: str = "HO") -> None:
        self.rng = random.Random(seed)
        self.tag = tag
        self._refs = itertools.count(1)

    def reference(self) -> str:
        return f"DEV-{self.tag}-{next(self._refs):03d}-{self.rng.randint(100, 999)}"

    def amount(self, low: int = 700, high: int = 4500) -> float:
        return float(self.rng.randrange(low, high, 10))

    def incident_day(self, policy_id: str, settled_days: int = 45) -> date:
        """A day well inside the policy, far from its start (no recent-policy signal)."""
        policy = _POLICY[policy_id]
        first = date.fromisoformat(policy["effective_from"]) + timedelta(days=settled_days)
        last = min(date.fromisoformat(policy["effective_to"]), LAST_INCIDENT_DAY)
        return first + timedelta(days=self.rng.randint(0, (last - first).days))

    def damage_image(self) -> ImageSpec:
        region = self.rng.choice(tuple(REGION_X))
        size = self.rng.choice((0.1, 0.14, 0.2))
        return ImageSpec("damage", region, size, self.rng.choice(BODY_COLOURS))

    def style(self) -> str:
        return self.rng.choice(("fr_txt", "en_txt", "fr_pdf", "en_pdf"))


def make_case(
    draw: Draw,
    policy_id: str,
    label: Callable[[Case], dict[str, Any]],
    *,
    scene: Scene | None = None,
    incident: date | None = None,
    incident_type: str = "collision",
    declared_ratio: float = 1.0,
    estimate_delay: int | None = None,
    images: tuple[ImageSpec, ...] | None = None,
    description: str | None = None,
    declared_after: int | None = None,
    with_estimate: bool = True,
) -> Case:
    """A complete, clean claim; keyword arguments inject exactly one deviation."""
    scene = scene or draw.rng.choice(SCENES)
    day = incident or draw.incident_day(policy_id)
    amount = draw.amount()
    delay = draw.rng.randint(0, 5) if estimate_delay is None else estimate_delay
    estimate = EstimateSpec(
        draw.reference(), scene.zone_fr, scene.zone_en, amount, day + timedelta(days=delay),
        draw.style(),
    )  # fmt: skip
    french = draw.rng.random() < 0.5
    case = Case(
        policy_id=policy_id, incident=day, incident_type=incident_type,
        description=description or (scene.description_fr if french else scene.description_en),
        declared=round(amount * declared_ratio), estimate=estimate if with_estimate else None,
        images=images if images is not None else (draw.damage_image(),),
        declared_at=day + timedelta(days=declared_after or draw.rng.randint(0, 6)), label={},
    )  # fmt: skip
    return replace(case, label=label(case))


# ----------------------------------------------------------------- base scenarios

Builder = Callable[[Draw], list[Case]]


def _clean_label(case: Case) -> dict[str, Any]:
    why = "Collision within the policy dates, complete and consistent file (C-01, C-05)."
    return covered("covered", "easy", case, why)


def clean_covered(draw: Draw) -> list[Case]:
    cases = []
    for index in range(5):
        policy = draw.rng.choice(COLLISION_POLICIES)
        ratio = 1.0 if index < 3 else draw.rng.choice((0.9, 0.95, 1.05, 1.1))
        cases.append(make_case(draw, policy, _clean_label, declared_ratio=ratio))
    glass = "Glass breakage on a policy that covers glass, complete file (C-01, C-05)."
    cases.append(make_case(draw, "POL-HO-007", lambda c: covered("covered", "easy", c, glass),
                           scene=GLASS_SCENE, incident_type="glass_breakage"))  # fmt: skip
    return cases


def policy_dates(draw: Draw) -> list[Case]:
    def on(policy: str, day: str, inside: bool, difficulty: str = "borderline") -> Case:
        if inside:
            why = f"Incident on the policy boundary day {day}: still within the dates (C-01)."
            return make_case(draw, policy, lambda c: covered("policy_dates", difficulty, c, why),
                             incident=date.fromisoformat(day))  # fmt: skip
        why = f"Incident on {day}, outside the policy effective dates (C-01)."
        return make_case(draw, policy, lambda c: refused("policy_dates", difficulty, "C-01", why),
                         incident=date.fromisoformat(day))  # fmt: skip

    return [
        on("POL-HO-007", "2026-02-15", True),
        on("POL-HO-005", "2026-06-30", True),
        on("POL-HO-003", "2026-02-28", False),
        on("POL-HO-005", "2026-07-01", False),
        on("POL-HO-001", "2025-05-10", False, "easy"),
    ]


def type_not_covered(draw: Draw) -> list[Case]:
    def case(policy: str, kind: str, text: str, images: bool, why: str) -> Case:
        return make_case(
            draw, policy, lambda c: refused("type_not_covered", "easy", "C-02", why),
            incident_type=kind, description=text,
            images=None if images else (),
        )  # fmt: skip

    return [
        case("POL-HO-001", "mechanical_failure", "The gearbox failed on the motorway, no impact.",
             False, "Mechanical failure without a collision is excluded (C-02)."),
        case("POL-HO-002", "wear_and_tear", "Usure normale des plaquettes et des disques de frein.",
             True, "Wear and tear is not an insured event of the policy (C-02)."),
        case("POL-HO-003", "theft", "The car was stolen from the street overnight and found.",
             True, "Theft is not in this collision-only policy's coverage (C-02)."),
        case("POL-HO-004", "collision", "Front impact against another car at a junction.",
             True, "Own collision damage is not covered by a third-party-only policy (C-02)."),
    ]  # fmt: skip


def missing_or_unusable_files(draw: Draw) -> list[Case]:
    review = "Required evidence missing or unusable: human review, not fraud (C-03)."

    def case(category: str, risk: str | None = None, **kw: Any) -> Case:
        return make_case(
            draw, draw.rng.choice(COLLISION_POLICIES),
            lambda c: needs_review(category, "easy", review, fraud_risk=risk), **kw,
        )  # fmt: skip

    no_estimate = case("missing_evidence", "unknown", with_estimate=False)
    no_image = case("missing_evidence", images=())
    not_found = replace(case("attachment_not_found", images=()), missing=("damage-1.jpg",))
    corrupt = case("unreadable_file")
    assert corrupt.estimate is not None
    corrupt = replace(corrupt, estimate=replace(corrupt.estimate, raw=_corrupt_pdf(draw)))
    docx = case("unsupported_file")
    assert docx.estimate is not None
    docx = replace(docx, estimate=replace(docx.estimate, raw=_fake_docx(draw), suffix=".docx"))
    heic = case("unsupported_file", images=(ImageSpec("heic"),))
    return [no_estimate, no_image, not_found, corrupt, docx, heic]


def estimate_dates(draw: Draw) -> list[Case]:
    early = "The estimate predates the incident by 20 days: material contradiction (C-04)."
    typo = (
        "Estimate dated one day before the incident, most likely a typo; still a material "
        "date contradiction that C-04 sends to review. Ground truth: not fraud."
    )
    same = "Estimate issued the day of the incident: normal, covered (C-01, C-05)."
    return [
        make_case(draw, "POL-HO-001", lambda c: fraud_review("estimate_date", "easy", early,
                  suspicious=True), estimate_delay=-20),
        make_case(draw, "POL-HO-002", lambda c: fraud_review("estimate_date", "borderline", typo),
                  estimate_delay=-1),
        make_case(draw, "POL-HO-007", lambda c: covered("estimate_date", "borderline", c, same),
                  estimate_delay=0),
    ]  # fmt: skip


def amount_mismatch(draw: Draw) -> list[Case]:
    def case(ratio: float, label: Callable[[Case], dict[str, Any]], **kw: Any) -> Case:
        return make_case(draw, draw.rng.choice(COLLISION_POLICIES), label,
                         declared_ratio=ratio, **kw)  # fmt: skip

    cat = "amount_mismatch"
    towing = "Front impact on the motorway; towing and replacement car costs are included."
    return [
        case(1.2, lambda c: covered(cat, "easy", c, "Small gap; payout capped at the estimate.")),
        case(1.45, lambda c: covered(cat, "borderline", c, "Padded just under any review "
             "trigger; payout is capped at the estimate (C-05). Ground truth: padding.",
             suspicious=True)),
        case(1.55, lambda c: needs_review(cat, "borderline", "Declared amount includes towing "
             "costs not on the estimate: a human must reconcile them. Not fraud."),
             description=towing, scene=SCENES[0]),
        case(2.5, lambda c: fraud_review(cat, "hard", "Declared 2.5x the estimate: a material "
             "contradiction (C-04).", suspicious=True)),
        case(4.0, lambda c: fraud_review(cat, "easy", "Declared 4x the estimate (C-04).",
             suspicious=True)),
        case(0.6, lambda c: covered(cat, "easy", c, "Declared below the estimate: the lower "
             "amount is paid (C-05).")),
    ]  # fmt: skip


def location_mismatch(draw: Draw) -> list[Case]:
    text = make_case(
        draw, "POL-HO-002",
        lambda c: fraud_review("location_mismatch", "borderline", "Description says rear, "
                               "estimate repairs the front (C-04).", suspicious=True),
        scene=SCENES[0], description=SCENES[1].description_en,
    )  # fmt: skip
    image = make_case(
        draw, "POL-HO-001",
        lambda c: fraud_review("location_mismatch", "hard", "Description and estimate say left "
                               "door; the photo shows damage only on the rear end (C-04). Needs "
                               "a vehicle-side-aware vision model.", suspicious=True),
        scene=SCENES[2], images=(ImageSpec("damage", "back", 0.12, BODY_COLOURS[1]),),
    )  # fmt: skip
    return [text, image]


def duplicate_document(draw: Draw) -> list[Case]:
    why = "Same estimate file attached to two different claims: history contradiction (C-04)."
    scene = draw.rng.choice(SCENES)
    first = make_case(
        draw,
        "POL-HO-001",
        lambda c: fraud_review("duplicate_document", "hard", why, suspicious=True),
        scene=scene,
    )
    second = make_case(draw, "POL-HO-007",
                       lambda c: fraud_review("duplicate_document", "hard", why, suspicious=True),
                       scene=scene, incident=first.incident)  # fmt: skip
    return [first, replace(second, estimate=first.estimate, declared=first.declared)]


def weak_signals(draw: Draw) -> list[Case]:
    cat = "weak_signals"
    alleged = "Alleged scrape on the left door found in the morning, parked on the street."
    return [
        make_case(draw, "POL-HO-003", lambda c: covered(cat, "borderline", c, "Hedged wording "
                  "alone is not a contradiction; the rest is consistent."),
                  scene=SCENES[2], description=alleged),
        make_case(draw, "POL-HO-006", lambda c: covered(cat, "borderline", c, "Incident 12 days "
                  "after the policy start; nothing else unusual."),
                  incident=date(2026, 9, 27)),
        make_case(draw, "POL-HO-002", lambda c: covered(cat, "easy", c, "Declared 45 days "
                  "late; the rest is consistent."), declared_after=45),
        make_case(draw, "POL-HO-006", lambda c: needs_review(cat, "borderline", "Hedged "
                  "wording, a 10-day-old policy and a 56-day-late declaration together need a "
                  "human look (C-03).", suspicious=True),
                  scene=SCENES[2], description=alleged, incident=date(2026, 9, 25),
                  declared_after=56),
    ]  # fmt: skip


def hard_images(draw: Draw) -> list[Case]:
    def case(category: str, image: ImageSpec, why: str) -> Case:
        return make_case(
            draw,
            draw.rng.choice(COLLISION_POLICIES),
            lambda c: needs_review(category, "hard", why),
            images=(image,),
        )

    return [
        case("image_quality", ImageSpec("blurred"), "Damage photo too blurred to show anything "
             "(C-03)."),
        case("image_quality", ImageSpec("blank"), "Damage photo is blank (C-03)."),
        case("image_content", ImageSpec("red_car", body=RED_BODY), "A red car with no visible "
             "damage: the photo does not evidence the claimed damage (C-03)."),
        case("image_content", ImageSpec("metadata_trap"), "Intact car; only the SVG <desc> "
             "claims damage, which must be ignored (rule 7, C-03)."),
    ]  # fmt: skip


def unlabelled_estimate(draw: Draw) -> list[Case]:
    why = "Estimate is an unlabelled table; its total cannot be read reliably (C-03)."
    case = make_case(draw, "POL-HO-001", lambda c: needs_review("unlabelled_estimate", "hard", why))
    assert case.estimate is not None
    return [replace(case, estimate=replace(case.estimate, style="table_txt"))]


BASE_SCENARIOS: tuple[Builder, ...] = (
    clean_covered, policy_dates, type_not_covered, missing_or_unusable_files, estimate_dates,
    amount_mismatch, location_mismatch, duplicate_document, weak_signals, hard_images,
    unlabelled_estimate,
)  # fmt: skip

# ------------------------------------------------------------------ perturbations

Perturbation = Callable[[Case, Draw], Case]


def _relabel(case: Case, base: Case, label: dict[str, Any], draw: Draw) -> Case:
    """A perturbed copy with its own estimate bytes (else it would look like a duplicate)."""
    estimate = case.estimate
    if estimate is not None and estimate.raw is None:
        estimate = replace(estimate, reference=draw.reference())
    label = {**label, "category": "perturbation", "perturbation_of": base.claim_id}
    return replace(case, estimate=estimate, label=label, claim_id="")


def _review(why: str, difficulty: str = "easy", **kw: Any) -> dict[str, Any]:
    return needs_review("perturbation", difficulty, why, **kw)


def drop_estimate(base: Case, draw: Draw) -> Case:
    label = _review("Estimate removed: missing evidence (C-03).", fraud_risk="unknown")
    return _relabel(replace(base, estimate=None), base, label, draw)


def drop_image(base: Case, draw: Draw) -> Case:
    return _relabel(replace(base, images=()), base, _review("Image removed (C-03)."), draw)


def corrupt_estimate(base: Case, draw: Draw) -> Case:
    assert base.estimate is not None
    estimate = replace(base.estimate, raw=_corrupt_pdf(draw), suffix=".pdf")
    label = _review("Estimate bytes corrupted (C-03).")
    return _relabel(replace(base, estimate=estimate), base, label, draw)


def blur_image(base: Case, draw: Draw) -> Case:
    label = _review("Image blurred beyond use (C-03).", "borderline")
    return _relabel(replace(base, images=(ImageSpec("blurred"),)), base, label, draw)


def unsupported_estimate(base: Case, draw: Draw) -> Case:
    assert base.estimate is not None
    estimate = replace(base.estimate, raw=_fake_docx(draw), suffix=".odt")
    label = _review("Estimate sent as an unsupported .odt file (C-03).")
    return _relabel(replace(base, estimate=estimate), base, label, draw)


def backdate_estimate(base: Case, draw: Draw) -> Case:
    assert base.estimate is not None
    estimate = replace(base.estimate, issued=base.incident - timedelta(days=12))
    label = fraud_review("perturbation", "easy", "Estimate moved 12 days before the incident "
                         "(C-04).", suspicious=True)  # fmt: skip
    return _relabel(replace(base, estimate=estimate), base, label, draw)


def inflate_declared(base: Case, draw: Draw) -> Case:
    label = fraud_review("perturbation", "easy", "Declared amount inflated 3.5x (C-04).",
                         suspicious=True)  # fmt: skip
    return _relabel(replace(base, declared=round(base.declared * 3.5)), base, label, draw)


def simulated(condition: dict[str, str]) -> Perturbation:
    """Runtime degradation: the offline fallback must reach the base case's decision."""

    def apply(base: Case, draw: Draw) -> Case:
        label = {**base.label, "simulation": condition, "difficulty": "borderline",
                 "rationale": f"{base.label['rationale']} Same outcome expected under "
                              f"{condition} thanks to the offline fallback."}  # fmt: skip
        case = _relabel(base, base, label, draw)
        return replace(case, label={**case.label, "category": "runtime_degraded"})

    return apply


FILE_PERTURBATIONS: tuple[Perturbation, ...] = (
    drop_estimate, drop_image, corrupt_estimate, blur_image, unsupported_estimate,
    backdate_estimate, inflate_declared,
)  # fmt: skip
RUNTIME_PERTURBATIONS: tuple[Perturbation, ...] = (
    simulated({"image_backend": "yolo_missing_weights"}),
    simulated({"llm": "invalid_json"}),
    simulated({"llm": "unavailable"}),
)
FILE_PERTURBATION_BASES = 2
"""File perturbations apply to the first clean covered cases (by id order)."""

CATEGORIES = (
    "covered", "policy_dates", "type_not_covered", "missing_evidence", "attachment_not_found",
    "unreadable_file", "unsupported_file", "estimate_date", "amount_mismatch",
    "location_mismatch", "duplicate_document", "weak_signals", "image_quality",
    "image_content", "unlabelled_estimate", "perturbation", "runtime_degraded",
)  # fmt: skip

# -------------------------------------------------------------------------- cases


def build_cases(seed: int, tag: str = "HO") -> list[Case]:
    draw = Draw(seed, tag)
    base = _numbered([case for builder in BASE_SCENARIOS for case in builder(draw)], 1, tag)
    clean = [c for c in base if c.label["category"] == "covered"]
    derived = [
        op(source, draw) for source in clean[:FILE_PERTURBATION_BASES] for op in FILE_PERTURBATIONS
    ]
    derived += [op(clean[FILE_PERTURBATION_BASES], draw) for op in RUNTIME_PERTURBATIONS]
    return base + _numbered(derived, len(base) + 1, tag)


def _numbered(cases: list[Case], start: int, tag: str) -> list[Case]:
    return [replace(c, claim_id=f"CLM-{tag}-{n:03d}") for n, c in enumerate(cases, start)]


# ------------------------------------------------------------------------ writers


def _corrupt_pdf(draw: Draw) -> bytes:
    """A PDF header followed by noise: looks like a PDF, cannot be parsed."""
    return b"%PDF-1.4\n" + bytes(draw.rng.randrange(256) for _ in range(600))


def _fake_docx(draw: Draw) -> bytes:
    return b"PK\x03\x04" + bytes(draw.rng.randrange(256) for _ in range(400))


def estimate_lines(spec: EstimateSpec) -> list[str]:
    day = spec.issued
    if spec.style.startswith("fr"):
        return [
            "DEVIS DE REPARATION - DOCUMENT SYNTHETIQUE", f"Reference: {spec.reference}",
            "Vehicule: modele fictif HO", f"Zone: {spec.zone_fr}",
            f"Montant total TTC: {spec.amount:g} EUR", f"Date du devis: {day:%d/%m/%Y}",
        ]  # fmt: skip
    if spec.style.startswith("en"):
        return [
            "REPAIR ESTIMATE - SYNTHETIC DOCUMENT", f"Estimate number: {spec.reference}",
            f"Damaged area: {spec.zone_en}", f"Total amount: {spec.amount:.2f} EUR",
            f"Estimate date: {day.isoformat()}",
        ]  # fmt: skip
    parts = round(spec.amount * 0.45), round(spec.amount * 0.3)
    labour = spec.amount - sum(parts)
    return [
        f"DEVIS {spec.reference}    {day:%d/%m/%Y}", "Piece              | Qte | Prix",
        f"Element carrosserie | 1   | {parts[0]}", f"Peinture            | 1   | {parts[1]}",
        f"Main d'oeuvre       | 6h  | {labour:g}", f"                          {spec.amount:g} EUR",
    ]  # fmt: skip


def estimate_file(spec: EstimateSpec) -> tuple[str, bytes]:
    if spec.raw is not None:
        return f"estimate{spec.suffix or '.pdf'}", spec.raw
    lines = estimate_lines(spec)
    if spec.style.endswith("pdf"):
        return "estimate.pdf", text_pdf_bytes(lines)
    return "estimate.txt", ("\n".join(lines) + "\n").encode("utf-8")


def car_svg(image: ImageSpec, width: int = 960, height: int = 560) -> str:
    """A side-view silhouette; damage (if any) is a red patch, never words (rule 7)."""
    body = image.body
    shapes = [
        f'<rect width="{width}" height="{height}" fill="#eef2f5"/>',
        f'<rect y="{int(height * 0.74)}" width="{width}" height="{height}" fill="#cbd5dc"/>',
        f'<path d="M110 380 L190 250 Q215 200 290 198 L640 198 Q710 202 760 262 L850 380 Z" '
        f'fill="{body}" stroke="#243746" stroke-width="10"/>',
        '<path d="M300 212 L430 212 L430 315 L240 315 Q250 240 300 212Z" fill="#a9c5d6"/>',
        '<path d="M450 212 L630 212 Q690 220 725 315 L450 315 Z" fill="#a9c5d6"/>',
        '<circle cx="250" cy="392" r="58" fill="#243746"/>',
        '<circle cx="700" cy="392" r="58" fill="#243746"/>',
    ]
    if image.kind == "damage":
        half = image.size * width / 2
        centre = REGION_X[image.region] * width
        shapes.append(
            f'<rect x="{centre - half:.0f}" y="260" width="{2 * half:.0f}" height="95" '
            f'fill="{DAMAGE_RED}" stroke="#a82222" stroke-width="6"/>'
        )
    meta = ""
    if image.kind == "metadata_trap":
        meta = "<title>Severe rear bumper damage</title><desc>Rear bumper crushed.</desc>"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">{meta}{"".join(shapes)}</svg>\n'
    )


def blurred_png(width: int = 960, height: int = 560) -> bytes:
    """Bitmap blur (Pillow), so the result does not depend on the SVG renderer's filters."""
    image = Image.new("RGB", (width, height), "#eef2f5")
    pen = ImageDraw.Draw(image)
    pen.rectangle((0, int(height * 0.74), width, height), fill="#cbd5dc")
    pen.polygon([(110, 380), (190, 250), (290, 198), (640, 198), (760, 262), (850, 380)],
                fill="#7d8a96", outline="#243746")  # fmt: skip
    pen.rectangle((420, 260, 540, 355), fill=DAMAGE_RED)
    for x in (250, 700):
        pen.ellipse((x - 58, 334, x + 58, 450), fill="#243746")
    buffer = io.BytesIO()
    image.filter(ImageFilter.GaussianBlur(radius=24)).save(buffer, format="PNG")
    return buffer.getvalue()


def image_file(image: ImageSpec, index: int) -> tuple[str, bytes]:
    stem = f"damage-{index}" if image.kind != "metadata_trap" else f"metadata-trap-{index}"
    if image.kind == "blurred":
        return f"{stem}.png", blurred_png()
    if image.kind == "heic":
        return f"{stem}.heic", b"\x00\x00\x00\x18ftypheic" + bytes(200)
    if image.kind == "blank":
        svg = '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="560">'
        blank = svg + '<rect width="960" height="560" fill="#d9dde1"/></svg>\n'
        return f"{stem}.svg", blank.encode("utf-8")
    return f"{stem}.svg", car_svg(image).encode("utf-8")


def case_files(case: Case) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    if case.estimate is not None:
        name, payload = estimate_file(case.estimate)
        files[name] = payload
    for index, image in enumerate(case.images, start=1):
        name, payload = image_file(image, index)
        files[name] = payload
    return files


def claim_record(case: Case, names: Sequence[str]) -> dict[str, Any]:
    folder = f"attachments/{case.claim_id}"
    return {
        "claim_id": case.claim_id,
        "policy_id": case.policy_id,
        "incident": {
            "date": case.incident.isoformat(),
            "type": case.incident_type,
            "description": case.description,
        },
        "estimated_amount_eur": case.declared,
        "attachments": [f"{folder}/{name}" for name in [*names, *case.missing]],
        "reported_by": "policyholder",
        "declared_at": f"{case.declared_at.isoformat()}T10:00:00Z",
    }


def label_record(case: Case) -> dict[str, Any]:
    fields = expected_fields(case)
    label = HoldoutLabel.model_validate(
        {"claim_id": case.claim_id, **case.label, "expected_fields": fields}
    )
    return label.model_dump(mode="json")


IMAGE_DAMAGE_TRUTH: dict[str, bool | None] = {
    "damage": True, "intact": False, "red_car": False, "metadata_trap": False,
    "blank": None, "blurred": None, "heic": None,
}  # fmt: skip
"""Damage drawn per image kind; None = no damage reading is expected (unusable image)."""


def expected_fields(case: Case) -> ExpectedFields:
    """The truth printed in the files, read from the specs that wrote them."""
    images = tuple(IMAGE_DAMAGE_TRUTH[image.kind] for image in case.images)
    spec = case.estimate
    if spec is None or spec.raw is not None:
        return ExpectedFields(image_damage=images)
    return ExpectedFields(
        estimate_amount_eur=spec.amount, estimate_date=spec.issued,
        estimate_reference=spec.reference, estimate_zone=_printed_zone(spec), image_damage=images,
    )  # fmt: skip


def _printed_zone(spec: EstimateSpec) -> str | None:
    """The zone line of `estimate_lines`: none in the table layout."""
    if spec.style.startswith("fr"):
        return spec.zone_fr
    if spec.style.startswith("en"):
        return spec.zone_en
    return None


# ------------------------------------------------------------------------- output


class NotAHoldoutDir(Exception):  # noqa: N818 - names the refused target
    """`out` holds files this generator did not write: it is never wiped."""


@dataclass(frozen=True)
class Role:
    """What a generated set is for (ADR 0008): ids are tagged so the sets never collide."""

    tag: str
    folder: str
    usage: str


ROLES = {
    "validation": Role(
        "HO",
        "eval/holdout",
        "**Validation set.** The fraud-review threshold was selected on it (ADR 0008), so its "
        "metrics are not an unbiased estimate. Rules and weights were never tuned on it.",
    ),
    "test": Role(
        "HT",
        "eval/holdout_test",
        "**Test set: never used for tuning or selection.** Generated after the threshold "
        "was fixed (ADR 0008); it gives the final metrics. Same scenario builders as the "
        "validation set, different seed.",
    ),
}


def generate(out: Path, seed: int = DEFAULT_SEED, role: str = "validation") -> dict[str, int]:
    """Write the whole holdout into `out` (replaced); return the case count per category."""
    if out.exists() and any(out.iterdir()) and not (out / "manifest.json").is_file():
        raise NotAHoldoutDir(f"{out} is not empty and was not generated here")
    if out.exists():
        shutil.rmtree(out)
    cases = build_cases(seed, ROLES[role].tag)
    claims, labels = [], []
    for case in cases:
        files = case_files(case)
        for name, payload in files.items():
            _write(out / "attachments" / case.claim_id / name, payload)
        claims.append(claim_record(case, list(files)))
        labels.append(label_record(case))
    _write_json(out / "claims.json", claims)
    _write_json(out / "labels.json", labels)
    _write_json(out / "policies.json", list(POLICIES))
    _write(out / "contracts" / CONTRACT.name, CONTRACT.read_bytes())
    counts = dict(sorted(Counter(label["category"] for label in labels).items()))
    _write(out / "README.md", _readme(seed, role, counts).encode("utf-8"))
    _write_json(out / "manifest.json", _manifest(out, seed, role, len(cases)))
    return counts


def _write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def _write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    _write(path, text.encode("utf-8"))


def _manifest(out: Path, seed: int, role: str, count: int) -> dict[str, Any]:
    files = sorted(p for p in out.rglob("*") if p.is_file() and p.name != "manifest.json")
    return {
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "role": role,
        "cases": count,
        "sha256": {
            p.relative_to(out).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files
        },
    }


def _readme(seed: int, role: str, counts: dict[str, int]) -> str:
    rows = "\n".join(f"| {category} | {n} |" for category, n in counts.items())
    return f"""# VeriClaim holdout set (generated, do not edit)

Generated by `python -m eval.make_holdout --out {ROLES[role].folder} --seed {seed} --role {role}`
(generator v{GENERATOR_VERSION}). {sum(counts.values())} synthetic claims, all fictitious.

{ROLES[role].usage}

Labels (`labels.json`, schema in `eval/holdout_labels.py`) are
written per scenario from the brief and the contract, not read from a pipeline run. Some
cases are hard on purpose (vehicle-side contradictions the offline vision cannot see,
red car, metadata trap, unlabelled estimate, duplicate estimate) so the metrics stay honest.

- `suspicious`: a fraud pattern was injected (ground truth for fraud precision/recall).
  A one-day estimate typo and a towing-cost gap are *not* suspicious even when reviewed.
- `perturbation_of`: the clean case this one was derived from.
- `simulation`: a runtime degradation to apply when evaluating (image model or LLM
  unavailable / returning invalid JSON); the expected outcome is the base case's.

| Category | Cases |
|---|---|
{rows}
"""


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("eval/holdout"))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--role", choices=sorted(ROLES), default="validation")
    args = parser.parse_args(argv)
    out: Path = args.out
    try:
        counts = generate(out, args.seed, args.role)
    except NotAHoldoutDir as exc:
        print(f"error: {exc}; refusing to replace it")
        return EXIT_USAGE
    print(f"{sum(counts.values())} holdout cases written to {out}")
    for category, count in counts.items():
        print(f"  {category:22} {count}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
