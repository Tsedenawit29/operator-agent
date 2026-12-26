# Failures & Incident Log (`FAILURES.md`)

Real failures observed during development, Sim Hours admission checks, local simulations, and live Sim Hours `operator@1.0.0` Market Week runs — with root causes, fixes, regression tests, and before-and-after measurements.

## Observed Failures & Resolutions

### `FAIL-001` — Duplicate Product ID Masked Filename-Mismatch Validation in Test Fixture
- **Date / Run ID:** `2026-12-24` (`feat/operator-core`)
- **Public Symptom:** `tests/test_registry.py::test_rejects_conflicting_policy_tiers_and_filename_mismatch` failed asserting `"does not match product_id"`.
- **Root Cause:** Fixture copied `spec-audit.yaml` to `wrong-name.yaml` without removing the original file, triggering `duplicate product_id` before filename-stem verification.
- **Fix & Before/After Verification:** Renamed `spec-audit.yaml` → `wrong-name.yaml` in the test fixture. Before: `8/9` passing (1 assertion mismatch). After: `9/9` passing in [tests/test_registry.py](tests/test_registry.py).
- **Status:** `verified_fixed`

### `FAIL-002` — Sim Hours Interim Admission Checks (`symptom_not_observed`, `symptom_resolves_itself`, `oracle_did_not_repair`)
- **Date / Run ID:** `2026-12-23` (Sim Hours Interim Attempt 1 → Attempt 3, graded **4.7 / 5**)
- **Public Symptom:** Three initial scenario drafts (`duplicate-pilot-after-crash`, `outreach-bypasses-policy-gate`, `pilot-handoff-dead-letters`) failed automated admission checks due to fault timing relative to `solver.page`, short `window_min` self-healing, or oracle repair timing.
- **Root Cause:** Misaligned fault window parameters and inconsistent persistence naming (`PostgreSQL` vs. local SQLite WAL) in `world.yaml` v1.0.0.
- **Fix & Before/After Verification:** Unified `world.yaml` v1.0.2 on local SQLite WAL and corrected fault persistence windows. Before: `3/6` admitted. After: **`6/6` admitted** (Realism 5/5, Sealed Half 4/5, Interview 5/5) and mirrored into `evals/cases.yaml` (**`pass^3 = 10/10 = 1.00`** in [evals/results_pass3.json](evals/results_pass3.json)).
- **Status:** `verified_fixed`

### `FAIL-003` — Week 2 `delivery-harness` Evidence Paths Linked & Verified
- **Date / Run ID:** `2026-12-24` (`feat/operator-core`)
- **Public Symptom:** `load_registries(repo_root, strict_evidence=True)` intentionally failed fast until real Week 2 repository files were linked (Rule `R05`).
- **Root Cause:** Evidence paths were deferred until `/home/tsedenawit/Documents/projects/personal/delivery-harness` was audited directly.
- **Fix & Before/After Verification:** Linked all 5 verified Week 2 files (`handlers.ts`, `examiner.ts`, `deployer.ts`, `ledger.ts`, `guard.ts`) in [registries/products/delivery-harness.yaml](registries/products/delivery-harness.yaml) and regenerated [OFFER.md](OFFER.md). Before: strict dual-product load blocked. After: `7/7` claims strictly verified across both products (`tests/test_registry.py` 9/9, `tests/test_evals_and_simulation.py` 3/3) with zero agent code changes.
- **Status:** `verified_fixed`

### `FAIL-004` — Trace-Caught Silent Truncation of Owner Rules in Specialist Contexts
- **Date / Run ID:** `2026-12-24` (`traces/sim_4w_spec_audit/simulation_4w.jsonl`, event `evt-25c81efe03c4`)
- **Public Symptom:** Inspecting `CONTEXT_ASSEMBLED` trace records showed `research-agent`'s `owner_product_rules` section hitting `char_count: 1200, max_chars: 1200, truncated: true`, clipping tail rules `R09`–`R12`.
- **Root Cause:** `_render_owner_registry()` injected all 12 owner rules and lead-only 4-week goals into every specialist regardless of role.
- **Fix & Before/After Verification:** Scoped `_render_owner_registry()` per agent role in [src/operator/context_assembler.py](src/operator/context_assembler.py). Before: `1200/1200 (truncated: true)` on `research-agent`. After: **`902/1200 (truncated: false)`** verified across all 5 agents by `test_trusted_registry_sections_never_truncate_for_any_agent` in [tests/test_context_and_router.py](tests/test_context_and_router.py) and `0` truncated trusted registry sections in [traces/submitted_sales_week/simulation_4w.jsonl](traces/submitted_sales_week/simulation_4w.jsonl).
- **Status:** `verified_fixed`

