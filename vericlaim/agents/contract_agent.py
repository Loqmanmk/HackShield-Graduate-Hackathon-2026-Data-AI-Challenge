"""Contract clause retrieval (C-xx) -> ev-contract-* evidences that can be cited.

Every clause is emitted (not only the top-k) so any clause the arbiter cites is verifiable
from the store; retrieval adds rank/score/`retrieved` as an explainable relevance trace.
See docs/decisions/0002-contract-clauses-as-evidence.md.
"""

from __future__ import annotations

from collections.abc import Sequence

from vericlaim.agents.base import BaseAgent, Extraction
from vericlaim.config import Settings
from vericlaim.contract import Clause
from vericlaim.errors import ErrorState
from vericlaim.intake import ClaimContext
from vericlaim.retrieval import ClauseRetriever, ScoredClause
from vericlaim.schemas import Evidence, PipelineError

MISSING_EVIDENCE_TERMS = "missing evidence review"
ESTIMATE_PRESENT_TERMS = "repair amount deductible"


def build_query(ctx: ClaimContext, extra_terms: Sequence[str] = ()) -> str:
    """Query from what the claim states and what it lacks — generic, never claim-specific."""
    parts: list[str] = []
    if ctx.claim is not None:
        incident = ctx.claim.incident
        parts += [incident.type or "", incident.description]
    has_document = bool(ctx.attachments_of("document"))
    has_image = bool(ctx.attachments_of("image"))
    if ctx.claim is None or not (has_document and has_image):
        parts.append(MISSING_EVIDENCE_TERMS)
    if has_document:
        parts.append(ESTIMATE_PRESENT_TERMS)
    parts += list(extra_terms)
    return " ".join(p for p in parts if p).strip()


class ContractAgent(BaseAgent):
    name = "contract_agent"

    def __init__(
        self,
        clauses: Sequence[Clause],
        retriever: ClauseRetriever,
        settings: Settings | None = None,
        extra_terms: Sequence[str] = (),
    ) -> None:
        self._clauses = list(clauses)
        self._retriever = retriever
        self._settings = settings or Settings()
        self._extra_terms = tuple(extra_terms)

    def _extract(self, ctx: ClaimContext) -> Extraction:
        if not self._clauses:
            return Extraction(errors=[self._no_clauses()])
        query = build_query(ctx, self._extra_terms)
        ranked = self._retriever.rank(query)
        by_rank = [self._evidence(scored, rank, query) for rank, scored in enumerate(ranked, 1)]
        return Extraction(evidences=sorted(by_rank, key=lambda e: e.evidence_id))

    def _evidence(self, scored: ScoredClause, rank: int, query: str) -> Evidence:
        clause = scored.clause
        return Evidence(
            evidence_id=f"ev-contract-{clause.clause_id.lower()}",
            source_type="contract",
            source_ref=clause.source_ref,
            claim=f"Clause {clause.clause_id} ({clause.title}): {clause.text}",
            confidence=self._settings.contract_confidence,
            attributes={
                "clause_id": clause.clause_id,
                "title": clause.title,
                "text": clause.text,
                "retrieval_rank": rank,
                "retrieval_score": round(scored.score, 4),
                "retrieved": rank <= self._settings.contract_top_k,
                "query": query,
            },
        )

    def _no_clauses(self) -> PipelineError:
        return PipelineError(
            step=self.name,
            state=ErrorState.EXTRACTION_FAILED,
            message="contract provides no clauses; nothing can be cited",
        )
