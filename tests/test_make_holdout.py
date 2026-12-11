"""Holdout generator: size, determinism, label integrity, rule-7 hygiene, pipeline smoke.

Accuracy against the labels is deliberately NOT asserted here: that is Phase 10's metric,
and asserting it would turn the holdout into a tuning set.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from eval.holdout_labels import load_labels
from eval.make_holdout import CATEGORIES, generate, main
from tests.conftest import CLAIMS
from vericlaim.config import Settings
from vericlaim.intake import load_claims
from vericlaim.orchestrator import build_default_pipeline

SEED = 2026


@pytest.fixture(scope="module")
def holdout(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("holdout")
    generate(out, SEED)
    return out


def _json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def test_generates_at_least_40_cases_each_with_one_label(holdout: Path) -> None:
    claims = _json(holdout / "claims.json")
    assert isinstance(claims, list) and len(claims) >= 40
    ids = [claim["claim_id"] for claim in claims]
    assert len(set(ids)) == len(ids)
    labels = load_labels(holdout / "labels.json")
    assert set(labels) == set(ids)


def test_never_reuses_public_claim_ids(holdout: Path) -> None:
    public = {claim["claim_id"] for claim in _json(CLAIMS)}  # type: ignore[union-attr]
    held = {claim["claim_id"] for claim in _json(holdout / "claims.json")}  # type: ignore[union-attr]
    assert not public & held
    assert all(claim_id.startswith("CLM-HO-") for claim_id in held)


def test_same_seed_is_byte_identical(holdout: Path, tmp_path: Path) -> None:
    generate(tmp_path / "again", SEED)
    first = _json(holdout / "manifest.json")
    second = _json(tmp_path / "again" / "manifest.json")
    assert first == second


def test_another_seed_changes_the_values(holdout: Path, tmp_path: Path) -> None:
    generate(tmp_path / "other", SEED + 1)
    assert _json(holdout / "claims.json") != _json(tmp_path / "other" / "claims.json")


def test_every_category_present_and_enough_hard_cases(holdout: Path) -> None:
    labels = load_labels(holdout / "labels.json").values()
    assert {label.category for label in labels} == set(CATEGORIES)
    difficulty = Counter(label.difficulty for label in labels)
    assert difficulty["borderline"] + difficulty["hard"] >= 0.2 * len(labels)
    assert any(label.suspicious for label in labels)
    assert any(label.perturbation_of for label in labels)
    assert any(label.simulation for label in labels)


def test_perturbations_point_to_existing_base_cases(holdout: Path) -> None:
    labels = load_labels(holdout / "labels.json")
    for label in labels.values():
        if label.perturbation_of is not None:
            assert label.perturbation_of in labels
            assert labels[label.perturbation_of].perturbation_of is None


def test_only_the_metadata_trap_svg_carries_title_or_desc(holdout: Path) -> None:
    """Rule 7 hygiene: no generated image leaks its answer as text."""
    with_text = [
        svg.name
        for svg in (holdout / "attachments").rglob("*.svg")
        if re.search(r"<(title|desc|text)\b", svg.read_text(encoding="utf-8"))
    ]
    assert len(with_text) == 1 and "metadata-trap" in with_text[0]


def test_attachments_exist_except_the_deliberately_missing_ones(holdout: Path) -> None:
    labels = load_labels(holdout / "labels.json")
    for claim in _json(holdout / "claims.json"):  # type: ignore[union-attr]
        missing = [p for p in claim["attachments"] if not (holdout / p).is_file()]
        expected_missing = labels[claim["claim_id"]].category == "attachment_not_found"
        assert bool(missing) == expected_missing, claim["claim_id"]


def test_policies_and_contract_are_beside_the_claims(holdout: Path) -> None:
    policies = {p["policy_id"] for p in _json(holdout / "policies.json")}  # type: ignore[union-attr]
    used = {c["policy_id"] for c in _json(holdout / "claims.json")}  # type: ignore[union-attr]
    assert used <= policies
    assert len(list((holdout / "contracts").glob("*.md"))) == 1


def test_refuses_to_wipe_a_folder_it_did_not_generate(tmp_path: Path) -> None:
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "notes.txt").write_text("keep me", encoding="utf-8")
    assert main(["--out", str(foreign)]) == 2
    assert (foreign / "notes.txt").is_file()


def test_pipeline_runs_the_whole_holdout_with_zero_invalid_citations(holdout: Path) -> None:
    """Smoke only: no crash, a decision per claim, no rejected citation."""
    settings = Settings()
    contract = next((holdout / "contracts").glob("*.md"))
    pipeline = build_default_pipeline(contract, settings)
    contexts = load_claims(holdout / "claims.json", holdout / "policies.json", settings)
    results = pipeline.run_batch(contexts)
    assert len(results) == len(contexts)
    states = [e.state.value for r in results for e in r.decision.errors]
    assert "citation_invalid" not in states


def test_expected_fields_describe_the_written_files(holdout: Path) -> None:
    """Extraction truth (Phase 10): one image entry per image, estimate truth only if readable."""
    labels = load_labels(holdout / "labels.json")
    for claim in _json(holdout / "claims.json"):  # type: ignore[union-attr]
        fields = labels[claim["claim_id"]].expected_fields
        assert fields is not None
        names = [Path(p).name for p in claim["attachments"] if (holdout / p).is_file()]
        images = [n for n in names if not n.startswith("estimate")]
        assert len(fields.image_damage) == len(images), claim["claim_id"]
        readable = any(n in ("estimate.txt", "estimate.pdf") for n in names)
        if fields.estimate_amount_eur is not None:
            assert readable, claim["claim_id"]
        if "estimate.txt" in names and fields.estimate_reference is not None:
            text = (holdout / "attachments" / claim["claim_id"] / "estimate.txt").read_text(
                encoding="utf-8"
            )
            assert fields.estimate_reference in text


def test_test_role_uses_its_own_ids_and_never_reuses_an_estimate(
    holdout: Path, tmp_path: Path
) -> None:
    """ADR 0008: the test set shares no claim id and no estimate file with validation."""
    generate(tmp_path / "test", SEED + 1, role="test")
    test_claims = _json(tmp_path / "test" / "claims.json")
    assert all(c["claim_id"].startswith("CLM-HT-") for c in test_claims)  # type: ignore[union-attr]
    manifest = _json(tmp_path / "test" / "manifest.json")
    assert manifest["role"] == "test"  # type: ignore[index]

    def estimates(folder: Path) -> set[str]:
        sha = _json(folder / "manifest.json")["sha256"]  # type: ignore[index]
        return {h for name, h in sha.items() if "/estimate" in name}

    assert not estimates(holdout) & estimates(tmp_path / "test")
