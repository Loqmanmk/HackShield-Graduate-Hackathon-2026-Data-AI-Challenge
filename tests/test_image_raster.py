"""Rasterization: images become RGB pixels; SVG words never reach a backend (rule 7)."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from tests.conftest import SAMPLE_DIR
from vericlaim.vision.raster import (
    METADATA_NOTE,
    RasterError,
    RendererUnavailable,
    ResvgRenderer,
    load_raster,
    strip_text_elements,
    svg_metadata,
)

LEFT_SIDE = SAMPLE_DIR / "damage-left-side.svg"


class RecordingRenderer:
    """Captures the markup handed to the renderer, then renders it for real."""

    name = "recording"

    def __init__(self) -> None:
        self.markup = ""

    def render(self, markup: str) -> bytes:
        self.markup = markup
        return ResvgRenderer().render(markup)


def test_svg_renders_to_rgb_pixels() -> None:
    raster = load_raster(LEFT_SIDE, max_side=1600, svg_renderer=ResvgRenderer())
    assert raster.pixels.shape == (700, 1200, 3)
    assert raster.pixels.dtype == np.uint8
    assert raster.renderer == "resvg"


def test_renderer_never_receives_title_desc_or_text() -> None:
    renderer = RecordingRenderer()
    load_raster(LEFT_SIDE, max_side=1600, svg_renderer=renderer)
    lowered = renderer.markup.lower()
    for tag in ("<title", "<desc", "<text"):
        assert tag not in lowered
    assert "portiere" not in lowered and "dommage" not in lowered
    assert "<path" in lowered  # the drawing itself is kept


def test_title_and_desc_kept_only_as_labelled_metadata() -> None:
    raster = load_raster(LEFT_SIDE, max_side=1600, svg_renderer=ResvgRenderer())
    assert "portiere avant gauche" in raster.source_metadata["desc"]
    assert raster.source_metadata["note"] == METADATA_NOTE


def test_strip_handles_self_closing_and_nested_tspans() -> None:
    markup = '<svg><text x="1"><tspan>a</tspan>b</text><title/><desc id="d">x</desc><rect/></svg>'
    assert strip_text_elements(markup) == "<svg><rect/></svg>"
    assert svg_metadata("<svg><rect/></svg>") == {}


def test_bitmap_is_downscaled_and_alpha_goes_white(tmp_path: Path) -> None:
    path = tmp_path / "big.png"
    Image.new("RGBA", (3200, 800), (0, 0, 0, 0)).save(path)
    raster = load_raster(path, max_side=1600, svg_renderer=None)
    assert raster.pixels.shape == (400, 1600, 3)
    assert raster.pixels.min() == 255  # fully transparent -> white
    assert raster.renderer == "pillow"


def test_corrupt_file_is_a_raster_error(tmp_path: Path) -> None:
    path = tmp_path / "broken.jpg"
    path.write_bytes(b"not an image at all")
    with pytest.raises(RasterError):
        load_raster(path, max_side=1600, svg_renderer=None)


def test_invalid_svg_is_a_raster_error(tmp_path: Path) -> None:
    path = tmp_path / "broken.svg"
    path.write_text("<svg", encoding="utf-8")
    with pytest.raises(RasterError):
        load_raster(path, max_side=1600, svg_renderer=ResvgRenderer())


def test_svg_without_renderer_is_a_setup_problem() -> None:
    with pytest.raises(RendererUnavailable):
        load_raster(LEFT_SIDE, max_side=1600, svg_renderer=None)


def test_jpeg_bytes_round_trip(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (100, 80), (10, 200, 30)).save(buffer, format="JPEG")
    path = tmp_path / "photo.jpg"
    path.write_bytes(buffer.getvalue())
    assert load_raster(path, max_side=1600, svg_renderer=None).pixels.shape == (80, 100, 3)
