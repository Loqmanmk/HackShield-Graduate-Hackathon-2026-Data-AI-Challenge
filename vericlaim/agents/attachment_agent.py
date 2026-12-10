"""Image attachments -> `ev-img-<file>-attachment` presence evidences.

Records only that an image file was provided (name + sha256), so the arbiter can tell
"no damage image" (C-03) from "image provided". It never claims what the image shows: no
zone tags, `analysed: False`, and the SVG text (<title>/<desc>) is never read (rule 7).
The real pixel analysis is the image agent's job (Phase 7) and adds its own evidences.
"""

from __future__ import annotations

import re

from vericlaim.agents.base import BaseAgent, Extraction
from vericlaim.config import Settings
from vericlaim.intake import ClaimContext, ResolvedAttachment
from vericlaim.schemas import Evidence

_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")


def file_slug(stem: str) -> str:
    """'Photo 1' -> 'photo-1': a readable, id-safe fragment of the file name."""
    return _NON_SLUG_RE.sub("-", stem.lower()).strip("-") or "image"


def image_slugs(attachments: list[ResolvedAttachment]) -> list[tuple[str, ResolvedAttachment]]:
    """One unique slug per image; the same file name twice (other folders) -> `-2`, `-3`.

    Shared with the image agent, so a file's presence and analysis evidences carry the
    same `ev-img-<slug>-` prefix.
    """
    used: set[str] = set()
    pairs = []
    for attachment in attachments:
        base = file_slug(attachment.path.stem)
        slug, counter = base, 1
        while slug in used:
            counter += 1
            slug = f"{base}-{counter}"
        used.add(slug)
        pairs.append((slug, attachment))
    return pairs


class AttachmentAgent(BaseAgent[ClaimContext]):
    name = "attachment_agent"

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or Settings()

    def _extract(self, source: ClaimContext) -> Extraction:
        evidences = [
            self._presence(f"ev-img-{slug}-attachment", attachment)
            for slug, attachment in image_slugs(source.attachments_of("image"))
        ]
        return Extraction(evidences=evidences)

    def _presence(self, evidence_id: str, attachment: ResolvedAttachment) -> Evidence:
        name = attachment.path.name
        return Evidence(
            evidence_id=evidence_id,
            source_type="image",
            source_ref=attachment.declared_path,
            claim=f"Damage image {name} was provided (file present, content not analysed).",
            confidence=self._settings.attachment_confidence,
            attributes={"file": name, "sha256": attachment.sha256, "analysed": False},
        )
