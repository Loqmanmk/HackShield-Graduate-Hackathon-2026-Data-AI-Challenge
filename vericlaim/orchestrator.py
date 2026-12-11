"""Deterministic pipeline: fixed steps, error states, per-step latency and Trace.

An LLM never decides which control steps run. The order is fixed:

    extraction agents -> consistency -> fraud -> contract retrieval -> EvidenceStore
    -> blind arbiter -> citation validation -> letter

Contract retrieval runs after fraud because its query uses the consistency issues and fraud
signals (consistency and fraud never read contract evidences, so nothing is lost).

Design: Pipeline + Factory/Registry. The `Pipeline` depends on the `Agent` protocol only
(Dependency Inversion); `build_default_pipeline` builds the agents named in
`Settings.extraction_agents` from `EXTRACTION_AGENTS`, so a new agent (such as the image
agent) is a registry entry, not an edit. Every step is isolated: a failure becomes a
`PipelineError` in the Trace and the claim degrades towards human review, never a crash.
Retries are not needed yet (every step is deterministic); they arrive with the LLM layer.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ConfigDict, ValidationError

from vericlaim import arbiter, citations
from vericlaim.agents.attachment_agent import AttachmentAgent
from vericlaim.agents.base import Agent, ClaimAgent
from vericlaim.agents.contract_agent import ContractAgent, RetrievalInput, retrieval_terms
from vericlaim.agents.document_agent import DocumentAgent
from vericlaim.agents.form_agent import FormAgent
from vericlaim.agents.image_agent import ImageAgent
from vericlaim.agents.llm_extractor import LLMEstimateExtractor, RuleFirstExtractor
from vericlaim.config import Settings
from vericlaim.consistency import audit
from vericlaim.contract import load_contract
from vericlaim.errors import ErrorState
from vericlaim.fraud import FraudContext, assess, build_document_registry
from vericlaim.intake import ClaimContext
from vericlaim.letter import LetterRewriter, NullRewriter, finalize_letter
from vericlaim.llm.letter_rewriter import LLMLetterRewriter
from vericlaim.llm.provider import LLMProvider, build_provider
from vericlaim.llm.structured import Usage, UsageMeter
from vericlaim.retrieval import BM25Retriever
from vericlaim.schemas import (
    Consistency,
    Decision,
    Evidence,
    EvidenceStore,
    FraudAssessment,
    PipelineError,
    StepTrace,
    Trace,
)

logger = logging.getLogger(__name__)
T = TypeVar("T")


@dataclass(frozen=True)
class LLMServices:
    """What an agent may use of the optional LLM layer (NullProvider offline)."""

    provider: LLMProvider
    meter: UsageMeter


def _document_agent(settings: Settings, llm: LLMServices) -> ClaimAgent:
    """Regex first; the LLM only fills fields the rules missed, and only if one is configured."""
    extractor = RuleFirstExtractor(LLMEstimateExtractor(llm.provider, llm.meter, settings))
    return DocumentAgent(settings, extractor=extractor)


EXTRACTION_AGENTS: dict[str, Callable[[Settings, LLMServices], ClaimAgent]] = {
    "form_agent": lambda settings, _llm: FormAgent(settings),
    "document_agent": _document_agent,
    "attachment_agent": lambda settings, _llm: AttachmentAgent(settings),
    "image_agent": lambda settings, _llm: ImageAgent(settings),
}
POST_EXTRACTION_STEPS = (
    "consistency",
    "fraud",
    "contract_agent",
    "evidence_store",
    "arbiter",
    "citations",
    "letter",
)
PIPELINE_STEPS = (*Settings().extraction_agents, *POST_EXTRACTION_STEPS)
"""Step names of the default pipeline, in execution order (the Trace follows it)."""

AUDIT_FAILED = "The consistency audit could not run; the sources were not cross-checked."


class ClaimResult(BaseModel):
    """Everything produced for one claim: the decision (with its trace), the store, a letter."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    decision: Decision
    store: EvidenceStore
    letter: str | None
    """The letter in the first configured language (None if drafting failed)."""
    letters: dict[str, str] = {}
    """Every configured language -> letter."""


@dataclass
class _ClaimRun:
    """Mutable working state of one claim while the pipeline runs (never exported)."""

    ctx: ClaimContext
    trace: Trace
    evidences: list[Evidence] = field(default_factory=list)
    errors: list[PipelineError] = field(default_factory=list)
    llm_usage: Usage = field(default_factory=Usage)

    @property
    def claim_id(self) -> str:
        """Unparseable claims have no id; their source reference still identifies them."""
        return self.ctx.claim_id or self.ctx.source_ref


