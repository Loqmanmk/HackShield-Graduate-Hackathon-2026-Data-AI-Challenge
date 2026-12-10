"""Agent protocol: run(input) -> AgentResult, with timing and error capture so one
failing agent never crashes the pipeline.

Design: Template Method. `BaseAgent.run()` owns timing, attribution and error capture;
subclasses implement only `_extract()`. An agent returns evidences *and* structured errors
(not just a list of evidences) so a partial failure stays observable next to what worked.

Agents are generic over their input: extraction agents read a `ClaimContext` (raw files),
while the contract agent reads evidences already extracted (`RetrievalInput`). Both share
the same timing / error-capture code instead of duplicating it.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from typing import Generic, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from vericlaim.errors import ErrorState
from vericlaim.intake import ClaimContext
from vericlaim.schemas import Evidence, PipelineError

logger = logging.getLogger(__name__)


class HasClaimId(Protocol):
    """Every agent input names its claim, so a failure is logged against the right claim."""

    @property
    def claim_id(self) -> str | None: ...


InputT = TypeVar("InputT", bound=HasClaimId)
InputT_contra = TypeVar("InputT_contra", bound=HasClaimId, contravariant=True)


class Extraction(BaseModel):
    """What `_extract()` produced: facts found plus problems met along the way."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    evidences: list[Evidence] = []
    errors: list[PipelineError] = []


class AgentResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    agent: str = Field(min_length=1)
    evidences: list[Evidence]
    errors: list[PipelineError]
    latency_ms: float = Field(ge=0)

    @property
    def ok(self) -> bool:
        return not self.errors


@runtime_checkable
class Agent(Protocol[InputT_contra]):
    """What the orchestrator depends on (Dependency Inversion): any agent is swappable."""

    @property
    def name(self) -> str: ...

    def run(self, source: InputT_contra) -> AgentResult: ...


ClaimAgent = Agent[ClaimContext]
"""An extraction agent: reads one claim's form and attachments."""


class BaseAgent(ABC, Generic[InputT]):
    """Template Method base: subclasses implement `_extract`, never `run`."""

    name: str = "base_agent"

    def run(self, source: InputT) -> AgentResult:
        started = time.perf_counter()
        try:
            extraction = self._extract(source)
        except Exception as exc:  # an agent bug must degrade the claim, not crash the run
            logger.exception("agent %s failed on %s", self.name, source.claim_id)
            extraction = Extraction(errors=[self._failure(exc)])
        latency_ms = (time.perf_counter() - started) * 1000
        return AgentResult(
            agent=self.name,
            evidences=[self._stamp(e, latency_ms) for e in extraction.evidences],
            errors=extraction.errors,
            latency_ms=latency_ms,
        )

    @abstractmethod
    def _extract(self, source: InputT) -> Extraction:
        """Produce evidences for one claim. May raise; `run` turns it into an error."""

    def _stamp(self, evidence: Evidence, latency_ms: float) -> Evidence:
        """Attribute every fact to its producer and record how long producing it took."""
        return evidence.model_copy(
            update={"extractor": evidence.extractor or self.name, "latency_ms": latency_ms}
        )

    def _failure(self, exc: Exception) -> PipelineError:
        return PipelineError(
            step=self.name,
            state=ErrorState.EXTRACTION_FAILED,
            message=f"{type(exc).__name__}: {exc}",
        )
