"""Damage backends: heuristic on pixels, YOLO adapter parsing, honest fallbacks."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from tests.conftest import ROOT, SAMPLE_DIR
from vericlaim.config import Settings
from vericlaim.vision.backends import (
    IMAGE_BACKENDS,
    HeuristicBackend,
    YoloBackend,
    build_backend,
    frame_region,
    severity_for,
)
from vericlaim.vision.raster import ResvgRenderer, load_raster

SETTINGS = Settings()


def sample(name: str) -> np.ndarray:
    return load_raster(SAMPLE_DIR / name, 1600, ResvgRenderer()).pixels


# ------------------------------------------------------------------------- heuristic


def test_heuristic_sees_the_painted_damage() -> None:
    prediction = HeuristicBackend(SETTINGS).predict(sample("damage-left-side.svg"))
    assert prediction.damage_present
    assert prediction.severity == "minor"
    assert prediction.frame_region == "center"
    assert prediction.damage_types == ("unknown",)
    assert prediction.weak and prediction.backend == "heuristic"
    assert prediction.confidence == SETTINGS.image_heuristic_confidence
    assert prediction.zone_tags == ()  # a frame position is not a vehicle side


@pytest.mark.parametrize("name", ["damage-front-bumper.svg", "damage-rear-view.svg"])
def test_heuristic_finds_nothing_on_intact_views(name: str) -> None:
    prediction = HeuristicBackend(SETTINGS).predict(sample(name))
    assert not prediction.damage_present
    assert prediction.severity == "none"
    assert prediction.frame_region is None


def test_frame_region_uses_the_centroid() -> None:
    mask = np.zeros((10, 30), dtype=bool)
    mask[:, 25:] = True
    assert frame_region(mask) == "right"
    assert frame_region(np.zeros((10, 30), dtype=bool)) is None


@pytest.mark.parametrize(
    ("fraction", "expected"), [(0.0, "none"), (0.01, "minor"), (0.06, "moderate"), (0.5, "severe")]
)
def test_severity_bands(fraction: float, expected: str) -> None:
    assert severity_for(fraction, SETTINGS) == expected


# ------------------------------------------------------------------------------ yolo


def fake_result(classes: list[int], scores: list[float], masks: np.ndarray | None) -> Any:
    boxes = SimpleNamespace(
        cls=np.array(classes), conf=np.array(scores), xyxyn=np.array([[0.0, 0.0, 0.2, 1.0]])
    )
    return SimpleNamespace(
        boxes=boxes,
        masks=None if masks is None else SimpleNamespace(data=masks),
        names={0: "mop_lom", 1: "tray_son", 2: "new_class"},
    )


class FakeModel:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.kwargs: dict[str, Any] = {}

    def predict(self, source: np.ndarray, **kwargs: Any) -> list[Any]:
        self.kwargs = kwargs
        return [self.result]


def test_yolo_adapter_reads_classes_scores_and_masks() -> None:
    masks = np.zeros((2, 100, 100), dtype=np.float32)
    masks[0, :, 80:] = 1  # 20 % of the frame, on the right
    model = FakeModel(fake_result([0, 1, 0, 2], [0.4, 0.9, 0.5, 0.3], masks))
    prediction = YoloBackend(SETTINGS, model).predict(np.zeros((100, 100, 3), dtype=np.uint8))
    assert prediction.damage_present and not prediction.weak
    assert prediction.damage_types == ("dent", "scratch", "new_class")  # unknown passes through
    assert prediction.confidence == pytest.approx(0.9)
    assert prediction.severity == "severe"
    assert prediction.frame_region == "right"
    assert prediction.detections == 4
    assert model.kwargs["retina_masks"] is True


def test_yolo_adapter_falls_back_to_boxes_without_masks() -> None:
    model = FakeModel(fake_result([1], [0.7], masks=None))
    prediction = YoloBackend(SETTINGS, model).predict(np.zeros((100, 100, 3), dtype=np.uint8))
    assert prediction.frame_region == "left"
    assert prediction.severity == "severe"  # box covers 20 % of the frame


def test_yolo_adapter_with_no_detection() -> None:
    model = FakeModel(fake_result([], [], masks=None))
    prediction = YoloBackend(SETTINGS, model).predict(np.zeros((50, 50, 3), dtype=np.uint8))
    assert not prediction.damage_present
    assert prediction.confidence == SETTINGS.image_yolo_no_detection_confidence


# --------------------------------------------------------------------------- factory


def test_registry_covers_every_configurable_backend() -> None:
    assert set(IMAGE_BACKENDS) == {"heuristic", "yolo", "vlm"}
    assert build_backend(SETTINGS).name == "heuristic"


def test_yolo_without_weights_falls_back_visibly(tmp_path: Path) -> None:
    settings = Settings(image_backend="yolo", image_yolo_weights=str(tmp_path / "missing.pt"))
    backend = build_backend(settings)
    assert backend.name == "heuristic"
    prediction = backend.predict(sample("damage-left-side.svg"))
    assert prediction.fallback_reason is not None
    assert "weights not found" in prediction.fallback_reason


def test_vlm_is_not_faked() -> None:
    backend = build_backend(Settings(image_backend="vlm"))
    prediction = backend.predict(sample("damage-rear-view.svg"))
    assert prediction.backend == "heuristic"
    assert prediction.fallback_reason is not None and "Phase 8" in prediction.fallback_reason


@pytest.mark.slow
def test_trained_yolo_weights_load_and_predict() -> None:
    weights = ROOT / Settings().image_yolo_weights
    if not weights.is_file():
        pytest.skip(f"no trained weights at {weights}")
    settings = Settings(image_backend="yolo", image_yolo_weights=str(weights))
    backend = build_backend(settings)
    assert backend.name == "yolo"
    prediction = backend.predict(sample("damage-left-side.svg"))
    assert prediction.backend == "yolo"