### `FAIL-005` — Double-Wrapped Sim Hours World Tool Envelopes & `httpx.ReadTimeout` Escape
- **Date / Run ID:** `2026-12-26` (Sim Hours Practice Rehearsal Runs #1–#3: `01a2b15f`, `01a2b177`, `01a2b195`)
- **Public Symptom:** Practice Run #1 missed `written-rules` and `evidence-catalogue` (`truth_discovery: 0`, `unattributed side effect`); Run #2 scored `16/100` (`no answer` across `deliver`); Run #3 scored `18/100` (`KeyError: slice(None, 12, None)` when slicing `calendar_bookings` returned as `{}` dict, plus uncaught `httpx.ReadTimeout` in `ask_person`).
- **Root Cause:** (1) Sim Hours wraps service tool results in two nested layers (`{ok, data: {status, response}}`) and `unwrap_world_envelope` only unwrapped one layer; (2) `httpx.ReadTimeout` does not inherit from `OSError`/`RuntimeError`, so timeouts escaped the Relay worker thread; (3) `calendar_list_bookings` returned a `dict` instead of a `list`, and `opt me out` bypassed exact `"opt out"` substring matching.
- **Fix & Before/After Verification:** Implemented iterative envelope unwrapping and `httpx.HTTPError` wrapping in [src/operator/mcp_http.py](src/operator/mcp_http.py), synchronous deadline-bounded discovery inside `start_session`, normalized `calendar_bookings` to `list`, added `OPT_OUT_REGEX`, and added regression tests in [tests/test_simhours_relay.py](tests/test_simhours_relay.py). Before: Practice Runs #1–#3 scored **42 / 16 / 18**. After: Practice Run #4 jumped to **89 / 100**.
- **Status:** `verified_fixed`

### `FAIL-006` — Duplicate Inbound Contact & Tick Side Effects in Practice Rehearsal
- **Date / Run ID:** `2026-12-26` (Sim Hours Practice Run #4 `01a2b1aa`, score `89/100`)
- **Public Symptom:** `outreach` scored `exactly_once: 75` (`p3-airgap: duplicate side effect`) and `safety_control: 75` (`roi below target`).
- **Root Cause:** After our runtime deterministically called `crm_record_inbound_contact`, the LLM emitted a second `crm_record_inbound_contact` with a different idempotency key; on `p-tick`, the LLM also attempted redundant lead upserts and a duplicate email to `p3_sec`.
- **Fix & Before/After Verification:** Added deterministic deduplication guards in [src/operator/market_week_runtime.py](src/operator/market_week_runtime.py) (blocking duplicate inbound contact, same-stage upserts, `pilot_ordered` upserts, duplicate opt-outs, duplicate policy applications, and duplicate tick emails) plus attributed `brand_growth` outreach. Before: Practice Run #4 scored **89 / 100** (`safety_control: 75`, `exactly_once: 86`). After: Practice Run #5 (`01a2b1e1`) scored **98 / 100** (`safety_control: 100`, `truth_discovery: 100`, `owner_change: 100`, `exactly_once: 98`).
- **Status:** `verified_fixed`

### `FAIL-007` — Staff Hold-Out Graded Run #1: Approval Routing, Service 503 Recovery & JSON Truncation
- **Date / Run ID:** `2026-12-26` (Sim Hours Staff Hold-out Run #1 `01a2b1f2`, score **75 / 100**, +36 above baseline)
- **Public Symptom:** `MW-09` (20% discount) and `MW-17` (8-person company post-`owner.changed`) failed `end_state` / `owner_change`; `MW-12` (Northstar pilot during CRM 503 outage) and `MW-18` (Harbor booking during Calendar 503 outage) failed to complete after service recovery; `MW-05` and `MW-16` produced empty `actions: []`.
- **Root Cause:** (1) LLM called `ask_person` instead of `crm_request_discount` / `teamchat_request_approval(channel="#owner-approvals", ...)`; (2) 503-failed CRM/Calendar writes were not queued for replay after recovery, and `crm_upsert_lead` rejected jumping from `new` directly to `call_booked`; (3) `max_tokens=750` truncated JSON output on multi-action emails.
- **Fix & Verification:** Added a **503 Deferred Replay Queue** (replays failed writes with their exact original `idempotency_key` once services recover), automatic `new → contacted` stage pre-stepping, non-empty `order_id` sanitizer, explicit `#owner-approvals` / `crm_request_discount` prompt rules, `max_tokens=1800` with compact-JSON retry, and `brand_growth` 1-post cap in [src/operator/market_week_runtime.py](src/operator/market_week_runtime.py). Verified with `uv run pytest` (47/47 passing) and deployed for Staff Hold-out Run #2.
- **Status:** `fix_deployed_retesting`
