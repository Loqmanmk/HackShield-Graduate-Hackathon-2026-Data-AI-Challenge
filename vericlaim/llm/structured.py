"""Schema-validated LLM calls: parse with Pydantic, retry at most twice, then give up so the
caller falls back to the local path; regenerations, calls and tokens are counted.

An answer is invalid when it is not JSON, does not fit the Pydantic model, or fails the
caller's semantic check (e.g. a quoted line that is not in the document). Each invalid answer
is one regeneration: the next attempt tells the model what was wrong. LLMUnavailable stops at
once (retrying an outage only adds latency; the SDK already retries transient HTTP errors).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Generic, TypeVar

from pydantic import BaseModel, ValidationError

from vericlaim.config import Settings
from vericlaim.llm.provider import LLMProvider, LLMUnavailable

logger = logging.getLogger(__name__)
ModelT = TypeVar("ModelT", bound=BaseModel)
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


class InvalidAnswerError(ValueError):
    """Raised by a semantic check: the answer is well-formed but not acceptable."""


@dataclass
class Usage:
    calls: int = 0
    regenerations: int = 0
    fallbacks: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def minus(self, earlier: Usage) -> Usage:
        return Usage(
            calls=self.calls - earlier.calls,
            regenerations=self.regenerations - earlier.regenerations,
            fallbacks=self.fallbacks - earlier.fallbacks,
            input_tokens=self.input_tokens - earlier.input_tokens,
            output_tokens=self.output_tokens - earlier.output_tokens,
        )

    def cost_eur(self, settings: Settings) -> float:
        usd = (
            self.input_tokens * settings.llm_usd_per_mtok_input
            + self.output_tokens * settings.llm_usd_per_mtok_output
        ) / 1_000_000
        return usd * settings.usd_to_eur


@dataclass
class UsageMeter:
    """Running totals shared by every LLM user of one pipeline; the orchestrator reads deltas."""

    total: Usage = field(default_factory=Usage)

    def snapshot(self) -> Usage:
        return Usage(**vars(self.total))


@dataclass(frozen=True)
class StructuredResult(Generic[ModelT]):
    value: ModelT | None
    attempts: int
    regenerations: int
    error: str | None = None


def complete_structured(
    provider: LLMProvider,
    model: type[ModelT],
    system: str,
    prompt: str,
    settings: Settings,
    meter: UsageMeter,
    check: Callable[[ModelT], None] | None = None,
) -> StructuredResult[ModelT]:
    """At most 1 + `llm_max_retries` attempts. `value` is None when the caller must fall back."""
    schema = _strict_schema(model)
    feedback = ""
    attempts = 0
    for attempt in range(settings.llm_max_retries + 1):
        attempts = attempt + 1
        try:
            response = provider.complete(system, prompt + feedback, schema)
        except LLMUnavailable as exc:
            return _give_up(meter, attempts, attempt, f"unavailable: {exc}")
        meter.total.calls += 1
        meter.total.input_tokens += response.input_tokens
        meter.total.output_tokens += response.output_tokens
        try:
            value = model.model_validate_json(_FENCE_RE.sub("", response.text))
            if check is not None:
                check(value)
            return StructuredResult(value=value, attempts=attempts, regenerations=attempt)
        except (ValidationError, InvalidAnswerError, json.JSONDecodeError) as exc:
            reason = _short(exc)
            logger.info("invalid LLM answer (attempt %d): %s", attempts, reason)
            if attempt < settings.llm_max_retries:
                meter.total.regenerations += 1
            feedback = (
                f"\n\nYour previous answer was rejected: {reason}. "
                "Answer again with valid JSON that follows the schema."
            )
    return _give_up(meter, attempts, settings.llm_max_retries, "invalid answer after retries")


def _give_up(meter: UsageMeter, attempts: int, regenerations: int, error: str) -> StructuredResult:
    meter.total.fallbacks += 1
    logger.warning("LLM call abandoned after %d attempt(s), local path used: %s", attempts, error)
    return StructuredResult(value=None, attempts=attempts, regenerations=regenerations, error=error)


def _short(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        first = exc.errors()[0]
        return f"{'.'.join(map(str, first['loc'])) or 'answer'}: {first['msg']}"
    return str(exc)[:200]


def _strict_schema(model: type[BaseModel]) -> dict[str, object]:
    """Structured outputs need `additionalProperties: false` on every object."""
    schema = model.model_json_schema()
    _close_objects(schema)
    return schema


def _close_objects(node: object) -> None:
    if isinstance(node, dict):
        if node.get("type") == "object":
            node.setdefault("additionalProperties", False)
        for child in node.values():
            _close_objects(child)
    elif isinstance(node, list):
        for child in node:
            _close_objects(child)
