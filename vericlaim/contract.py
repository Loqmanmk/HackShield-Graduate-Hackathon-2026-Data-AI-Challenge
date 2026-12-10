"""Contract clauses: parsed once, verbatim, so every C-xx citation points at real text.

Parsing is deliberately strict (duplicate ids, empty bodies and clause-less files are errors):
a silently mis-parsed contract would make the arbiter cite text that does not exist.
"""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from vericlaim.schemas import CLAUSE_ID_PATTERN

_HEADING_RE = re.compile(r"^#{1,6}\s+(?P<heading>.*?)\s*$")
_DASHES = "-:" + chr(0x2013) + chr(0x2014)  # hyphen, colon, en/em dash as separators
_CLAUSE_HEADING_RE = re.compile(
    rf"^Clause\s+(?P<clause_id>C-\d{{2}})\s*[{_DASHES}]\s*(?P<title>.+)$"
)


class ContractError(Exception):
    """The contract cannot provide citable clauses."""


class Clause(BaseModel):
    """One contract clause, kept verbatim (Value Object)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    clause_id: str = Field(pattern=CLAUSE_ID_PATTERN)
    title: str = Field(min_length=1)
    text: str = Field(min_length=1)
    source_ref: str = Field(min_length=1)


def load_contract(path: Path) -> list[Clause]:
    """Read and parse a Markdown contract; raises ContractError if unusable."""
    try:
        markdown = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ContractError(f"cannot read contract {path.name}: {exc}") from exc
    return parse_contract(markdown, path.name)


def parse_contract(markdown: str, source_name: str) -> list[Clause]:
    """Split on `Clause C-xx - Title` headings; any other heading ends the current clause."""
    sections = _clause_sections(markdown)
    if not sections:
        raise ContractError(f"{source_name}: no 'Clause C-xx - Title' heading found")
    clauses: list[Clause] = []
    for clause_id, title, body_lines in sections:
        text = " ".join(" ".join(body_lines).split())
        if not text:
            raise ContractError(f"{source_name}: clause {clause_id} has no text")
        if any(c.clause_id == clause_id for c in clauses):
            raise ContractError(f"{source_name}: duplicate clause {clause_id}")
        ref = f"{source_name}#clause-{clause_id.lower()}"
        clauses.append(Clause(clause_id=clause_id, title=title, text=text, source_ref=ref))
    return clauses


def _clause_sections(markdown: str) -> list[tuple[str, str, list[str]]]:
    sections: list[tuple[str, str, list[str]]] = []
    current: list[str] | None = None
    for line in markdown.splitlines():
        heading = _HEADING_RE.match(line)
        if heading is None:
            if current is not None:
                current.append(line)
            continue
        clause = _CLAUSE_HEADING_RE.match(heading["heading"])
        if clause is None:
            current = None
            continue
        current = []
        sections.append((clause["clause_id"], clause["title"].strip(), current))
    return sections
