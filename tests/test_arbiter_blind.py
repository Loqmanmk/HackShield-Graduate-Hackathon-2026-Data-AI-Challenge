"""Rule 1 (blind arbiter), proven two ways.

1. Static: arbiter.py, and every vericlaim module it pulls in, imports nothing that can
   reach files (loaders, agents, pathlib, os, io...) and never calls `open`.
2. Dynamic: build the stores, delete every raw file, and the arbiter decides the same.
"""

from __future__ import annotations

import ast
import json
import shutil
from pathlib import Path

import pytest

import vericlaim
from tests.conftest import SAMPLE_DIR, SYN_DIR
from vericlaim import arbiter
from vericlaim.config import Settings
from vericlaim.intake import load_claims
from vericlaim.orchestrator import build_default_pipeline
from vericlaim.schemas import EvidenceStore

PACKAGE_DIR = Path(vericlaim.__file__).parent
ALLOWED_VERICLAIM = {
    "vericlaim.arbiter",
    "vericlaim.config",
    "vericlaim.coverage",
    "vericlaim.errors",
    "vericlaim.evidence_view",
    "vericlaim.money",
    "vericlaim.schemas",
    "vericlaim.zones",
}
FORBIDDEN_MODULES = {"os", "io", "pathlib", "shutil", "glob", "subprocess", "urllib", "socket"}


def _module_file(module: str) -> Path:
    relative = module.split(".")[1:]
    package_init = PACKAGE_DIR.joinpath(*relative, "__init__.py")
    return (
        package_init
        if package_init.exists()
        else PACKAGE_DIR.joinpath(*relative).with_suffix(".py")
    )


def _imports(module: str) -> set[str]:
    tree = ast.parse(_module_file(module).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            if node.module == "vericlaim":  # `from vericlaim import x`
                found |= {f"vericlaim.{alias.name}" for alias in node.names}
    return found


def _closure(root: str) -> tuple[set[str], set[str]]:
    """(vericlaim modules reached, every top-level external module they import)."""
    seen: set[str] = set()
    external: set[str] = set()
    pending = [root]
    while pending:
        module = pending.pop()
        if module in seen:
            continue
        seen.add(module)
        for imported in _imports(module):
            if imported.startswith("vericlaim"):
                pending.append(imported)
            else:
                external.add(imported.split(".")[0])
    return seen, external


def test_arbiter_reaches_only_allowed_modules() -> None:
    reached, external = _closure("vericlaim.arbiter")
    assert reached <= ALLOWED_VERICLAIM, reached - ALLOWED_VERICLAIM
    assert not external & FORBIDDEN_MODULES, external & FORBIDDEN_MODULES


@pytest.mark.parametrize("module", sorted(ALLOWED_VERICLAIM))
def test_no_file_access_calls(module: str) -> None:
    tree = ast.parse(_module_file(module).read_text(encoding="utf-8"))
    calls = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert not calls & {"open", "exec", "eval", "__import__"}


def test_decide_signature_takes_only_store_and_settings() -> None:
    assert list(arbiter.decide.__annotations__) == ["store", "settings", "rules", "return"]


def test_arbiter_decides_the_same_with_raw_files_deleted(tmp_path: Path) -> None:
    """Copy the public cases, build every store, delete the raw files, decide again."""
    work = tmp_path / "data"
    shutil.copytree(SYN_DIR, work / "synthetic-dataset")
    shutil.copytree(SAMPLE_DIR, work / "sample-claim")
    claims = work / "synthetic-dataset" / "claims.json"
    contract = work / "synthetic-dataset" / "contracts" / "auto-policy-synthetic.md"
    pipeline = build_default_pipeline(contract, Settings())
    results = pipeline.run_batch(load_claims(claims, work / "synthetic-dataset" / "policies.json"))
    stores = [json.loads(r.store.model_dump_json()) for r in results]

    shutil.rmtree(work)  # claim files, attachments, policies, contract: all gone
    assert not work.exists()

    for result, raw_store in zip(results, stores, strict=True):
        blind = arbiter.decide(EvidenceStore.model_validate(raw_store), Settings())
        expected = result.decision
        assert (blind.decision, blind.route, blind.citations) == (
            expected.decision,
            expected.route,
            expected.citations,
        )
        assert blind.eligible_amount_eur == expected.eligible_amount_eur
