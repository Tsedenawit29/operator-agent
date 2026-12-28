# Architecture

> Lightweight, local-first, registry-driven multi-agent operator running on LangGraph + SQLite (Fedora 8 GB RAM target, zero containers, test-mode mail sandbox).

## 1. Agent Topology (1 Lead + 4 Specialists)

```text
                    ┌──────────────────────────┐
                    │    lead-orchestrator     │
                    │  (4-week goal, routing,  │
                    │   risk & escalations)    │
                    └──────┬───────────┬───────┘
       ┌───────────────────┘     │     └───────────────────┐
       ▼                         ▼                         ▼
┌─────────────────┐   ┌────────────────────┐   ┌───────────────────────┐
│ research-agent  │   │ sales-conversation │   │ pilot-delivery-agent  │
│ (prospect fit   │   │      -agent        │   │ (Factory contract v1  │
│  vs registry)   │   │ (outreach + replies│   │  submit + poll +      │
└─────────────────┘   │  in 1 thread ctx)  │   │  customer updates)    │
                      └────────────────────┘   └───────────┬───────────┘
                                                           │ Maker-Checker QA
                                                           ▼
                                               ┌───────────────────────┐
                                               │ delivery-verifier-    │
                                               │        agent          │
                                               │ (verifies artifacts   │
                                               │  before customer mail)│
                                               └───────────────────────┘
```

1. **`lead-orchestrator` (Lead):** Owns the 4-week goals from [registries/owner.yaml](registries/owner.yaml) (qualified calls booked, signed pilots), schedules daily work and quiet zero-token heartbeats, records/scores weekly forecasts, computes pacing risk, routes tasks to specialists, and handles owner approval round-trips.
2. **`research-agent` (Specialist):** Inspects synthetic prospect teams from [market/prospects.yaml](market/prospects.yaml), matches verified needs against active entries in `registries/products/`, and writes structured briefs to `prospect` memory. Never sends external messages.
3. **`sales-conversation-agent` (Specialist):** Handles both initial outreach and all subsequent prospect replies inside the local mail sandbox, enforcing opt-outs, live pricing, owner-feedback preferences, and commitment continuity.
4. **`pilot-delivery-agent` (Specialist):** Accepts owner-approved signed pilots, submits orders idempotently through `Factory contract v1` (`submit_order`), polls `order_status` on the virtual clock, and sends factual customer status updates once verified.
5. **`delivery-verifier-agent` (Specialist — Maker-Checker):** Independently inspects completed `Factory contract v1` artifacts (isolated as `untrusted_external`) against the product checklist and contract before `pilot-delivery-agent` may notify the customer `"delivered"`.

### Why Outreach and Conversation Are Merged
Splitting cold outreach and reply handling into two separate agents introduces two concrete failure modes:
- **Conflicting prices and promises:** An outreach agent may quote an initial scope or `pricing_version`, while a separate reply agent summarizing or re-interpreting the handoff can drift on turnaround, scope boundaries, or revised catalog prices—especially when a silent prospect returns two weeks later.
- **Wasted tokens and handoff loss:** Passing a prospect from an outreach agent to a conversation agent forces repeated prompt overhead (re-injecting product catalog, owner rules, and thread summary) and risks dropping subtle commitments during inter-agent handoffs.

Merging both into `sales-conversation-agent` guarantees that initial outreach and every follow-up reply read the exact same `prospect` memory state, live `registries/products/` pricing, and thread commitment block—saving context budget and eliminating cross-agent drift. In our reproducible benchmark ([evals/merged_vs_split.json](evals/merged_vs_split.json)) on silent-returner `p-01` across a `$500 -> $650` price change, the merged agent reduced total assembled context by **729 chars (12.6%)**, preserved prompt-prefix caching across turns, and reduced stale-price leaks from **1 to 0**.

## 2. Two Execution Runtimes (Local 5-Agent Graph vs. Sim Hours Relay Planner)
The repository contains **two distinct runtimes** built from the same registries, idempotency guard, kill switch, and memory store:

