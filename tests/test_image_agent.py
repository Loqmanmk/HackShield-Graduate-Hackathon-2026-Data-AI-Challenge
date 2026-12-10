"""Image agent: pixel evidences, quality gate, isolation, and rule 7 (no SVG text as vision)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from tests.conftest import CLAIMS, POLICIES, SAMPLE_DIR, base_claim, write_claim_dir
from vericlaim.agents.attachment_agent import AttachmentAgent
from vericlaim.agents.base import Agent, AgentResult
from vericlaim.agents.image_agent import ImageAgent
from vericlaim.errors import ErrorState
from vericlaim.intake import load_claim
from vericlaim.schemas import EVIDENCE_ID_PATTERN
from vericlaim.vision.raster import RendererUnavailable

LEFT_SVG = (SAMPLE_DIR / "damage-left-side.svg").read_text(encoding="utf-8")
FRONT_SVG = (SAMPLE_DIR / "damage-front-bumper.svg").read_text(encoding="utf-8")
TITLE_DESC_RE = re.compile(r"<title.*?</desc>", re.S)


def run_on(tmp_path: Path, files: dict[str, bytes], agent: ImageAgent | None = None) -> AgentResult:
    claim = base_claim(attachments=list(files))
    ctx = load_claim(write_claim_dir(tmp_path, claim, files=files), POLICIES)
    return (agent or ImageAgent()).run(ctx)


def by_id(result: AgentResult) -> dict[str, Any]:
    return {e.evidence_id: e for e in result.evidences}


def png_bytes(tmp_path: Path, size: tuple[int, int]) -> bytes:
    path = tmp_path / "tmp.png"
    noise = np.random.default_rng(0).integers(0, 255, (size[1], size[0], 3), dtype=np.uint8)
    Image.fromarray(noise).save(path)
    return path.read_bytes()


def test_is_an_agent() -> None:
    assert isinstance(ImageAgent(), Agent)


def test_public_case_image_gets_quality_and_damage_evidences() -> None:
    result = ImageAgent().run(load_claim(CLAIMS, POLICIES, index=0))
    assert result.errors == []
    evidences = by_id(result)
    assert list(evidences) == [
        "ev-img-damage-left-side-quality",
        "ev-img-damage-left-side-damage",
    ]
    assert all(re.fullmatch(EVIDENCE_ID_PATTERN, i) for i in evidences)
    damage = evidences["ev-img-damage-left-side-damage"]
    assert damage.attributes["damage_present"] is True
    assert damage.attributes["weak"] is True
    assert damage.extractor == "image_agent/heuristic"
    assert "zone_tags" not in damage.attributes  # no vehicle side claimed from pixels
    assert "fraud" not in damage.claim.lower()


def test_ids_share_the_attachment_agent_slug() -> None:
    ctx = load_claim(CLAIMS, POLICIES, index=0)
    (presence,) = AttachmentAgent().run(ctx).evidences
    prefix = presence.evidence_id.removesuffix("-attachment")
    assert all(e.evidence_id.startswith(prefix) for e in ImageAgent().run(ctx).evidences)


# ------------------------------------------------------------------------- rule 7


def test_rewriting_title_and_desc_changes_nothing(tmp_path: Path) -> None:
    lying = TITLE_DESC_RE.sub(
        "<title>Rear crushed</title><desc>severe rear damage</desc>", LEFT_SVG
    )
    result = run_on(tmp_path, {"true.svg": LEFT_SVG.encode(), "lying.svg": lying.encode()})
    evidences = by_id(result)
    keys = ("damage_present", "severity", "frame_region", "damage_types", "confidence")
    true_damage = evidences["ev-img-true-damage"].attributes
    lying_damage = evidences["ev-img-lying-damage"].attributes
    assert {k: true_damage[k] for k in keys} == {k: lying_damage[k] for k in keys}


def test_desc_claiming_damage_on_an_intact_car_is_ignored(tmp_path: Path) -> None:
    lying = TITLE_DESC_RE.sub(
        "<title>Door smashed</title><desc>severe damage on the left door</desc>", FRONT_SVG
    )
    result = run_on(tmp_path, {"photo.svg": lying.encode()})
    damage = by_id(result)["ev-img-photo-damage"]
    assert damage.attributes["damage_present"] is False
    assert "door" not in damage.model_dump_json().lower()
    quality = by_id(result)["ev-img-photo-quality"]  # the text only survives as labelled metadata
    assert quality.attributes["source_metadata"]["desc"] == "severe damage on the left door"
    assert "never used for prediction" in quality.attributes["source_metadata"]["note"]


# ------------------------------------------------------------------- degradation


def test_tiny_image_is_low_quality(tmp_path: Path) -> None:
    result = run_on(tmp_path, {"tiny.png": png_bytes(tmp_path, (30, 30))})
    assert list(by_id(result)) == ["ev-img-tiny-unreadable"]
    assert result.errors[0].state == ErrorState.LOW_QUALITY
    assert "too small" in result.errors[0].message


def test_corrupt_image_is_unreadable(tmp_path: Path) -> None:
    result = run_on(tmp_path, {"photo.jpg": b"garbage"})
    assert list(by_id(result)) == ["ev-img-photo-unreadable"]
    assert result.errors[0].state == ErrorState.LOW_QUALITY


def test_one_bad_image_does_not_hide_the_good_one(tmp_path: Path) -> None:
    files = {"good.svg": LEFT_SVG.encode(), "bad.jpg": b"garbage"}
    ids = list(by_id(run_on(tmp_path, files)))
    assert ids == ["ev-img-good-quality", "ev-img-good-damage", "ev-img-bad-unreadable"]


class MissingRenderer:
    name = "missing"

    def render(self, markup: str) -> bytes:
        raise RendererUnavailable("no SVG renderer installed")


def test_missing_renderer_is_a_setup_error_not_a_bad_photo(tmp_path: Path) -> None:
    agent = ImageAgent(svg_renderer=MissingRenderer())
    result = run_on(tmp_path, {"photo.svg": LEFT_SVG.encode()}, agent)
    assert result.evidences == []  # no "-unreadable": the photo itself was never judged
    assert result.errors[0].state == ErrorState.EXTRACTION_FAILED


class CrashingBackend:
    name = "crashing"

    def predict(self, pixels: np.ndarray) -> Any:
        raise RuntimeError("CUDA out of memory")


def test_backend_crash_keeps_the_quality_evidence(tmp_path: Path) -> None:
    result = run_on(
        tmp_path, {"photo.svg": LEFT_SVG.encode()}, ImageAgent(backend=CrashingBackend())
    )
    assert list(by_id(result)) == ["ev-img-photo-quality"]
    assert result.errors[0].state == ErrorState.EXTRACTION_FAILED
    assert "CUDA" in result.errors[0].message
