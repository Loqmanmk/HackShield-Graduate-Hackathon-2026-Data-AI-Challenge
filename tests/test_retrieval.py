"""Clause retrieval: BM25 ranks the clause that matches the query first."""

from __future__ import annotations

import pytest

from tests.conftest import CONTRACT
from vericlaim.contract import Clause, load_contract
from vericlaim.retrieval import BM25Retriever, ClauseRetriever, tokenize


@pytest.fixture(scope="module")
def retriever() -> BM25Retriever:
    return BM25Retriever(load_contract(CONTRACT))


def test_tokenize_splits_snake_case_and_drops_stop_words() -> None:
    assert tokenize("The mechanical_failure, of a Car!") == ["mechanical", "failure", "car"]


def test_is_a_clause_retriever(retriever: BM25Retriever) -> None:
    assert isinstance(retriever, ClauseRetriever)


@pytest.mark.parametrize(
    ("query", "expected_first"),
    [
        ("mechanical_failure engine failure without a collision", "C-02"),
        ("missing evidence review", "C-03"),
        ("deductible", "C-05"),
        ("material contradictions fraud review", "C-04"),
    ],
)
def test_best_clause_first(retriever: BM25Retriever, query: str, expected_first: str) -> None:
    assert retriever.rank(query)[0].clause.clause_id == expected_first


def test_ranks_every_clause_once(retriever: BM25Retriever) -> None:
    ranked = retriever.rank("collision")
    assert sorted(r.clause.clause_id for r in ranked) == ["C-01", "C-02", "C-03", "C-04", "C-05"]


def test_ties_keep_contract_order(retriever: BM25Retriever) -> None:
    ranked = retriever.rank("zzz-unknown-term")
    assert [r.clause.clause_id for r in ranked] == ["C-01", "C-02", "C-03", "C-04", "C-05"]
    assert all(r.score == 0 for r in ranked)


def test_empty_clause_list_ranks_nothing() -> None:
    assert BM25Retriever([]).rank("collision") == []


def test_single_clause_corpus() -> None:
    clause = Clause(clause_id="C-01", title="A", text="collision damage", source_ref="d#c-01")
    assert [r.clause for r in BM25Retriever([clause]).rank("collision")] == [clause]
