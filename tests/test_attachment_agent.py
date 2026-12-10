"""Attachment agent: records that an image file was provided, never what it shows."""

from __future__ import annotations

import re
from pathlib import Path

from tests.conftest import CLAIMS, POLICIES, SAMPLE_TXT, base_claim, write_claim_dir
from vericlaim.agents.attachment_agent import AttachmentAgent
from vericlaim.agents.base import Agent
from vericlaim.intake import ClaimContext, load_claim
from vericlaim.schemas import EVIDENCE_ID_PATTERN

SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4">'
    b"<title>Front bumper crushed</title><desc>severe front damage</desc></svg>"
)


def test_is_an_agent() -> None:
    assert isinstance(AttachmentAgent(), Agent)


def test_one_presence_evidence_per_image() -> None:
    result = AttachmentAgent().run(load_claim(CLAIMS, POLICIES, index=0))
    assert result.errors == []
    assert [e.evidence_id for e in result.evidences] == ["ev-img-damage-left-side-attachment"]
    evidence = result.evidences[0]
    assert re.fullmatch(EVIDENCE_ID_PATTERN, evidence.evidence_id)
    assert evidence.source_type == "image"
    assert evidence.attributes["analysed"] is False
    assert evidence.attributes["file"] == "damage-left-side.svg"
    assert len(evidence.attributes["sha256"]) == 64
    assert "zone_tags" not in evidence.attributes  # presence is not a damage location
    assert "not analysed" in evidence.claim


def test_svg_text_is_never_read_as_vision(tmp_path: Path) -> None:
    """Rule 7: <title>/<desc> must not leak into the evidence."""
    claim = base_claim(attachments=["Photo 1.SVG"])
    ctx = load_claim(write_claim_dir(tmp_path, claim, files={"Photo 1.SVG": SVG}), POLICIES)
    (evidence,) = AttachmentAgent().run(ctx).evidences
    assert evidence.evidence_id == "ev-img-photo-1-attachment"
    dumped = evidence.model_dump_json().lower()
    assert "bumper" not in dumped
    assert "front" not in dumped


def test_documents_and_missing_files_are_ignored(tmp_path: Path) -> None:
    claim = base_claim(attachments=["gone.svg", "repair-estimate.txt"])
    ctx = load_claim(write_claim_dir(tmp_path, claim, copies=[SAMPLE_TXT]), POLICIES)
    assert AttachmentAgent().run(ctx).evidences == []


def test_unusable_claim_yields_nothing() -> None:
    assert AttachmentAgent().run(ClaimContext(source_ref="x#")).evidences == []


def test_two_images_with_the_same_stem_get_distinct_ids(tmp_path: Path) -> None:
    claim = base_claim(attachments=["a/damage.svg", "b/damage.svg"])
    folder = tmp_path / "claim"
    for sub in ("a", "b"):
        (folder / sub).mkdir(parents=True)
        (folder / sub / "damage.svg").write_bytes(SVG)
    ctx = load_claim(write_claim_dir(folder, claim), POLICIES)
    ids = [e.evidence_id for e in AttachmentAgent().run(ctx).evidences]
    assert ids == ["ev-img-damage-attachment", "ev-img-damage-2-attachment"]
