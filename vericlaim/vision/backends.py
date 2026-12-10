"""Damage-detection backends: pixels in, a validated `DamagePrediction` out.

Design: Strategy + Factory/Registry. Every backend implements `ImageBackend.predict` and is
interchangeable (Liskov). `build_backend` picks one by name from `Settings.image_backend`;
a backend that cannot load (no weights, library missing, not implemented yet) degrades to
the heuristic one, which acts as the Null Object of the offline mode. The fallback is never
silent: it is logged and written on every prediction (`fallback_reason`).

Location honesty: a detector sees *where in the frame* the damage is, not which side of the
vehicle (the left of a photo is the car's right when it is seen from the front). Backends
here therefore fill `frame_region` and leave the vehicle-relative `zone_tags` empty; only a
backend that can state the vehicle side may set them (ADR 0005).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, Protocol

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field

from vericlaim.config import Settings
from vericlaim.vision.raster import Pixels

logger = logging.getLogger(__name__)

Severity = Literal["none", "minor", "moderate", "severe"]
FrameRegion = Literal["left", "center", "right"]
Mask = NDArray[np.bool_]


class DamagePrediction(BaseModel):
    """One backend's reading of one image. Untrusted backends are validated through it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    damage_present: bool
    damage_types: tuple[str, ...] = ()
    severity: Severity
    frame_region: FrameRegion | None = None
    """Horizontal position of the damage in the photo, not on the vehicle."""
    zone_tags: tuple[str, ...] = ()
    """Vehicle-relative zones (zones.py vocabulary); empty unless the backend knows the view."""
    confidence: float = Field(ge=0, le=1)
    backend: str = Field(min_length=1)
    weak: bool
    """True for the heuristic: a colour rule, not a trained model."""
    detections: int = Field(default=0, ge=0)
    fallback_reason: str | None = None


class ImageBackend(Protocol):
    @property
    def name(self) -> str: ...

    def predict(self, pixels: Pixels) -> DamagePrediction: ...


# ------------------------------------------------------------------- shared measures


def severity_for(area_fraction: float, settings: Settings) -> Severity:
    if area_fraction <= 0:
        return "none"
    if area_fraction >= settings.image_severity_severe_fraction:
        return "severe"
    if area_fraction >= settings.image_severity_moderate_fraction:
        return "moderate"
    return "minor"


def frame_region(mask: Mask) -> FrameRegion | None:
    """Thirds of the frame width, from the centroid of the damaged pixels."""
    columns = np.nonzero(mask)[1]
    if columns.size == 0:
        return None
    centre = float(columns.mean()) / mask.shape[1]
    if centre < 1 / 3:
        return "left"
    return "right" if centre > 2 / 3 else "center"


# ------------------------------------------------------------------------- heuristic


class HeuristicBackend:
    """Weak offline fallback: finds saturated red damage highlights by colour.

    It works on illustrations that paint damage red (the synthetic samples) and will be
    fooled by a red car. It cannot name a damage type. Clearly labelled `weak=True`, with a
    low confidence, so it never carries a decision on its own.
    """

    name = "heuristic"

    def __init__(self, settings: Settings, fallback_reason: str | None = None) -> None:
        self._settings = settings
        self._fallback_reason = fallback_reason

    def predict(self, pixels: Pixels) -> DamagePrediction:
        mask = self._highlight_mask(pixels)
        fraction = float(mask.mean()) if mask.size else 0.0
        present = fraction >= self._settings.image_heuristic_min_fraction
        return DamagePrediction(
            damage_present=present,
            damage_types=("unknown",) if present else (),
            severity=severity_for(fraction, self._settings) if present else "none",
            frame_region=frame_region(mask) if present else None,
            confidence=self._settings.image_heuristic_confidence,
            backend=self.name,
            weak=True,
            fallback_reason=self._fallback_reason,
        )

    def _highlight_mask(self, pixels: Pixels) -> Mask:
        rgb = pixels.astype(np.int16)
        red, others = rgb[..., 0], np.maximum(rgb[..., 1], rgb[..., 2])
        settings = self._settings
        return (red >= settings.image_heuristic_min_red) & (
            red - others >= settings.image_heuristic_red_margin
        )


