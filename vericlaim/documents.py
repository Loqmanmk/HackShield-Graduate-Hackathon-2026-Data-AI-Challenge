"""Read the text layer of a document attachment (TXT or PDF).

Design: Adapter + Strategy. `PdfplumberReader` is the only place pdfplumber is imported
(lazily, so a missing install degrades to an explicit error instead of an import crash);
`SuffixDocumentReader` picks the reader by file extension. Every failure surfaces as
`DocumentReadError`, so callers handle one exception type.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

ReadMethod = Literal["text", "pdfplumber"]


class DocumentReadError(Exception):
    """The document exists but its text could not be obtained."""


class DocumentText(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str
    pages: int = Field(ge=0)
    method: ReadMethod


class DocumentReader(Protocol):
    def read(self, path: Path) -> DocumentText: ...


class TextFileReader:
    """Plain text: UTF-8 first, then cp1252, the usual encoding of French office exports."""

    def read(self, path: Path) -> DocumentText:
        try:
            payload = path.read_bytes()
        except OSError as exc:
            raise DocumentReadError(f"cannot read {path.name}: {exc}") from exc
        try:
            text = payload.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = payload.decode("cp1252", errors="replace")
        return DocumentText(text=text, pages=1, method="text")


class PdfplumberReader:
    """Adapter over pdfplumber: text of every page, joined by newlines."""

    def read(self, path: Path) -> DocumentText:
        try:
            import pdfplumber
        except ImportError as exc:
            raise DocumentReadError("pdfplumber is not installed: cannot read PDF") from exc
        try:
            with pdfplumber.open(path) as pdf:
                pages = [page.extract_text() or "" for page in pdf.pages]
        except Exception as exc:  # pdfminer raises many unrelated types on corrupt input
            raise DocumentReadError(f"unreadable PDF {path.name}: {exc!r}") from exc
        return DocumentText(text="\n".join(pages), pages=len(pages), method="pdfplumber")


class SuffixDocumentReader:
    """Dispatch to a reader by extension; add a format by registering a reader."""

    def __init__(self, readers: dict[str, DocumentReader] | None = None) -> None:
        self._readers: dict[str, DocumentReader] = readers or {
            ".txt": TextFileReader(),
            ".pdf": PdfplumberReader(),
        }

    def read(self, path: Path) -> DocumentText:
        reader = self._readers.get(path.suffix.lower())
        if reader is None:
            raise DocumentReadError(f"no reader for '{path.suffix}' files")
        return reader.read(path)
