"""Rasterize images and detect damage from PIXELS with a pluggable backend.

SVG <title>/<desc>/<text> content is never used as vision output: those elements are
stripped before rendering, and title/desc are only kept as clearly labelled
`source_metadata` (vision/raster.py).

Per image (slug shared with the attachment agent's `ev-img-<slug>-attachment`):
- usable  -> `ev-img-<slug>-quality` (measured) + `ev-img-<slug>-damage` (backend reading)
- unusable (tiny, flat, blurry, corrupt) -> `ev-img-<slug>-unreadable` + a `low_quality`
  error, so the arbiter sends the claim to human review (C-03) instead of trusting it.
- no SVG library installed -> `extraction_failed` only: a setup problem is not a bad photo.

Design: Template Method (`BaseAgent.run` owns timing and error capture) with the backend
and SVG renderer injected (Strategy, Dependency Inversion). Each image is isolated: one
failing image never hides the others.
"""

from __future__ import annotations

import logging

from vericlaim.agents.attachment_agent import image_slugs
from vericlaim.agents.base import BaseAgent, Extraction
from vericlaim.config import Settings
from vericlaim.errors import ErrorState
from vericlaim.intake import ClaimContext, ResolvedAttachment
from vericlaim.schemas import Evidence, PipelineError
from vericlaim.vision.backends import DamagePrediction, ImageBackend, build_backend
from vericlaim.vision.quality import QualityReport, assess_quality
from vericlaim.vision.raster import (
    Raster,
    RasterError,
    RendererUnavailable,
    SvgRenderer,
    default_svg_renderer,
    load_raster,
)

logger = logging.getLogger(__name__)


class ImageAgent(BaseAgent[ClaimContext]):
    name = "image_agent"

    def __init__(
        self,
        settings: Settings | None = None,
        backend: ImageBackend | None = None,
        svg_renderer: SvgRenderer | None = None,
    ) -> None:
        self._settings = settings or Settings()
        self._backend = backend or build_backend(self._settings)
        self._renderer = svg_renderer or default_svg_renderer()

    def _extract(self, source: ClaimContext) -> Extraction:
        evidences: list[Evidence] = []
        errors: list[PipelineError] = []
        for slug, attachment in image_slugs(source.attachments_of("image")):
            result = self._analyse(slug, attachment)
            evidences += result.evidences
            errors += result.errors
        return Extraction(evidences=evidences, errors=errors)

    # --------------------------------------------------------------- one image

    def _analyse(self, slug: str, attachment: ResolvedAttachment) -> Extraction:
        name = attachment.path.name
        try:
            raster = load_raster(attachment.path, self._settings.image_max_side_px, self._renderer)
        except RendererUnavailable as exc:
            return Extraction(errors=[self._error(ErrorState.EXTRACTION_FAILED, name, str(exc))])
        except RasterError as exc:
            return self._unreadable(slug, attachment, [str(exc)])
        report = assess_quality(raster.pixels, self._settings)
        if not report.ok:
            return self._unreadable(slug, attachment, list(report.problems), report)
        quality = self._quality(slug, attachment, raster, report)
        try:
            prediction = self._backend.predict(raster.pixels)
        except Exception as exc:  # a model crash loses this image's reading, not the claim
            logger.exception("backend %s failed on %s", self._backend.name, name)
            error = self._error(ErrorState.EXTRACTION_FAILED, name, f"{type(exc).__name__}: {exc}")
            return Extraction(evidences=[quality], errors=[error])
        return Extraction(evidences=[quality, self._damage(slug, attachment, prediction)])

    # --------------------------------------------------------------- evidences

    def _quality(
        self, slug: str, attachment: ResolvedAttachment, raster: Raster, report: QualityReport
    ) -> Evidence:
        attributes: dict[str, object] = {
            "file": attachment.path.name,
            "width": report.width,
            "height": report.height,
            "contrast": round(report.contrast, 2),
            "sharpness": round(report.sharpness, 2),
            "renderer": raster.renderer,
            "usable": True,
        }
        if raster.source_metadata:
            attributes["source_metadata"] = raster.source_metadata
        return Evidence(
            evidence_id=f"ev-img-{slug}-quality",
            source_type="image",
            source_ref=attachment.declared_path,
            claim=f"Image {attachment.path.name} is usable for analysis "
            f"({report.width}x{report.height} px, sharp enough, not empty).",
            confidence=self._settings.image_quality_confidence,
            attributes=attributes,
        )

    def _damage(
        self, slug: str, attachment: ResolvedAttachment, prediction: DamagePrediction
    ) -> Evidence:
        attributes = prediction.model_dump(exclude={"zone_tags"})
        attributes["file"] = attachment.path.name
        if prediction.zone_tags:  # only a vehicle-relative location becomes a zone fact
            attributes["zone_tags"] = list(prediction.zone_tags)
        return Evidence(
            evidence_id=f"ev-img-{slug}-damage",
            source_type="image",
            source_ref=attachment.declared_path,
            claim=_describe(attachment.path.name, prediction),
            confidence=prediction.confidence,
            attributes=attributes,
            extractor=f"{self.name}/{prediction.backend}",
        )

    def _unreadable(
        self,
        slug: str,
        attachment: ResolvedAttachment,
        problems: list[str],
        report: QualityReport | None = None,
    ) -> Extraction:
        name = attachment.path.name
        attributes: dict[str, object] = {"file": name, "usable": False, "problems": problems}
        if report is not None:
            attributes.update(width=report.width, height=report.height)
        evidence = Evidence(
            evidence_id=f"ev-img-{slug}-unreadable",
            source_type="image",
            source_ref=attachment.declared_path,
            claim=f"Image {name} was provided but is not usable: {'; '.join(problems)}.",
            confidence=self._settings.image_unreadable_confidence,
            attributes=attributes,
        )
        error = self._error(ErrorState.LOW_QUALITY, name, "; ".join(problems))
        return Extraction(evidences=[evidence], errors=[error])

    def _error(self, state: ErrorState, file_name: str, message: str) -> PipelineError:
        return PipelineError(step=self.name, state=state, message=f"{file_name}: {message}")


def _describe(file_name: str, prediction: DamagePrediction) -> str:
    """One readable sentence; says how strong the reading is and where it came from."""
    origin = f"{prediction.backend} backend" + (", weak" if prediction.weak else "")
    if not prediction.damage_present:
        return f"Pixel analysis of {file_name} ({origin}) found no visible damage."
    kinds = ", ".join(prediction.damage_types) or "unknown"
    where = f" in the {prediction.frame_region} of the frame" if prediction.frame_region else ""
    return (
        f"Pixel analysis of {file_name} ({origin}) found {prediction.severity} damage "
        f"(type: {kinds}){where}."
    )
