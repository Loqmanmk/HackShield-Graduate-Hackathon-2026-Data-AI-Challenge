"""Quality gate: tiny, empty or blurry images are not analysed."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageFilter

from tests.conftest import SAMPLE_DIR
from vericlaim.config import Settings
from vericlaim.vision.quality import assess_quality, laplacian_variance
from vericlaim.vision.raster import ResvgRenderer, load_raster

SETTINGS = Settings()


def sample(name: str) -> np.ndarray:
    return load_raster(SAMPLE_DIR / name, 1600, ResvgRenderer()).pixels


@pytest.mark.parametrize(
    "name", ["damage-left-side.svg", "damage-front-bumper.svg", "damage-rear-view.svg"]
)
def test_sample_images_pass(name: str) -> None:
    report = assess_quality(sample(name), SETTINGS)
    assert report.ok, report.problems


def test_tiny_image_is_rejected() -> None:
    pixels = sample("damage-left-side.svg")[:40, :40]
    assert any("too small" in p for p in assess_quality(pixels, SETTINGS).problems)


def test_flat_image_is_rejected_as_empty_not_blurry() -> None:
    report = assess_quality(np.full((300, 300, 3), 127, dtype=np.uint8), SETTINGS)
    assert len(report.problems) == 1
    assert "empty" in report.problems[0]


def test_blurred_image_is_rejected() -> None:
    image = Image.fromarray(sample("damage-left-side.svg"))
    blurred = np.asarray(image.filter(ImageFilter.GaussianBlur(4)))
    report = assess_quality(blurred, SETTINGS)
    assert any("blurry" in p for p in report.problems)


def test_laplacian_of_degenerate_image_is_zero() -> None:
    assert laplacian_variance(np.zeros((2, 50))) == 0.0