# ------------------------------------------------------------------------------ yolo


class YoloBackend:
    """Adapter over an Ultralytics YOLO(-seg) model trained on VehiDE.

    `model` is anything with Ultralytics' `predict(source, imgsz, conf, verbose)` API; it is
    injected so the result parsing is testable without torch.
    """

    name = "yolo"

    def __init__(self, settings: Settings, model: Any) -> None:
        self._settings = settings
        self._model = model

    def predict(self, pixels: Pixels) -> DamagePrediction:
        settings = self._settings
        bgr = np.ascontiguousarray(pixels[..., ::-1])  # Ultralytics reads arrays as BGR
        result = self._model.predict(  # retina_masks: masks at the image size, not letterboxed
            bgr,
            imgsz=settings.image_yolo_imgsz,
            conf=settings.image_yolo_min_conf,
            retina_masks=True,
            verbose=False,
        )[0]
        scores = _numpy(result.boxes.conf) if result.boxes is not None else np.zeros(0)
        if scores.size == 0:
            return self._nothing_found()
        classes = _numpy(result.boxes.cls).astype(int)
        mask = _damage_mask(result, pixels.shape[:2])
        return DamagePrediction(
            damage_present=True,
            damage_types=self._labels(result.names, classes),
            severity=severity_for(float(mask.mean()), settings),
            frame_region=frame_region(mask),
            confidence=float(np.max(scores)),
            backend=self.name,
            weak=False,
            detections=int(scores.size),
        )

    def _nothing_found(self) -> DamagePrediction:
        return DamagePrediction(
            damage_present=False,
            severity="none",
            confidence=self._settings.image_yolo_no_detection_confidence,
            backend=self.name,
            weak=False,
        )

    def _labels(self, names: dict[int, str], classes: NDArray[np.int_]) -> tuple[str, ...]:
        labels = self._settings.vehide_class_labels
        raw = [names.get(int(c), str(c)) for c in classes]
        return tuple(dict.fromkeys(labels.get(name, name) for name in raw))


def _numpy(values: Any) -> NDArray[Any]:
    """Torch tensors (on any device) and plain arrays alike."""
    if hasattr(values, "cpu"):
        values = values.cpu().numpy()
    return np.asarray(values)


def _damage_mask(result: Any, shape: tuple[int, ...]) -> Mask:
    """Union of the instance masks, or of the boxes when the model has no mask head."""
    height, width = shape
    if result.masks is not None:
        masks = _numpy(result.masks.data).astype(bool)
        return masks.any(axis=0) if masks.size else np.zeros((height, width), dtype=bool)
    mask = np.zeros((height, width), dtype=bool)
    for x1, y1, x2, y2 in _numpy(result.boxes.xyxyn):
        mask[int(y1 * height) : int(y2 * height), int(x1 * width) : int(x2 * width)] = True
    return mask


# --------------------------------------------------------------------------- factory


def build_heuristic(settings: Settings) -> ImageBackend:
    return HeuristicBackend(settings)


def build_yolo(settings: Settings) -> ImageBackend:
    weights = Path(settings.image_yolo_weights)
    if not weights.is_file():
        return _fallback(settings, f"yolo weights not found at {weights}")
    try:
        from ultralytics import YOLO
    except ImportError:
        return _fallback(settings, "ultralytics is not installed (pip install -e '.[vision]')")
    return YoloBackend(settings, YOLO(str(weights)))


def build_vlm(settings: Settings) -> ImageBackend:
    return _fallback(settings, "the vlm backend arrives with the LLM provider layer (Phase 8)")


def _fallback(settings: Settings, reason: str) -> ImageBackend:
    logger.warning(
        "image backend %r unavailable: %s; using heuristic", settings.image_backend, reason
    )
    return HeuristicBackend(settings, fallback_reason=reason)


IMAGE_BACKENDS: dict[str, Callable[[Settings], ImageBackend]] = {
    "heuristic": build_heuristic,
    "yolo": build_yolo,
    "vlm": build_vlm,
}


def build_backend(settings: Settings) -> ImageBackend:
    return IMAGE_BACKENDS[settings.image_backend](settings)
