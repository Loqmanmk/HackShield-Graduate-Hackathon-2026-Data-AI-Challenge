"""Shared paths and helpers for building claim files on disk."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SYN_DIR = ROOT / "data" / "synthetic-dataset"
SAMPLE_DIR = ROOT / "data" / "sample-claim"
CLAIMS = SYN_DIR / "claims.json"
POLICIES = SYN_DIR / "policies.json"
CONTRACT = SYN_DIR / "contracts" / "auto-policy-synthetic.md"
EXPECTED = SYN_DIR / "expected-results.json"
SAMPLE_CLAIM = SAMPLE_DIR / "claim.json"
SAMPLE_TXT = SAMPLE_DIR / "repair-estimate.txt"
SAMPLE_PDF = SAMPLE_DIR / "repair-estimate.pdf"


def base_claim(**overrides: Any) -> dict[str, Any]:
    """A valid synthetic-layout claim (no attachments) to mutate in tests."""
    claim: dict[str, Any] = {
        "claim_id": "CLM-TEST-001",
        "policy_id": "POL-SYN-AUTO-001",
        "incident": {"date": "2026-11-17", "type": "collision", "description": "Test impact."},
        "estimated_amount_eur": 1000,
        "attachments": [],
    }
    claim.update(overrides)
    return claim


def write_claim_dir(
    folder: Path,
    claim: dict[str, Any],
    files: dict[str, bytes] | None = None,
    copies: list[Path] | None = None,
) -> Path:
    """Write `claim.json` plus attachment files into `folder`; return the claim path."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, payload in (files or {}).items():
        (folder / name).write_bytes(payload)
    for source in copies or []:
        shutil.copy(source, folder / source.name)
    claim_path = folder / "claim.json"
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    return claim_path