class Pipeline:
    def __init__(
        self,
        agents: Sequence[ClaimAgent],
        contract_agent: Agent[RetrievalInput],
        settings: Settings,
        rewriter: LetterRewriter | None = None,
        meter: UsageMeter | None = None,
    ) -> None:
        self.agents = list(agents)
        self.contract_agent = contract_agent
        self.settings = settings
        self.rewriter: LetterRewriter = rewriter or NullRewriter()
        self.meter = meter or UsageMeter()

    # ------------------------------------------------------------------ public

    def run_claim(self, ctx: ClaimContext) -> ClaimResult:
        """A batch of one: no cross-claim knowledge (no duplicate-document registry)."""
        return self.run_batch([ctx])[0]

    def run_batch(self, contexts: Sequence[ClaimContext]) -> list[ClaimResult]:
        """Two passes: extract every claim first, so fraud sees documents reused across claims."""
        runs = [self._extract(ctx) for ctx in contexts]
        registry = build_document_registry({run.claim_id: run.evidences for run in runs})
        return [self._decide(run, registry) for run in runs]

    # ------------------------------------------------------------ extraction

    def _extract(self, ctx: ClaimContext) -> _ClaimRun:
        run = _ClaimRun(ctx=ctx, trace=Trace(claim_id=ctx.claim_id or ctx.source_ref))
        run.errors += ctx.errors
        before = self.meter.snapshot()
        for agent in self.agents:
            result = agent.run(ctx)
            run.evidences += result.evidences
            run.errors += result.errors
            run.trace.steps.append(
                _agent_step(agent.name, result.errors, result.latency_ms, bool(result.evidences))
            )
        self._add_usage(run, before)
        return run

    # -------------------------------------------------------------- decision

    def _decide(self, run: _ClaimRun, registry: dict[str, frozenset[str]]) -> ClaimResult:
        settings = self.settings
        consistency = _timed(run, "consistency", lambda: audit(run.evidences, settings))
        consistency = consistency or Consistency(status="ambiguous", issues=[AUDIT_FAILED])
        context = FraudContext(claim_id=run.claim_id, document_registry=registry)
        fraud = _timed(run, "fraud", lambda: assess(run.evidences, settings, context))
        fraud = fraud or FraudAssessment(score=0.0, risk_level="unknown")
        contract = self._retrieve(run, consistency, fraud)
        store = self._store(run, [*run.evidences, *contract], consistency, fraud)
        ruled = _timed(run, "arbiter", lambda: arbiter.decide(store, settings))
        draft = _with_errors(ruled or _arbiter_fallback(store), run.errors)
        checked = _timed(run, "citations", lambda: citations.enforce(draft, store)) or draft
        before = self.meter.snapshot()
        letters = _timed(run, "letter", lambda: self._letters(checked)) or {}
        self._add_usage(run, before)
        self._record_usage(run)
        final = _with_errors(checked, run.errors, trace=run.trace)
        primary = letters.get(settings.letter_languages[0])
        return ClaimResult(decision=final, store=store, letter=primary, letters=letters)

    def _add_usage(self, run: _ClaimRun, before: Usage) -> None:
        delta = self.meter.snapshot().minus(before)
        for name, value in vars(delta).items():
            setattr(run.llm_usage, name, getattr(run.llm_usage, name) + value)

    def _record_usage(self, run: _ClaimRun) -> None:
        """This claim's share of the LLM usage, measured around its own steps."""
        usage, trace = run.llm_usage, run.trace
        trace.llm_calls = usage.calls
        trace.llm_regenerations = usage.regenerations
        trace.llm_fallbacks = usage.fallbacks
        trace.llm_input_tokens = usage.input_tokens
        trace.llm_output_tokens = usage.output_tokens
        trace.llm_cost_eur = round(usage.cost_eur(self.settings), 6)

    def _letters(self, decision: Decision) -> dict[str, str]:
        """One letter per configured language; an unfaithful rewrite falls back to the template."""
        return {
            language: finalize_letter(decision, language, self.rewriter).text
            for language in self.settings.letter_languages
        }

    def _retrieve(
        self, run: _ClaimRun, consistency: Consistency, fraud: FraudAssessment
    ) -> list[Evidence]:
        source = RetrievalInput(
            claim_id=run.claim_id,
            evidences=tuple(run.evidences),
            extra_terms=tuple(retrieval_terms(consistency, fraud)),
        )
        result = self.contract_agent.run(source)
        run.errors += result.errors
        step = _agent_step(
            self.contract_agent.name, result.errors, result.latency_ms, bool(result.evidences)
        )
        run.trace.steps.append(step)
        return result.evidences

    def _store(
        self,
        run: _ClaimRun,
        evidences: list[Evidence],
        consistency: Consistency,
        fraud: FraudAssessment,
    ) -> EvidenceStore:
        """An invalid store degrades to contract evidences only: the arbiter then cites C-03."""
        started = time.perf_counter()
        try:
            store = EvidenceStore(
                claim_id=run.claim_id, evidences=evidences, fraud=fraud, consistency=consistency
            )
            _record(run, "evidence_store", started)
            return store
        except ValidationError as exc:
            error = _error(
                "evidence_store",
                ErrorState.INVALID_INPUT,
                f"invalid evidence store: {exc.errors()[0]['msg']}",
            )
            _record(run, "evidence_store", started, error)
            clauses = [
                e
                for e in evidences
                if e.source_type == "contract" and e.evidence_id.startswith("ev-contract-")
            ]
            return EvidenceStore(
                claim_id=run.claim_id,
                evidences=list({e.evidence_id: e for e in clauses}.values()),
                fraud=FraudAssessment(score=0.0, risk_level="unknown"),
                consistency=Consistency(status="ambiguous", issues=[AUDIT_FAILED]),
            )


