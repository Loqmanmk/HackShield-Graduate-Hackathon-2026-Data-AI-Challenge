"""Quality gate: is an image good enough to say anything about damage?

Tiny, flat (empty) or blurry images are reported as `low_quality` instead of being analysed:
a model's "no damage" on an unusable photo would be a fact nobody can rely on. Measures use
numpy only (no OpenCV), so the offline path has no heavy dependency.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from vericlaim.config import Settings
from vericlaim.vision.raster import Pixels

_LUMA = np.array([0.299, 0.587, 0.114])


@dataclass(frozen=True)
class QualityReport:
    width: int
    height: int
    contrast: float
    """Grey-level standard deviation."""
    sharpness: float
    """Variance of the Laplacian: low means few edges, i.e. blur."""
    problems: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.problems


def assess_quality(pixels: Pixels, settings: Settings) -> QualityReport:
    height, width = pixels.shape[:2]
    grey = pixels.astype(np.float64) @ _LUMA
    contrast = float(grey.std())
    sharpness = laplacian_variance(grey)
    problems: list[str] = []
    if min(width, height) < settings.image_min_side_px:
        problems.append(f"too small ({width}x{height} px)")
    if contrast < settings.image_min_contrast:
        problems.append(f"empty or flat (contrast {contrast:.1f})")
    elif sharpness < settings.image_min_sharpness:  # a flat image is not also "blurry"
        problems.append(f"too blurry (sharpness {sharpness:.1f})")
    return QualityReport(width, height, contrast, sharpness, tuple(problems))


def laplacian_variance(grey: np.ndarray) -> float:
    """4-neighbour Laplacian; 0.0 for images too small to have an interior."""
    if min(grey.shape) < 3:
        return 0.0
    laplacian = (
        grey[:-2, 1:-1] + grey[2:, 1:-1] + grey[1:-1, :-2] + grey[1:-1, 2:] - 4 * grey[1:-1, 1:-1]
    )
    return float(laplacian.var())
