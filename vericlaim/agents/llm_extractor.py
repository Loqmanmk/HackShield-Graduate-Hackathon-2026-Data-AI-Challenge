"""Estimate extraction with an optional LLM, for messy documents only (Phase 8).

`RuleFirstExtractor` runs the deterministic regex extractor first. Only when fields are still
missing (an unlabelled table, odd wording) and a provider is available does it ask the LLM.

Anti-hallucination contract: the LLM never gives a value we trust as-is. For each field it
returns the **exact line** of the document holding it and the **fragment** of that line. We
accept the field only if the line exists in the document, the fragment is inside the line,
and our own rule parser (`FIELD_PARSERS`) can read a value from the fragment. Anything else is
an invalid answer: regenerate (at most `llm_max_retries`), then keep the regex result.

Design: Strategy (both are `EstimateExtractor`s) + Decorator (`RuleFirstExtractor` wraps the
regex extractor and adds the LLM step without changing it).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from vericlaim.agents.document_agent import (
    FIELD_PARSERS,
    EstimateExtractor,
    EstimateFields,
    FieldMatch,
    RegexEstimateExtractor,
)
from vericlaim.config import Settings
from vericlaim.llm.provider import LLMProvider
from vericlaim.llm.structured import InvalidAnswerError, UsageMeter, complete_structured

SYSTEM_PROMPT = (
    "You read automobile repair estimates (French or English). For each requested field, "
    "copy the exact line of the document that holds it into `line`, and the exact part of "
    "that line that is the value into `fragment`. Copy text verbatim; never compute, "
    "translate or invent. If a field is not in the document, set both to null."
)
FIELDS = ("amount", "date", "zone", "reference")
FIELD_HELP = {
    "amount": "the total repair amount including tax, with its currency if written",
    "date": "the date of the estimate itself (not the incident date)",
    "zone": "the damaged zone or parts of the vehicle",
    "reference": "the estimate's reference or number",
}


class LocatedField(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    line: str | None = None
    fragment: str | None = None


class LocatedEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    amount: LocatedField
    date: LocatedField
    zone: LocatedField
    reference: LocatedField


def _squash(text: str) -> str:
    return " ".join(text.split())


class LLMEstimateExtractor:
    """Asks the LLM where the fields are; re-parses every value with the rule parsers."""

    def __init__(self, provider: LLMProvider, meter: UsageMeter, settings: Settings) -> None:
        self._provider = provider
        self._meter = meter
        self._settings = settings

    @property
    def available(self) -> bool:
        return self._provider.available

    def locate(self, text: str, wanted: list[str]) -> EstimateFields | None:
        """Only the `wanted` fields; None when the LLM gave no usable answer."""
        lines = {_squash(line) for line in text.splitlines() if line.strip()}
        result = complete_structured(
            self._provider,
            LocatedEstimate,
            SYSTEM_PROMPT,
            _prompt(text, wanted),
            self._settings,
            self._meter,
            check=lambda answer: _check(answer, lines, wanted),
        )
        if result.value is None:
            return None
        return _to_fields(result.value, wanted)


class RuleFirstExtractor:
    """Regex first; the LLM only fills the fields the rules could not find."""

    def __init__(self, llm: LLMEstimateExtractor, rules: EstimateExtractor | None = None) -> None:
        self._llm = llm
        self._rules = rules or RegexEstimateExtractor()

    def extract(self, text: str) -> EstimateFields:
        fields = self._rules.extract(text)
        missing = fields.missing()
        if not missing or not self._llm.available:
            return fields
        located = self._llm.locate(text, missing)
        if located is None:
            return fields
        return _merge(fields, located)


# ---------------------------------------------------------------------- helpers


def _prompt(text: str, wanted: list[str]) -> str:
    asked = "\n".join(f"- {name}: {FIELD_HELP[name]}" for name in wanted)
    return (
        f"Fields to locate:\n{asked}\n(Set every other field to null.)\n\n"
        f"<document>\n{text}\n</document>"
    )


def _check(answer: LocatedEstimate, lines: set[str], wanted: list[str]) -> None:
    """Raises InvalidAnswerError: the caller regenerates with the reason."""
    for name in wanted:
        located: LocatedField = getattr(answer, name)
        if located.line is None and located.fragment is None:
            continue
        if not located.line or not located.fragment:
            raise InvalidAnswerError(f"{name}: give both `line` and `fragment`, or neither")
        if _squash(located.line) not in lines:
            raise InvalidAnswerError(f"{name}: the line is not a line of the document")
        if _squash(located.fragment) not in _squash(located.line):
            raise InvalidAnswerError(f"{name}: the fragment is not part of its line")
        if FIELD_PARSERS[name](located.fragment) is None:
            raise InvalidAnswerError(f"{name}: the fragment does not contain a readable {name}")


def _to_fields(answer: LocatedEstimate, wanted: list[str]) -> EstimateFields:
    values: dict[str, Any] = {}
    for name in wanted:
        located: LocatedField = getattr(answer, name)
        if located.fragment is None:
            continue
        parsed = FIELD_PARSERS[name](located.fragment)
        label = f"llm-located: {_squash(located.line or '')[:80]}"
        if name == "amount":
            values["amount"] = FieldMatch(value=parsed[0], label=label, source="llm")
            values["currency"] = parsed[1]
        else:
            key = "estimate_date" if name == "date" else name
            values[key] = FieldMatch(value=parsed, label=label, source="llm")
    return EstimateFields(**values)


def _merge(rules: EstimateFields, llm: EstimateFields) -> EstimateFields:
    """Rule values always win; the LLM fills gaps only."""
    return EstimateFields(
        amount=rules.amount or llm.amount,
        currency=rules.currency if rules.amount else llm.currency,
        estimate_date=rules.estimate_date or llm.estimate_date,
        zone=rules.zone or llm.zone,
        reference=rules.reference or llm.reference,
    )
