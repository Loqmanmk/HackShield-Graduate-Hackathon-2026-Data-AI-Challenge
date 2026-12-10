"""Turn an image file (PNG/JPG/WebP/BMP or SVG) into RGB pixels, never into words.

Rule 7: an SVG's `<title>`, `<desc>` and `<text>` elements are removed *before* rendering,
so no backend can see the labels, not even as drawn letters. Title and desc are returned
separately as `source_metadata`, labelled as unused for prediction (audit trail only).

Design: Adapter + Strategy. Each SVG library sits behind the `SvgRenderer` protocol
(cairosvg when its Cairo DLL is present, else resvg, a self-contained wheel), so the rest of
the code never imports either.
"""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)

Pixels = NDArray[np.uint8]
"""H x W x 3 RGB array."""

METADATA_NOTE = "SVG title/desc, logged for audit only; never used for prediction (rule 7)."

_TEXT_ELEMENTS_RE = re.compile(r"<(title|desc|text)\b[^>]*?(?:/>|>.*?</\1\s*>)", re.S | re.I)
_LABEL_RE = re.compile(r"<(title|desc)\b[^>]*>(.*?)</\1\s*>", re.S | re.I)


class RasterError(Exception):
    """The file is present but its pixels cannot be obtained (corrupt, not an image)."""


class RendererUnavailable(Exception):  # noqa: N818 - a state, not a failure of the file
    """No SVG library is installed: a setup problem, not a bad photo."""


@dataclass(frozen=True)
class Raster:
    pixels: Pixels
    renderer: str
    """'pillow' for bitmaps, the SVG renderer's name otherwise."""
    source_metadata: dict[str, str] = field(default_factory=dict)


class SvgRenderer(Protocol):
    name: str

    def render(self, markup: str) -> bytes:
        """SVG markup -> PNG bytes."""


class CairoSvgRenderer:
    name = "cairosvg"

    def render(self, markup: str) -> bytes:
        import cairosvg

        png: bytes = cairosvg.svg2png(bytestring=markup.encode("utf-8"))
        return png


class ResvgRenderer:
    name = "resvg"

    def render(self, markup: str) -> bytes:
        import resvg_py

        png: bytes = resvg_py.svg_to_bytes(svg_string=markup, skip_system_fonts=True)
        return png


def default_svg_renderer() -> SvgRenderer | None:
    """cairosvg first (the documented choice), then resvg; None when neither imports.

    cairosvg imports fine but raises OSError when the Cairo DLL is missing (Windows).
    """
    try:
        import cairosvg  # noqa: F401
    except (ImportError, OSError):
        logger.debug("cairosvg unavailable, trying resvg")
    else:
        return CairoSvgRenderer()
    try:
        import resvg_py  # noqa: F401
    except ImportError:
        return None
    return ResvgRenderer()


def strip_text_elements(markup: str) -> str:
    """Remove every element that carries words (title, desc, text and its tspans)."""
    return _TEXT_ELEMENTS_RE.sub("", markup)


def svg_metadata(markup: str) -> dict[str, str]:
    labels = {m.group(1).lower(): " ".join(m.group(2).split()) for m in _LABEL_RE.finditer(markup)}
    return {**labels, "note": METADATA_NOTE} if labels else {}


def load_raster(path: Path, max_side: int, svg_renderer: SvgRenderer | None) -> Raster:
    """Raises RasterError (unusable file) or RendererUnavailable (missing library)."""
    if path.suffix.lower() == ".svg":
        return _load_svg(path, max_side, svg_renderer)
    return Raster(pixels=_decode(path.read_bytes(), max_side), renderer="pillow")


def _load_svg(path: Path, max_side: int, renderer: SvgRenderer | None) -> Raster:
    if renderer is None:
        raise RendererUnavailable("no SVG renderer installed (cairosvg or resvg-py)")
    try:
        markup = path.read_text(encoding="utf-8")
        png = renderer.render(strip_text_elements(markup))
    except (UnicodeDecodeError, ValueError, OSError) as exc:
        raise RasterError(f"SVG could not be rendered: {exc}") from exc
    return Raster(
        pixels=_decode(png, max_side),
        renderer=renderer.name,
        source_metadata=svg_metadata(markup),
    )


def _decode(payload: bytes, max_side: int) -> Pixels:
    try:
        with Image.open(io.BytesIO(payload)) as opened:
            image = ImageOps.exif_transpose(opened)
            image.thumbnail((max_side, max_side))
            return np.asarray(_on_white(image), dtype=np.uint8)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise RasterError(f"not a readable image: {exc}") from exc


def _on_white(image: Image.Image) -> Image.Image:
    """Transparent areas (common in SVG renders) become white, not black."""
    if image.mode in ("RGBA", "LA", "P"):
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(background, rgba).convert("RGB")
    return image.convert("RGB")
