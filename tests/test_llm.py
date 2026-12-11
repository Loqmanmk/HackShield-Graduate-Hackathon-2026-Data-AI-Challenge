"""Phase 8: optional LLM layer. Invalid answers are retried at most twice, then the local path
wins; regenerations, calls, tokens and cost are counted; the pipeline never depends on it."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import CLAIMS, CONTRACT, POLICIES
from vericlaim.agents.llm_extractor import LLMEstimateExtractor, RuleFirstExtractor
from vericlaim.config import Settings
from vericlaim.intake import load_claims
from vericlaim.letter import draft_letter
from vericlaim.llm.letter_rewriter import LLMLetterRewriter, RewrittenLetter
from vericlaim.llm.provider import (
    LLMResponse,
    LLMUnavailable,
    NullProvider,
    build_provider,
)
from vericlaim.llm.structured import InvalidAnswerError, UsageMeter, complete_structured
from vericlaim.orchestrator import build_default_pipeline

SETTINGS = Settings()
UNLABELLED = (
    "DEVIS DEV-HT-043-505    18/03/2026\n"
    "Piece              | Qte | Prix\n"
    "Element carrosserie | 1   | 1084\n"
    "Peinture            | 1   | 723\n"
    "Main d'oeuvre       | 6h  | 603\n"
    "                          2410 EUR\n"
)


class FakeProvider:
    """Replays scripted answers (str = text, Exception = raised) and records the prompts."""

    name = "fake"
    available = True

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    def complete(self, system: str, prompt: str, schema: dict[str, Any] | None) -> LLMResponse:
        self.prompts.append(prompt)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return LLMResponse(text=answer, input_tokens=1000, output_tokens=100)


GOOD_LETTER = json.dumps({"text": "rewritten"})


# ------------------------------------------------------------- structured calls


def test_valid_first_answer_needs_no_regeneration() -> None:
    meter = UsageMeter()
    result = complete_structured(
        FakeProvider(GOOD_LETTER), RewrittenLetter, "s", "p", SETTINGS, meter
    )
    assert result.value == RewrittenLetter(text="rewritten")
    assert (result.attempts, result.regenerations) == (1, 0)
    assert (meter.total.calls, meter.total.regenerations, meter.total.fallbacks) == (1, 0, 0)


def test_invalid_json_is_retried_twice_then_falls_back() -> None:
    meter = UsageMeter()
    provider = FakeProvider("{not json")
    result = complete_structured(provider, RewrittenLetter, "s", "p", SETTINGS, meter)
    assert result.value is None
    assert (result.attempts, result.regenerations) == (3, 2)
    assert (meter.total.calls, meter.total.regenerations, meter.total.fallbacks) == (3, 2, 1)
    assert "rejected" in provider.prompts[1]  # the retry says what was wrong


def test_second_answer_is_used_after_one_regeneration() -> None:
    meter = UsageMeter()
    provider = FakeProvider('{"wrong": 1}', GOOD_LETTER)
    result = complete_structured(provider, RewrittenLetter, "s", "p", SETTINGS, meter)
    assert result.value is not None and result.regenerations == 1
    assert meter.total.fallbacks == 0


def test_code_fences_are_tolerated() -> None:
    fenced = f"```json\n{GOOD_LETTER}\n```"
    result = complete_structured(
        FakeProvider(fenced), RewrittenLetter, "s", "p", SETTINGS, UsageMeter()
    )
    assert result.value is not None


def test_an_outage_is_not_retried() -> None:
    meter = UsageMeter()
    provider = FakeProvider(LLMUnavailable("down"))
    result = complete_structured(provider, RewrittenLetter, "s", "p", SETTINGS, meter)
    assert result.value is None and result.attempts == 1
    assert (meter.total.calls, meter.total.fallbacks) == (0, 1)


def test_a_failed_semantic_check_is_a_regeneration() -> None:
    def never(_answer: RewrittenLetter) -> None:
        raise InvalidAnswerError("not acceptable")

    meter = UsageMeter()
    result = complete_structured(
        FakeProvider(GOOD_LETTER), RewrittenLetter, "s", "p", SETTINGS, meter, check=never
    )
    assert result.value is None and meter.total.regenerations == 2


def test_retry_count_comes_from_config() -> None:
    meter = UsageMeter()
    no_retry = SETTINGS.model_copy(update={"llm_max_retries": 0})
    complete_structured(FakeProvider("{bad"), RewrittenLetter, "s", "p", no_retry, meter)
    assert (meter.total.calls, meter.total.regenerations) == (1, 0)


def test_cost_uses_configured_prices() -> None:
    meter = UsageMeter()
    complete_structured(FakeProvider(GOOD_LETTER), RewrittenLetter, "s", "p", SETTINGS, meter)
    expected_usd = (1000 * 4.0 + 100 * 20.0) / 1_000_000
    assert meter.total.cost_eur(SETTINGS) == pytest.approx(expected_usd * SETTINGS.usd_to_eur)


# ---------------------------------------------------------------------- providers


def test_offline_default_is_the_null_provider() -> None:
    provider = build_provider(Settings())
    assert isinstance(provider, NullProvider) and not provider.available
    with pytest.raises(LLMUnavailable):
        provider.complete("s", "p", None)


def test_anthropic_adapter_sends_a_json_schema_and_reads_usage() -> None:
    pytest.importorskip("anthropic")
    from vericlaim.llm.provider import AnthropicProvider

    calls: list[dict[str, Any]] = []

    def create(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=GOOD_LETTER)],
            usage=SimpleNamespace(input_tokens=42, output_tokens=7),
            stop_reason="end_turn",
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    response = AnthropicProvider(SETTINGS, client=client).complete("sys", "hi", {"type": "object"})
    assert response == LLMResponse(text=GOOD_LETTER, input_tokens=42, output_tokens=7)
    sent = calls[0]
    assert sent["model"] == SETTINGS.llm_model
    assert sent["output_config"]["format"] == {"type": "json_schema", "schema": {"type": "object"}}
    assert sent["output_config"]["effort"] == "low"


def test_anthropic_refusal_becomes_an_invalid_empty_answer() -> None:
    pytest.importorskip("anthropic")
    from vericlaim.llm.provider import AnthropicProvider

    def create(**_kwargs: Any) -> Any:
        return SimpleNamespace(
            content=[],
            usage=SimpleNamespace(input_tokens=5, output_tokens=0),
            stop_reason="refusal",
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    assert AnthropicProvider(SETTINGS, client=client).complete("s", "p", None).text == ""


# ---------------------------------------------------------------------- extraction


def _located(**fields: tuple[str, str] | None) -> str:
    body = {
        name: {"line": v[0], "fragment": v[1]} if (v := fields.get(name)) else {}
        for name in ("amount", "date", "zone", "reference")
    }
    return json.dumps(body)


def _rule_first(provider: FakeProvider) -> RuleFirstExtractor:
    return RuleFirstExtractor(LLMEstimateExtractor(provider, UsageMeter(), SETTINGS))


def test_llm_fills_an_unlabelled_estimate_with_values_parsed_by_rules() -> None:
    answer = _located(
        amount=("2410 EUR", "2410 EUR"),
        date=("DEVIS DEV-HT-043-505 18/03/2026", "18/03/2026"),
        reference=("DEVIS DEV-HT-043-505 18/03/2026", "DEV-HT-043-505"),
    )
    fields = _rule_first(FakeProvider(answer)).extract(UNLABELLED)
    assert fields.amount is not None and fields.amount.value == 2410.0
    assert fields.amount.source == "llm" and fields.currency == "EUR"
    assert fields.estimate_date is not None and fields.estimate_date.value == date(2026, 3, 18)
    assert fields.reference is not None and fields.reference.value == "DEV-HT-043-505"


def test_an_invented_line_is_rejected_then_the_rules_result_is_kept() -> None:
    invented = _located(amount=("Total TTC: 9800 EUR", "9800 EUR"))
    provider = FakeProvider(invented)
    fields = _rule_first(provider).extract(UNLABELLED)
    assert fields.amount is None  # never 9800: the line is not in the document
    assert len(provider.prompts) == 3


def test_a_fragment_without_a_readable_value_is_rejected() -> None:
    answer = _located(date=("DEVIS DEV-HT-043-505 18/03/2026", "DEVIS"))
    fields = _rule_first(FakeProvider(answer)).extract(UNLABELLED)
    assert fields.estimate_date is None


def test_the_llm_is_not_called_when_the_rules_found_everything() -> None:
    complete = (
        "Reference: DEV-1\nZone: aile avant gauche\n"
        "Montant total TTC: 1850 EUR\nDate du devis: 2026-11-18\n"
    )
    provider = FakeProvider(GOOD_LETTER)
    fields = _rule_first(provider).extract(complete)
    assert fields.missing() == [] and provider.prompts == []


def test_offline_extraction_never_calls_anything() -> None:
    extractor = RuleFirstExtractor(LLMEstimateExtractor(NullProvider(), UsageMeter(), SETTINGS))
    assert extractor.extract(UNLABELLED).amount is None


# ------------------------------------------------------------------- letter + pipeline


def test_rewriter_returns_the_template_when_the_llm_fails() -> None:
    rewriter = LLMLetterRewriter(FakeProvider("{bad"), UsageMeter(), SETTINGS)
    assert rewriter.rewrite("Dear policyholder", "en") == "Dear policyholder"


@pytest.mark.parametrize("provider", ["simulated_invalid_json", "simulated_unavailable"])
def test_a_broken_llm_never_changes_the_decisions(provider: str) -> None:
    offline = build_default_pipeline(CONTRACT, SETTINGS).run_batch(load_claims(CLAIMS, POLICIES))
    broken_settings = SETTINGS.model_copy(update={"llm_provider": provider})
    broken = build_default_pipeline(CONTRACT, broken_settings).run_batch(
        load_claims(CLAIMS, POLICIES)
    )
    for good, bad in zip(offline, broken, strict=True):
        assert good.decision.model_dump(exclude={"trace"}) == bad.decision.model_dump(
            exclude={"trace"}
        )
        assert bad.letter == draft_letter(bad.decision, "en")  # template kept
        trace = bad.decision.trace
        assert trace is not None and trace.llm_fallbacks >= 1
    regenerations = sum(r.decision.trace.llm_regenerations for r in broken if r.decision.trace)
    assert (regenerations > 0) == (provider == "simulated_invalid_json")


def test_offline_trace_records_zero_llm_usage() -> None:
    result = build_default_pipeline(CONTRACT, SETTINGS).run_claim(load_claims(CLAIMS, POLICIES)[0])
    trace = result.decision.trace
    assert trace is not None
    assert (trace.llm_calls, trace.llm_fallbacks, trace.llm_cost_eur) == (0, 0, 0.0)


def test_env_file_names_select_the_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "simulated_unavailable")
    monkeypatch.setenv("LLM_MODEL", "claude-sonnet-5-5")
    settings = Settings()
    assert (settings.llm_provider, settings.llm_model) == (
        "simulated_unavailable",
        "claude-sonnet-5-5",
    )


def test_api_key_is_never_shown(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-real-key")
    settings = Settings()
    assert "sk-test" not in repr(settings) and "sk-test" not in str(settings.model_dump())
