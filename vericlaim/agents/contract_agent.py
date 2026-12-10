"""Contract clause retrieval (C-xx) -> ev-contract-* evidences that can be cited.

Every clause is emitted (not only the top-k) so any clause the arbiter cites is verifiable
from the store; retrieval adds rank/score/`retrieved` as an explainable relevance trace.
See docs/decisions/0002-contract-clauses-as-evidence.md.

The query is built from the evidences the other agents extracted, never from the raw
attachments: retrieval sees the same facts as the arbiter, and a file that could not be
used does not count as evidence. The consistency issues and fraud signals of Phase 5 are
appended as extra terms, so a contradiction pulls the fraud-review clause up.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from pydantic import BaseModel, ConfigDict

from vericlaim.agents.base import BaseAgent, Extraction
from vericlaim.config import Settings
from vericlaim.contract import Clause
from vericlaim.errors import ErrorState
from vericlaim.evidence_view import EvidenceView
from vericlaim.fraud import is_gated
from vericlaim.retrieval import ClauseRetriever, ScoredClause
from vericlaim.schemas import Consistency, Evidence, FraudAssessment, PipelineError

MISSING_EVIDENCE_TERMS = "missing evidence review"
ESTIMATE_PRESENT_TERMS = "repair amount deductible"
_ID_SUFFIX_RE = re.compile(r"\s*\[[^\]]*\]\s*$")


class RetrievalInput(BaseModel):
    """What retrieval reads for one claim: extracted evidences plus Phase 5 findings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    claim_id: str | None
    evidences: tuple[Evidence, ...]
    extra_terms: tuple[str, ...] = ()


def build_query(evidences: Iterable[Evidence], extra_terms: Sequence[str] = ()) -> str:
    """Query from what the evidences state and what they lack — generic, never claim-specific."""
    view = EvidenceView(evidences)
    incident_type, description = view.incident_type(), view.description()
    parts = [
        incident_type.value if incident_type else "",
        description.value if description else "",
    ]
    has_estimate = view.has_estimate_document()
    if not (has_estimate and view.has_image()):
        parts.append(MISSING_EVIDENCE_TERMS)
    if has_estimate:
        parts.append(ESTIMATE_PRESENT_TERMS)
    parts += list(extra_terms)
    return " ".join(p for p in parts if p).strip()


def retrieval_terms(consistency: Consistency, fraud: FraudAssessment) -> list[str]:
    """Consistency issues (evidence-id suffix stripped) plus the ids of counted fraud signals.

    Signal *ids* rather than reasons: the reasons largely repeat the issue texts, and the
    duplicated words over-weighted generic terms ("repair estimate"), which pushed C-01 out
    of the top 3 for a normal claim (measured in docs/report-notes.md, Phase 6).
    Gated signals are skipped: with no covered exposure they are informational and must
    not pull the fraud-review clause into the retrieved set.
    """
    terms = [_ID_SUFFIX_RE.sub("", issue) for issue in consistency.issues]
    if not is_gated(fraud):
        terms += [signal.signal_id for signal in fraud.signal_details]
    return [t for t in terms if t]


class ContractAgent(BaseAgent[RetrievalInput]):
    name = "contract_agent"

    def __init__(
        self,
        clauses: Sequence[Clause],
        retriever: ClauseRetriever,
        settings: Settings | None = None,
    ) -> None:
        self._clauses = list(clauses)
        self._retriever = retriever
        self._settings = settings or Settings()

    def _extract(self, source: RetrievalInput) -> Extraction:
        if not self._clauses:
            return Extraction(errors=[self._no_clauses()])
        query = build_query(source.evidences, source.extra_terms)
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
