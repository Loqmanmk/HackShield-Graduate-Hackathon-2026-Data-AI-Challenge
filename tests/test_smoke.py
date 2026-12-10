"""Smoke tests: the scaffold imports cleanly and the starter data is readable."""

import ast
import importlib
import json
from pathlib import Path

import pytest

import vericlaim

ROOT = Path(__file__).resolve().parents[1]

MODULES = [
    "vericlaim",
    "vericlaim.config",
    "vericlaim.schemas",
    "vericlaim.errors",
    "vericlaim.intake",
    "vericlaim.consistency",
    "vericlaim.fraud",
    "vericlaim.arbiter",
    "vericlaim.citations",
    "vericlaim.letter",
    "vericlaim.orchestrator",
    "vericlaim.cli",
    "vericlaim.agents",
    "vericlaim.agents.base",
    "vericlaim.agents.form_agent",
    "vericlaim.agents.document_agent",
    "vericlaim.agents.image_agent",
    "vericlaim.agents.contract_agent",
    "vericlaim.agents.attachment_agent",
    "vericlaim.money",
    "vericlaim.llm",
    "vericlaim.llm.provider",
    "vericlaim.llm.structured",
]


@pytest.mark.parametrize("name", MODULES)
def test_module_imports_and_has_docstring(name: str) -> None:
    module = importlib.import_module(name)
    assert module.__doc__ and module.__doc__.strip()


def test_version() -> None:
    assert vericlaim.__version__ == "0.1.0"


def test_cli_requires_a_command() -> None:
    from vericlaim.cli import main

    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == 2


def test_starter_data_loads() -> None:
    claims = json.loads((ROOT / "data/synthetic-dataset/claims.json").read_text(encoding="utf-8"))
    schema = json.loads((ROOT / "contracts/evidence-store.schema.json").read_text(encoding="utf-8"))
    assert len(claims) == 4
    assert schema["title"] == "VeriClaim EvidenceStore"


def test_arbiter_does_not_import_file_io() -> None:
    """Early guard for the blind-arbiter rule: no loaders or filesystem imports."""
    tree = ast.parse((ROOT / "vericlaim/arbiter.py").read_text(encoding="utf-8"))
    forbidden = {"pathlib", "os", "io", "shutil", "vericlaim.intake", "vericlaim.agents"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Call) and getattr(node.func, "id", None) == "open":
            pytest.fail("arbiter.py calls open()")
    assert not any(m == f or m.startswith(f + ".") for m in imported for f in forbidden)
