"""LLM rephrasing of the claimant letter (Phase 8), plugged into `letter.LetterRewriter`.

The rewrite is a style change only. `letter.finalize_letter` re-validates it (same claim id,
same amounts, same clause ids, no forbidden word, bounded length) and keeps the template
otherwise. This class never raises: when the LLM fails it returns the template unchanged.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from vericlaim.config import Settings
from vericlaim.llm.provider import LLMProvider
from vericlaim.llm.structured import UsageMeter, complete_structured

SYSTEM_PROMPT = (
    "You polish letters from an insurance claims department to a policyholder. Make the "
    "letter warmer and clearer, in the same language. Keep every fact: the claim number, "
    "every amount exactly as written with 'EUR', every clause id (C-01 ...), and the "
    "decision. Do not add facts, promises, amounts or clauses. Never suggest that the "
    "policyholder is dishonest, and never use the word fraud. Return the whole letter."
)


class RewrittenLetter(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=1)


class LLMLetterRewriter:
    def __init__(self, provider: LLMProvider, meter: UsageMeter, settings: Settings) -> None:
        self._provider = provider
        self._meter = meter
        self._settings = settings

    def rewrite(self, letter: str, language: str) -> str:
        prompt = f"Language: {language}\n\n<letter>\n{letter}\n</letter>"
        result = complete_structured(
            self._provider, RewrittenLetter, SYSTEM_PROMPT, prompt, self._settings, self._meter
        )
        return letter if result.value is None else result.value.text
