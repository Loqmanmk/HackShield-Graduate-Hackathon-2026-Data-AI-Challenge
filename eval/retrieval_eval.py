"""Retrieval quality: recall@k of the required clauses, from the dataset's expected results.

Required clauses come from `expected-results.json` (`required_citations`), never from code.
Usage: python -m eval.retrieval_eval [--claims ...] [--out results/retrieval.json]
"""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from vericlaim.agents.contract_agent import ContractAgent
from vericlaim.contract import load_contract
from vericlaim.intake import load_claims
from vericlaim.retrieval import BM25Retriever

DATASET = Path("data/synthetic-dataset")
KS = (1, 3, 5)

logger = logging.getLogger(__name__)


def recall_at_k(ranked_ids: Sequence[str], required: Sequence[str], k: int) -> float:
    """Share of required clauses found in the first k; 1.0 when nothing is required."""
    if not required:
        return 1.0
    top = set(ranked_ids[:k])
    return sum(r in top for r in required) / len(required)


def evaluate(claims: Path, policies: Path, contract: Path, expected: Path) -> dict[str, Any]:
    clauses = load_contract(contract)
    agent = ContractAgent(clauses, BM25Retriever(clauses))
    required = {e["claim_id"]: e["required_citations"] for e in _read(expected)}
    cases = []
    for ctx in load_claims(claims, policies):
        if ctx.claim_id not in required:
            continue
        evidences = sorted(agent.run(ctx).evidences, key=lambda e: e.attributes["retrieval_rank"])
        ranked = [e.attributes["clause_id"] for e in evidences]
        needed = required[ctx.claim_id]
        cases.append(
            {
                "claim_id": ctx.claim_id,
                "required": needed,
                "ranking": ranked,
                **{f"recall@{k}": recall_at_k(ranked, needed, k) for k in KS},
            }
        )
    mean = {f"recall@{k}": _mean([c[f"recall@{k}"] for c in cases]) for k in KS}
    return {"retriever": "bm25", "n_cases": len(cases), "mean": mean, "cases": cases}


def markdown_table(report: dict[str, Any]) -> str:
    head = "| Case | Required | Top-3 | " + " | ".join(f"R@{k}" for k in KS) + " |"
    rows = [head, "|---|---|---|" + "---|" * len(KS)]
    for c in report["cases"]:
        recalls = " | ".join(f"{c[f'recall@{k}']:.2f}" for k in KS)
        rows.append(
            f"| {c['claim_id']} | {', '.join(c['required'])} | {', '.join(c['ranking'][:3])} "
            f"| {recalls} |"
        )
    means = " | ".join(f"**{report['mean'][f'recall@{k}']:.2f}**" for k in KS)
    rows.append(f"| **mean** | | | {means} |")
    return "\n".join(rows)


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--claims", type=Path, default=DATASET / "claims.json")
    parser.add_argument("--policies", type=Path, default=DATASET / "policies.json")
    parser.add_argument(
        "--contract", type=Path, default=DATASET / "contracts" / "auto-policy-synthetic.md"
    )
    parser.add_argument("--expected", type=Path, default=DATASET / "expected-results.json")
    parser.add_argument("--out", type=Path, default=Path("results/retrieval.json"))
    args = parser.parse_args(argv)
    report = evaluate(args.claims, args.policies, args.contract, args.expected)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(markdown_table(report))


if __name__ == "__main__":
    main()
