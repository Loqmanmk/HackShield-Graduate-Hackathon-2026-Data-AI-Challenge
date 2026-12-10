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


class AttachmentAgent(BaseAgent[ClaimContext]):
    name = "attachment_agent"

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or Settings()

    def _extract(self, source: ClaimContext) -> Extraction:
        evidences: list[Evidence] = []
        for attachment in source.attachments_of("image"):
            evidence_id = self._unique_id(file_slug(attachment.path.stem), evidences)
            evidences.append(self._presence(evidence_id, attachment))
        return Extraction(evidences=evidences)

    @staticmethod
    def _unique_id(slug: str, taken: list[Evidence]) -> str:
        """Same file name twice (different folders) -> `-2`, `-3`: ids must stay unique."""
        used = {e.evidence_id for e in taken}
        candidate, counter = f"ev-img-{slug}-attachment", 1
        while candidate in used:
            counter += 1
            candidate = f"ev-img-{slug}-{counter}-attachment"
        return candidate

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