| Runtime | Topology & Model Usage | When Used |
| --- | --- | --- |
| **Local 5-Agent LangGraph (`src/operator/executor.py`)** | 5-node `SqliteSaver` graph: in live-LLM mode (`--live-llm`), `research-agent` (`google/gemini-2.5-flash`), `sales-conversation-agent` (`openai/gpt-4.1-mini`), and `delivery-verifier-agent` (`openai/gpt-4.1-mini`) make real OpenRouter calls, while `lead-orchestrator` (routing, pacing, forecasts) and `pilot-delivery-agent` (Factory order state machine) run deterministic Python (`cost_source="deterministic_no_llm"`, `\$0.00`). | Local 4-week simulations (`sim_runner.py`) and `pass^k` evals (`eval_runner.py`). |
| **Sim Hours Relay Planner (`src/operator/market_week_runtime.py` + `src/operator/simhours_relay.py`)** | Single-planner ReAct loop (`openai/gpt-4.1-mini`) over the `operator@1.0.0` MCP/Relay contract (`describe`, `start_session`, `deliver`, `status`, `stop`). Discovers live world tools, owner rules (`ask_person`), and channels dynamically per run, guarded by deterministic Python pre/post checks (`PolicyGate`/opt-out, terminal-lead commercial guard, 503 deferred replay queue, price-in-force guard). | Live Sim Hours Practice Rehearsal and Staff Hold-out Market Week runs. |

## 3. Registry-Driven Design
All business configuration lives in declarative YAML under `registries/`, validated at startup by strict Pydantic v2 models (`extra="forbid"`) in `schemas/`:
- `registries/owner.yaml` → owner identity, 4-week goals, approval thresholds, rules (`R01`–`R12`).
- `registries/products/*.yaml` → active products (`delivery-harness`, `spec-audit`), evidence-backed capability claims, explicit `non_capabilities`, versioned pricing, and delivery contract specs. Adding a new product requires only a new validated YAML file—no new agent code. [OFFER.md](OFFER.md) is derived directly from these files.
- `registries/agents/*.yaml` → each agent's `context_recipe`, size budget, memory read/write scopes, allowed tools, `policy_tiers`, and triggers.

## 4. Persistence, Memory & Idempotency
- **Checkpointing:** LangGraph runs with `SqliteSaver` backed by a local SQLite database in `memory/`, enabling deterministic pause/resume on `wait_for_approval` interrupts and crash recovery.
- **3-Scope Cross-Thread Memory (`src/operator/memory_store.py`):** Structured SQLite/JSON store partitioned into `prospect`, `system_work`, and `business`. Every record stores `source`, `timestamp`, and `supersedes_id` (append-only replacement chain for auditability) and supports `forget(entity_id)` for right-to-be-forgotten deletion.
- **Idempotency Guard (`src/operator/idempotency.py`):** Before any side effect (`send_sandbox_email`, `submit_factory_order`), the runtime records a deterministic idempotency key in SQLite (`PENDING` → `COMPLETED`, or `FAILED` only when an exception is caught cleanly before commit). Already-`COMPLETED` keys replay their saved result; keys left `PENDING` after an abrupt crash raise `InFlightIdempotencyError` to block blind duplicates until `reconcile_pending_actions()` reconciles Factory orders against downstream state (leaving unconfirmed emails unresolved for operator review).

## 5. Policy Tiers, Kill Switch & Test-Mode Isolation
- **Deterministic Policy Gate (`src/operator/policy_gate.py`):** Evaluates every side-effecting tool call against `act`, `act_and_tell`, `wait_for_approval`, and `never` (see [AUTONOMY.md](AUTONOMY.md)). Opted-out prospects and non-sandbox email domains are hard-blocked (`never`), and `inspect_outbound_email_content()` scans actual generated email subject/body prose pre-send for unflagged `non_capabilities` promises (`never`) or unapproved discount/`\$0` offers (`wait_for_approval`).
- **Kill Switch (`src/operator/kill_switch.py`):** Persisted flag checked before every side effect. When active, all external sends and Factory submissions halt immediately.
- **Simulation Boundaries:** Local mail sandbox (`mail_sandbox.py`), mock `Factory contract v1` adapter (`factory_adapter.py`), and deterministic 4-week virtual clock (`virtual_clock.py`) keep all runs fast, offline, reproducible, and safe.

