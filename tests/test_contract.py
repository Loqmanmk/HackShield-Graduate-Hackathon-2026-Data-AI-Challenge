"""Contract parsing: clauses become citable, verbatim units."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.conftest import CONTRACT
from vericlaim.contract import ContractError, load_contract, parse_contract
from vericlaim.schemas import CLAUSE_ID_PATTERN


def test_parses_all_clauses_of_the_synthetic_contract() -> None:
    clauses = load_contract(CONTRACT)
    assert [c.clause_id for c in clauses] == ["C-01", "C-02", "C-03", "C-04", "C-05"]
    assert all(re.fullmatch(CLAUSE_ID_PATTERN, c.clause_id) for c in clauses)


def test_clause_title_text_and_source_ref() -> None:
    by_id = {c.clause_id: c for c in load_contract(CONTRACT)}
    deductible = by_id["C-05"]
    assert deductible.title == "Deductible"
    assert deductible.text.startswith("When a covered claim is accepted")
    assert deductible.source_ref == "auto-policy-synthetic.md#clause-c-05"
    assert "Synthetic Auto Policy" not in " ".join(c.text for c in by_id.values())


def test_text_stops_at_the_next_heading() -> None:
    markdown = "## Clause C-01 - A\n\nfirst body\n\n## Other section\n\nnot a clause\n"
    (clause,) = parse_contract(markdown, "doc.md")
    assert clause.text == "first body"


def test_no_clause_heading_is_an_error() -> None:
    with pytest.raises(ContractError):
        parse_contract("# Title\n\nJust prose.\n", "doc.md")


def test_duplicate_clause_id_is_an_error() -> None:
    markdown = "## Clause C-01 - A\n\nx\n\n## Clause C-01 - B\n\ny\n"
    with pytest.raises(ContractError, match="C-01"):
        parse_contract(markdown, "doc.md")


def test_empty_clause_body_is_an_error() -> None:
    with pytest.raises(ContractError, match="C-02"):
        parse_contract("## Clause C-01 - A\n\nx\n\n## Clause C-02 - B\n\n", "doc.md")


def test_missing_file_is_a_contract_error(tmp_path: Path) -> None:
    with pytest.raises(ContractError):
        load_contract(tmp_path / "absent.md")
