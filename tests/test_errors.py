"""ErrorState must expose exactly the states required by ARCHITECTURE.md."""

import json

from vericlaim.errors import ErrorState


def test_error_states_match_spec() -> None:
    assert {e.value for e in ErrorState} == {
        "invalid_input",
        "low_quality",
        "extraction_failed",
        "citation_invalid",
        "needs_human_review",
    }


def test_error_state_serializes_as_plain_string() -> None:
    assert json.dumps({"state": ErrorState.CITATION_INVALID}) == '{"state": "citation_invalid"}'
    assert ErrorState("low_quality") is ErrorState.LOW_QUALITY
