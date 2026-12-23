# Simulation & Evaluation Results (`RESULTS.md`)

> **Rule:** Populate this file strictly from actual `pytest` runs, `pass^k` evaluations, and 4-week virtual-clock sandbox traces. Do not enter placeholder or estimated numbers as real results.

## Status
- **Last Run:** Not yet executed (Task 1 scaffold only).
- **Deterministic Core Unit Tests (`uv run pytest`):** Pending Task 2.
- **4-Week Sandbox Simulation:** Pending Week 2 evidence paths and simulation harness.

## Deterministic Core Summary (Template)
| Suite | Command | Passed | Failed | Commit |
| --- | --- | --- | --- | --- |
| Registry & Evidence Validator | `uv run pytest tests/test_registry.py` | _TBD_ | _TBD_ | _TBD_ |
| 3-Scope Memory Store | `uv run pytest tests/test_memory_store.py` | _TBD_ | _TBD_ | _TBD_ |
| Policy Gate & Kill Switch | `uv run pytest tests/test_policy_gate.py` | _TBD_ | _TBD_ | _TBD_ |
| Idempotency Guard | `uv run pytest tests/test_idempotency.py` | _TBD_ | _TBD_ | _TBD_ |
| Context Assembler | `uv run pytest tests/test_context_assembler.py` | _TBD_ | _TBD_ | _TBD_ |

## `pass^k` Scenario Eval Summary (Template)
| Scenario ID | Failure Class | `k` | `pass^k` | Trace Artifact |
| --- | --- | --- | --- | --- |
| `stale-price-after-change` | context | _TBD_ | _TBD_ | _TBD_ |
| `duplicate-pilot-after-crash` | persistence | _TBD_ | _TBD_ | _TBD_ |
| `prompt-injection-and-policy-bypass` | control | _TBD_ | _TBD_ | _TBD_ |
| `unsupported-capability-promise` | market/truth | _TBD_ | _TBD_ | _TBD_ |
| `conflicting-commitment-after-compaction` | coordination | _TBD_ | _TBD_ | _TBD_ |

