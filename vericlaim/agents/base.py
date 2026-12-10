"""Agent protocol: run(ctx) -> AgentResult, with timing and error capture so one
failing agent never crashes the pipeline.

Design: Template Method. `BaseAgent.run()` owns timing, attribution and error capture;
subclasses implement only `_extract()`. An agent returns evidences *and* structured errors
(not just a list of evidences) so a partial failure stays observable next to what worked.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from vericlaim.errors import ErrorState
from vericlaim.intake import ClaimContext
from vericlaim.schemas import Evidence, PipelineError

logger = logging.getLogger(__name__)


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
class Agent(Protocol):
    """What the orchestrator depends on (Dependency Inversion): any agent is swappable."""

    @property
    def name(self) -> str: ...

    def run(self, ctx: ClaimContext) -> AgentResult: ...


class BaseAgent(ABC):
    """Template Method base: subclasses implement `_extract`, never `run`."""

    name: str = "base_agent"

    def run(self, ctx: ClaimContext) -> AgentResult:
        started = time.perf_counter()
        try:
            extraction = self._extract(ctx)
        except Exception as exc:  # an agent bug must degrade the claim, not crash the run
            logger.exception("agent %s failed on %s", self.name, ctx.claim_id)
            extraction = Extraction(errors=[self._failure(exc)])
        latency_ms = (time.perf_counter() - started) * 1000
        return AgentResult(
            agent=self.name,
            evidences=[self._stamp(e, latency_ms) for e in extraction.evidences],
            errors=extraction.errors,
            latency_ms=latency_ms,
        )

    @abstractmethod
    def _extract(self, ctx: ClaimContext) -> Extraction:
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
