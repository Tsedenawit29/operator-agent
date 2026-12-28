# Operator Agent

A lightweight, registry-driven, multi-agent **Operator Agent** built in Python with `uv`, LangGraph, and SQLite. Designed to run locally on a Fedora workstation with 8 GB RAM—no containers, no cloud services, no real emails, and zero real PII.

## Repository Layout

```text
operator-agent/
├── README.md               # Setup, run commands, credits, and ownership
├── OFFER.md                # Derived strictly from registries/products/*.yaml
├── RULES.md                # Numbered owner rules with owner and scope
├── ARCHITECTURE.md         # System design, 4-agent topology, persistence, policy
├── CONTEXT.md              # Per-agent context recipes, budgets, compaction, isolation
├── AUTONOMY.md             # 4-tier policy matrix (act / act_and_tell / wait_for_approval / never)
├── CLAIMS.md               # Evidence-backed claims log (populated from real runs)
├── FAILURES.md             # Observed failures & root-cause log (populated from real runs)
├── RESULTS.md              # Simulation & pass^k eval results (populated from real runs)
├── schemas/                # Strict Pydantic v2 (extra="forbid") schemas
├── registries/             # Owner, product, and agent YAML registries
├── src/operator/           # Deterministic core & LangGraph executor (importable as `operator_agent`)
├── market/                 # 32 synthetic prospect teams + owner approval script
├── memory/                 # Local SQLite/JSON runtime memory & checkpoints
├── traces/                 # Append-only JSONL execution traces
├── evals/                  # pass^k evaluation suite definitions
├── docs/                   # Checklists and Sim Hours mapping docs
└── tests/                  # Pytest unit and integration tests
```

> **Package import note:** The source directory is `src/operator/` on disk, mapped to the Python import name `operator_agent` in [pyproject.toml](pyproject.toml) so it never shadows Python's standard library `operator` module.

## Setup (`uv`)

Requires Python `3.12` (pinned in [.python-version](.python-version)) and [`uv`](https://docs.astral.sh/uv/).

```bash
# Create virtual environment and install lightweight dependencies
uv sync

# Run deterministic unit tests (Task 2+)
uv run pytest

# Lint / format check
uv run ruff check .
```

### Linking Week 2 Evidence Paths
`registries/products/delivery-harness.yaml` references 5 verified evidence files in the Week 2 delivery harness repository (`src/contract/handlers.ts`, `src/gate/examiner.ts`, `src/deploy/deployer.ts`, `src/ledger/ledger.ts`, `src/guardrails/guard.ts`). Pass `--week2-repo /path/to/delivery-harness` (or set `WEEK2_REPO_PATH` in `.env`) to run strict dual-product validation and simulation.

## Running Evaluations, 4-Week Simulation & Sim Hours Relay
```bash
# Run full deterministic test suite (49 tests) & linter
uv run pytest -v
uv run ruff check src tests

# Run multi-version pass^3 failure-mode eval suite (15 cases) + merged-vs-split benchmark
uv run python -m operator_agent.eval_runner --k 3 --pricing-version 2026-01-v1 \
  --output evals/results_v1_deterministic_pass3.json \
  --benchmark-merged-split evals/merged_vs_split.json
uv run python -m operator_agent.eval_runner --k 3 --pricing-version 2026-02-v2 \
  --output evals/results_v2_price_bump_pass3.json
uv run python -m operator_agent.eval_runner --k 3 --live-llm \
  --output evals/results_v1_live_llm_pass3.json

# Run compressed 4-week dual-product sandbox simulation (add --live-llm for OpenRouter)
uv run python -m operator_agent.sim_runner \
  --week2-repo /path/to/delivery-harness \
  --snapshot-dir memory/submitted_sales_week \
  --run-dir traces/submitted_sales_week \
  --max-cost 0.40

# Connect operator@1.0.0 endpoint to Sim Hours over Relay (requires .env credentials)
uv run python -m operator_agent.simhours_relay --max-run-cost 0.80
```

## Test-Mode Safety Guarantee
- All prospect contacts in [market/prospects.yaml](market/prospects.yaml) are synthetic and use RFC 2606 `.sandbox.invalid` addresses.
- Outbound messages are written exclusively to the local mail sandbox (`src/operator/mail_sandbox.py`).
- No real email clients, SMTP credentials, or external customer PII are ever used.

## Credits & What Is Mine

### Open-Source Frameworks & Libraries
- **[LangGraph](https://github.com/langchain-ai/langgraph)** & **`langgraph-checkpoint-sqlite`** (`SqliteSaver`): Graph orchestration and durable SQLite checkpointing/crash recovery.
- **[Pydantic v2](https://docs.pydantic.dev/)**: Strict (`extra="forbid"`) runtime schema validation.
- **[PyYAML](https://pyyaml.org/)**: YAML registry parsing.
- **[`uv`](https://docs.astral.sh/uv/)**, **[pytest](https://docs.pytest.org/)**, **[httpx](https://www.python-httpx.org/)**, and **[Ruff](https://docs.astral.sh/ruff/)**: Lightweight Python packaging, HTTP client, testing, and linting.
- **LLM models (via [OpenRouter](https://openrouter.ai/))**: Tiered routing with `google/gemini-2.5-flash` (`fast`) and `openai/gpt-4.1-mini` (`strong`) controlled by `src/operator/model_router.py` and `src/operator/llm_client.py` (with 100% deterministic offline fallback for unit tests).

### What Is Mine
- The 5-agent local LangGraph operator (`src/operator/executor.py`: `lead-orchestrator`, `research-agent`, `sales-conversation-agent`, `pilot-delivery-agent`, `delivery-verifier-agent`) — including the measured decision (`evals/merged_vs_split.json`) to merge Outreach + Conversation into one thread-consistent agent while separating independent Maker-Checker delivery verification — plus the single-planner Sim Hours `operator@1.0.0` Relay runtime (`src/operator/market_week_runtime.py`).
- All Pydantic v2 strict schemas (`schemas/`), YAML registries (`registries/`), owner rules (`RULES.md`), autonomy matrix (`AUTONOMY.md`), and context recipes (`CONTEXT.md`).
- The deterministic core & runtime (`src/operator/`): fail-fast registry/evidence validator, 3-scope memory store with replacement chains (`supersedes_id`) and right-to-be-forgotten (`forget`), 4-tier policy gate + kill switch, SQLite idempotency guard, prompt-injection-isolating context assembler, cache-aware tiered model router, forecast & owner-feedback learning loop, OpenRouter backend, local mail sandbox, mock `Factory contract v1` adapter, virtual 4-week clock with quiet heartbeat, `pass^k` eval runner, and 4-week simulation driver.
- The 32-team synthetic market dataset (`market/prospects.yaml`), owner approval script (`market/owner_approval_script.yaml`), failure-scenario eval definitions (`evals/`), and Sim Hours mapping.