# ------------------------------------------------------------------------ factory


def build_default_pipeline(contract_path: Path, settings: Settings) -> Pipeline:
    """Raises ContractError when the contract is unusable: nothing could ever be cited."""
    clauses = load_contract(contract_path)
    llm = LLMServices(build_provider(settings), UsageMeter())
    agents = [EXTRACTION_AGENTS[name](settings, llm) for name in settings.extraction_agents]
    contract_agent = ContractAgent(clauses, BM25Retriever(clauses), settings)
    rewriter: LetterRewriter = NullRewriter()
    if llm.provider.available and settings.llm_rewrite_letters:
        rewriter = LLMLetterRewriter(llm.provider, llm.meter, settings)
    return Pipeline(agents, contract_agent, settings, rewriter, llm.meter)


# ------------------------------------------------------------------------ helpers


def _error(step: str, state: ErrorState, message: str) -> PipelineError:
    return PipelineError(step=step, state=state, message=message)


def _agent_step(
    name: str, errors: list[PipelineError], latency_ms: float, produced: bool
) -> StepTrace:
    """An agent that produced nothing but errors failed; partial extraction is still ok
    (its errors are kept on the decision)."""
    failed = bool(errors) and not produced
    return StepTrace(
        step=name,
        status="failed" if failed else "ok",
        latency_ms=latency_ms,
        error=errors[0] if failed else None,
    )


def _record(run: _ClaimRun, step: str, started: float, error: PipelineError | None = None) -> None:
    latency_ms = (time.perf_counter() - started) * 1000
    status = "failed" if error else "ok"
    run.trace.steps.append(StepTrace(step=step, status=status, latency_ms=latency_ms, error=error))
    if error is not None:
        run.errors.append(error)


def _timed(run: _ClaimRun, step: str, action: Callable[[], T]) -> T | None:
    """Run one step; an exception is recorded as a failed step and returns None."""
    started = time.perf_counter()
    try:
        value = action()
    except Exception as exc:  # a step bug must degrade the claim, not crash the batch
        logger.exception("step %s failed on %s", step, run.claim_id)
        state = ErrorState.NEEDS_HUMAN_REVIEW
        _record(run, step, started, _error(step, state, f"{type(exc).__name__}: {exc}"))
        return None
    _record(run, step, started)
    return value


def _arbiter_fallback(store: EvidenceStore) -> Decision:
    """The arbiter itself failed: route to review, citing the evidence requirement clause."""
    return Decision(
        claim_id=store.claim_id,
        decision="undetermined",
        route="human_review",
        fraud_score=store.fraud.score,
        fraud_risk=store.fraud.risk_level,
        citations=["C-03"],
        confidence=0.0,
        needs_human_review=True,
        explanation="The decision step failed; a human review is required (C-03).",
        status="rejected",
        errors=[_error("arbiter", ErrorState.NEEDS_HUMAN_REVIEW, "arbiter failed")],
    )


def _with_errors(
    decision: Decision, errors: Sequence[PipelineError], trace: Trace | None = None
) -> Decision:
    """A re-validated copy carrying every error met so far (deduplicated, order kept)."""
    unique = {error.model_dump_json(): error for error in [*decision.errors, *errors]}
    merged = list(unique.values())
    fields = decision.model_dump()
    fields.update(errors=merged, trace=trace if trace is not None else decision.trace)
    return Decision.model_validate(fields)
