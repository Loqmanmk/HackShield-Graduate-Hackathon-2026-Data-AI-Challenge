"""Clause retrieval (Strategy): rank contract clauses by relevance to a claim query.

`BM25Retriever` is an Adapter over `rank_bm25`, the only module importing it. BM25 is
chosen for the offline path: lexical, deterministic, explainable (scores per term), no
model download. An embedding retriever can be added as another `ClauseRetriever`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict
from rank_bm25 import BM25Okapi

from vericlaim.contract import Clause

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOP_WORDS = frozenset(
    {"a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "is", "it", "its"}
    | {"of", "on", "or", "the", "this", "to", "when", "with"}
)


def tokenize(text: str) -> list[str]:
    """Lower-case alphanumeric runs; `_` splits words so enum values match prose."""
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOP_WORDS]


class ScoredClause(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    clause: Clause
    score: float


@runtime_checkable
class ClauseRetriever(Protocol):
    def rank(self, query: str) -> list[ScoredClause]:
        """Every clause, best first; ties keep contract order (deterministic)."""
        ...


class BM25Retriever:
    """BM25 Okapi over clause title + text."""

    def __init__(self, clauses: Sequence[Clause]) -> None:
        self._clauses = list(clauses)
        corpus = [tokenize(f"{c.title} {c.text}") for c in self._clauses]
        self._index = BM25Okapi(corpus) if corpus else None

    def rank(self, query: str) -> list[ScoredClause]:
        if self._index is None:
            return []
        scores = [float(s) for s in self._index.get_scores(tokenize(query))]
        order = sorted(range(len(self._clauses)), key=lambda i: (-scores[i], i))
        return [ScoredClause(clause=self._clauses[i], score=scores[i]) for i in order]
