"""Command-line entry point: ``python -m vericlaim run|batch``.

- ``run <claims.json> [--index N]``: one claim; prints its result as JSON (and writes it
  when ``--out`` is given).
- ``batch <claims.json> --out results/``: every claim of the file (cross-claim checks on),
  one ``<claim_id>.json`` each, plus ``example-decision.json`` and a summary table.

- ``eval [--cases eval/holdout] [--out results/metrics.json]``: metrics on the holdout and
  the public set (delegates to ``eval/evaluate.py``, imported only for this command, so the
  library never depends on the evaluation code).

The policies and contract default to the files next to the claims file (``policies.json``,
``contracts/*.md``).
This is the only module that prints: library code logs.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from vericlaim.config import Settings
from vericlaim.contract import ContractError
from vericlaim.intake import load_claim, load_claims
from vericlaim.orchestrator import ClaimResult, Pipeline, build_default_pipeline

EXIT_OK, EXIT_USAGE = 0, 2
EXAMPLE_FIELDS = (
    "claim_id", "decision", "route", "fraud_score", "fraud_risk", "fraud_signals",
    "eligible_amount_eur", "citations", "confidence", "needs_human_review", "explanation",
    "status",
)  # fmt: skip
_UNSAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    args, extra = _parser().parse_known_args(argv)
    if args.command == "eval":
        return _eval(extra)
    if extra:
        _parser().error(f"unrecognized arguments: {' '.join(extra)}")
    policies = args.policies or _default_policies(args.claims)
    try:
        pipeline = build_default_pipeline(
            args.contract or _default_contract(args.claims), Settings()
        )
    except ContractError as exc:
        print(f"error: unusable contract: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if args.command == "run":
        return _run(pipeline, args.claims, policies, args.index, args.out)
    return _batch(pipeline, args.claims, policies, args.out)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vericlaim", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("run", "decide one claim"), ("batch", "decide every claim")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("claims", type=Path, help="claims file (JSON list or one claim)")
        command.add_argument("--policies", type=Path, help="default: policies.json beside it")
        command.add_argument("--contract", type=Path, help="default: contracts/*.md beside it")
        command.add_argument("--out", type=Path, required=name == "batch")
        if name == "run":
            command.add_argument("--index", type=int, default=0, help="claim position")
    commands.add_parser(
        "eval", help="metrics on holdout + public set (see python -m eval.evaluate --help)"
    )
    return parser


def _eval(argv: list[str]) -> int:
    """Lazy import: `eval/` is a dev tool beside the package, not part of it."""
    from eval.evaluate import main as evaluate_main

    return evaluate_main(argv)


def _run(
    pipeline: Pipeline, claims: Path, policies: Path | None, index: int, out: Path | None
) -> int:
    result = pipeline.run_claim(load_claim(claims, policies, index=index))
    if out is not None:
        _write(out, result)
    print(json.dumps(_payload(result), indent=2, ensure_ascii=False))
    return EXIT_OK


def _batch(pipeline: Pipeline, claims: Path, policies: Path | None, out: Path) -> int:
    results = pipeline.run_batch(load_claims(claims, policies))
    for result in results:
        _write(out, result)
    if results:
        example = next((r for r in results if r.decision.decision == "covered"), results[0])
        _write_json(out / "example-decision.json", _example(example))
    print(_summary(results))
    return EXIT_OK


# ------------------------------------------------------------------------ outputs


def _payload(result: ClaimResult) -> dict[str, Any]:
    return {
        "decision": result.decision.model_dump(mode="json"),
        "letter": result.letter,
        "letters": result.letters,
        "evidence_store": result.store.to_contract_json(),
    }


def _example(result: ClaimResult) -> dict[str, Any]:
    """The RESULTS_EXPECTATIONS.md shape (+ fraud_risk and status), without the trace."""
    decision = result.decision.model_dump(mode="json")
    return {field: decision[field] for field in EXAMPLE_FIELDS}


def _write(out: Path, result: ClaimResult) -> None:
    name = _UNSAFE_FILENAME_RE.sub("_", result.decision.claim_id)
    _write_json(out / f"{name}.json", _payload(result))


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _summary(results: Sequence[ClaimResult]) -> str:
    rows = [
        "| Claim | Decision | Route | Fraud | Score | Eligible EUR | Clauses | Status | ms |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for result in results:
        d = result.decision
        clauses = ", ".join(c for c in d.citations if c.startswith("C-"))
        eligible = "" if d.eligible_amount_eur is None else f"{d.eligible_amount_eur:g}"
        latency = d.trace.total_latency_ms if d.trace else 0.0
        rows.append(
            f"| {d.claim_id} | {d.decision} | {d.route} | {d.fraud_risk} | "
            f"{d.fraud_score or 0:.2f} | {eligible} | {clauses} | {d.status} | {latency:.1f} |"
        )
    return "\n".join(rows)


# ----------------------------------------------------------------------- defaults


def _default_policies(claims: Path) -> Path | None:
    candidate = claims.parent / "policies.json"
    return candidate if candidate.is_file() else None


def _default_contract(claims: Path) -> Path:
    """The single contract beside the claims; a missing one is reported as ContractError."""
    found = sorted((claims.parent / "contracts").glob("*.md"))
    if not found:
        raise ContractError(f"no contract found in {claims.parent / 'contracts'}; pass --contract")
    return found[0]
