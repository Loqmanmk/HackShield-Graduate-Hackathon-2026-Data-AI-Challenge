"""Dependency-free writer for small synthetic text PDFs (single page, Helvetica, WinAnsi).

Why not a PDF library: the output must be byte-for-byte deterministic (no timestamps, no
producer ids) so generated fixtures and holdout cases are reproducible, and the project
should not need a heavy writer only to build test data. The file is a real PDF 1.4 with a
proper xref table; pdfplumber reads its text layer like any other PDF.

    python -m eval.synth_pdf data/sample-claim/repair-estimate.txt \
        data/sample-claim/repair-estimate.pdf
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

_PAGE_WIDTH, _PAGE_HEIGHT = 595, 842  # A4 in points
_MARGIN_LEFT, _TOP = 50, 790
_FONT_SIZE, _LEADING = 11, 15


def _escape(line: str) -> bytes:
    """Encode to WinAnsi and escape PDF string delimiters; unmappable chars become '?'."""
    raw = line.encode("cp1252", errors="replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _content_stream(lines: Sequence[str]) -> bytes:
    if not lines:
        return b""  # a page with no text layer, like a scan without OCR
    ops = [
        b"BT",
        f"/F1 {_FONT_SIZE} Tf {_LEADING} TL {_MARGIN_LEFT} {_TOP} Td".encode("ascii"),
    ]
    for index, line in enumerate(lines):
        prefix = b"" if index == 0 else b"T* "
        ops.append(prefix + b"(" + _escape(line) + b") Tj")
    ops.append(b"ET")
    return b"\n".join(ops)


def text_pdf_bytes(lines: Sequence[str]) -> bytes:
    """Build a one-page PDF whose text layer holds `lines`, one per text line."""
    stream = _content_stream(lines)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_WIDTH} {_PAGE_HEIGHT}] "
            "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ).encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)


def write_text_pdf(lines: Sequence[str], path: Path) -> Path:
    """Write `lines` as a synthetic PDF at `path` and return it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text_pdf_bytes(lines))
    return path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Convert a synthetic TXT document to a PDF.")
    parser.add_argument("source", type=Path, help="UTF-8 text file, one PDF line per line")
    parser.add_argument("target", type=Path, help="PDF file to write")
    args = parser.parse_args(argv)
    lines = args.source.read_text(encoding="utf-8").splitlines()
    write_text_pdf(lines, args.target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
