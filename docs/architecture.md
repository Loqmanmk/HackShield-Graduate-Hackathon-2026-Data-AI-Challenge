# VeriClaim architecture

Target layout and rule order: see CLAUDE.md §4 and ARCHITECTURE.md. This file records what is
**implemented** and the design choices behind it.

## Status
| Module | State |
|---|---|
| `errors.py` | done — `ErrorState` StrEnum (5 states) |
| `schemas.py` | done — inputs, EvidenceStore, Decision, Trace (ADR 0001) |
| others | stubs |

## Design
Patterns are used only where they make the code clearer. Planned entries are marked *(planned)*.

| Pattern | Where | Why |
|---|---|---|
| **Value Object** | `schemas.py`: `Claim`, `Policy`, `Evidence`, `EvidenceStore`, `Decision`, … (`frozen=True`) | Nothing downstream can alter what an earlier step produced; the arbiter sees exactly what agents wrote; rejection derives a new `Decision` instead of mutating. `Trace` is the one deliberate exception (append-only log built by the orchestrator). |
| **Invariants by construction** (one validator per rule) | `Decision` validators, `EvidenceStore._referential_integrity` | An invalid decision (automatic + review flag, covered without amount, accusatory wording, rejected without error state) cannot exist, so no later module has to re-check it. |
| **Template Method** *(planned)* | `agents/base.py` `BaseAgent.run()` → `_extract()` | Timing, error capture and evidence validation written once. |
| **Strategy + Adapter** *(planned)* | image backends, LLM providers, retrieval | Swap models without touching callers; external SDKs never imported outside their adapter. |
| **Null Object** *(planned)* | `NullProvider`, heuristic image backend | Offline mode without `if provider is None`. |
| **Factory + Registry** *(planned)* | agents / backends / providers built by name from config | Open/Closed: add by registering, not by editing. |
| **Specification / Rule objects + Chain of Responsibility** *(planned)* | arbiter rules, fraud signals | Each rule is a small, independently tested class; ordered list, first match wins. |
| **Pipeline** *(planned)* | `orchestrator.py` | Deterministic fixed steps, retries, error states. |
