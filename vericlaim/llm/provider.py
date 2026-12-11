"""LLMProvider protocol, NullProvider (offline default), the Anthropic adapter, fault injection.

The LLM is optional and untrusted. It never decides anything: it can only locate fields in a
messy estimate and rephrase a letter, and both outputs are re-validated by our own code.

Design:
- **Strategy** (`LLMProvider`) + **Factory/Registry** (`PROVIDERS`, `build_provider`).
- **Null Object** (`NullProvider`): offline mode without `if provider is None`.
- **Adapter** (`AnthropicProvider`): the only module importing the `anthropic` SDK, lazily.
- **Fault injection** (`InvalidJsonProvider`, `UnavailableProvider`): used by the evaluation
  to exercise the retry and fallback paths without a network.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from vericlaim.config import Settings

logger = logging.getLogger(__name__)


class LLMUnavailable(Exception):  # noqa: N818 - a state of the provider, not a bad answer
    """No answer can be obtained (offline, no credentials, network or API failure)."""


class LLMResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)


class LLMProvider(Protocol):
    name: str

    @property
    def available(self) -> bool:
        """False: callers skip the LLM entirely (no call, no cost)."""

    def complete(self, system: str, prompt: str, schema: dict[str, Any] | None) -> LLMResponse:
        """One answer. `schema` asks for JSON output. Raises LLMUnavailable."""


class NullProvider:
    """Offline default: never called by well-behaved callers, refuses if it is."""

    name = "none"
    available = False

    def complete(self, system: str, prompt: str, schema: dict[str, Any] | None) -> LLMResponse:
        raise LLMUnavailable("no LLM provider configured (offline mode)")


class AnthropicProvider:
    """Claude through the official SDK, with structured outputs when a schema is given."""

    name = "anthropic"
    available = True

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client or _anthropic_client(settings)

    def complete(self, system: str, prompt: str, schema: dict[str, Any] | None) -> LLMResponse:
        import anthropic

        output_config: dict[str, Any] = {"effort": self._settings.llm_effort}
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        try:
            response = self._client.messages.create(
                model=self._settings.llm_model,
                max_tokens=self._settings.llm_max_tokens,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config=output_config,
            )
        except (anthropic.APIConnectionError, anthropic.APIStatusError) as exc:
            raise LLMUnavailable(f"{type(exc).__name__}: {exc}") from exc
        usage = response.usage
        text = "".join(b.text for b in response.content if b.type == "text")
        if response.stop_reason == "refusal":
            text = ""  # an empty answer: invalid, so the caller regenerates or falls back
        return LLMResponse(
            text=text, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens
        )


def _anthropic_client(settings: Settings) -> Any:
    try:
        import anthropic
    except ImportError as exc:
        raise LLMUnavailable(
            "the `anthropic` package is not installed (pip install .[llm])"
        ) from exc
    key = settings.anthropic_api_key
    options: dict[str, Any] = {"timeout": settings.llm_timeout_s}
    if key is not None and key.get_secret_value():  # an empty .env line means 'not set'
        options["api_key"] = key.get_secret_value()
    try:
        return anthropic.Anthropic(**options)
    except anthropic.AnthropicError as exc:  # e.g. no credentials at all
        raise LLMUnavailable(f"cannot create the Anthropic client: {exc}") from exc


# ------------------------------------------------------------- fault injection


class InvalidJsonProvider:
    """Answers, but never with valid JSON: every call is a regeneration, then a fallback."""

    name = "simulated_invalid_json"
    available = True

    def complete(self, system: str, prompt: str, schema: dict[str, Any] | None) -> LLMResponse:
        # 0 tokens: no paid API is called, so the cost metric must stay 0 in simulations.
        return LLMResponse(text="{not valid json")


class UnavailableProvider:
    """Configured but unreachable (network down, quota): every call raises."""

    name = "simulated_unavailable"
    available = True

    def complete(self, system: str, prompt: str, schema: dict[str, Any] | None) -> LLMResponse:
        raise LLMUnavailable("simulated outage")


# -------------------------------------------------------------------- factory

PROVIDERS: dict[str, Callable[[Settings], LLMProvider]] = {
    "none": lambda _settings: NullProvider(),
    "anthropic": AnthropicProvider,
    "simulated_invalid_json": lambda _settings: InvalidJsonProvider(),
    "simulated_unavailable": lambda _settings: UnavailableProvider(),
}


def build_provider(settings: Settings) -> LLMProvider:
    """The configured provider, or NullProvider (logged) when it cannot be built."""
    try:
        return PROVIDERS[settings.llm_provider](settings)
    except LLMUnavailable as exc:
        logger.warning(
            "LLM provider %s unavailable, running offline: %s", settings.llm_provider, exc
        )
        return NullProvider()
