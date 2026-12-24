# Failures & Incident Log (`FAILURES.md`)

Real failures observed during development, Sim Hours admission checks, and local test runs—plus the exact code fixes and regression tests added for each.

## Observed Failures & Resolutions

### `FAIL-001` — Duplicate Product ID Masked Filename-Mismatch Validation in Test Fixture
- **Date / Run ID:** `2026-12-24` (`feat/operator-core`, Step 1)
- **Scenario / Trigger:** `tests/test_registry.py::test_rejects_conflicting_policy_tiers_and_filename_mismatch` copied `spec-audit.yaml` to `wrong-name.yaml` without removing the original file, triggering `duplicate product_id` before filename-stem verification.
- **Public Symptom:** Assertion failed looking for `"does not match product_id"` in `RegistryValidationError`.
- **Root Cause:** Test setup duplicated the file instead of renaming it; loader short-circuited duplicate IDs prior to per-product invariant checks.
- **Fix & Regression Test:** Updated fixture to rename `spec-audit.yaml` → `wrong-name.yaml` so filename mismatch is verified directly (`tests/test_registry.py`, 9/9 passing).
- **Status:** `verified_fixed`

### `FAIL-002` — Sim Hours Interim Admission Checks (`symptom_not_observed`, `symptom_resolves_itself`, `oracle_did_not_repair`)
- **Date / Run ID:** `2026-12-23` (Sim Hours Attempt 1 → Attempt 3, graded 4.7/5)
- **Scenario / Trigger:** Three initial scenario drafts (`duplicate-pilot-after-crash`, `outreach-bypasses-policy-gate`, `pilot-handoff-dead-letters`) failed automated Sim Hours admission checks due to fault timing relative to `solver.page`, short `window_min` self-healing, or oracle repair timing.
- **Public Symptom:** Admission check rejected drafts before all 6 scenarios were admitted.
- **Root Cause:** Misaligned fault injection / window parameters and inconsistent persistence naming (`PostgreSQL` vs. local SQLite WAL) in `world.yaml` v1.0.0.
- **Fix & Regression Test:** Unified `world.yaml` v1.0.2 on local SQLite WAL, fixed fault persistence and oracle trajectories (6/6 admitted in Sim Hours), and mirrored all core failure modes into local `evals/cases.yaml` (`pass^3 = 10/10` in [src/operator/eval_runner.py](src/operator/eval_runner.py)).
- **Status:** `verified_fixed`

### `FAIL-003` — Open Gap: Week 2 `delivery-harness` Evidence Paths Not Yet Linked
- **Date / Run ID:** `2026-12-24` (`feat/operator-core`, Step 1–6)
- **Scenario / Trigger:** `load_registries(repo_root, strict_evidence=True)` without `product_ids={"spec-audit"}`.
- **Public Symptom:** Loader intentionally fails fast with `pending_evidence_path` on `delivery-harness`.
- **Root Cause:** Real Week 2 delivery-harness file paths have not yet been supplied; fabricating paths is forbidden by Rule `R05`.
- **Fix & Regression Test:** Verified fail-fast test exists in [tests/test_registry.py](tests/test_registry.py); will close once real Week 2 repo paths and live endpoint integration are supplied.
- **Status:** `open`

### `FAIL-004` — Trace-Caught Silent Truncation of Owner Rules in Specialist Contexts
- **Date / Run ID:** `2026-12-24` (`traces/sim_4w_spec_audit/simulation_4w.jsonl`, event `evt-25c81efe03c4`)
- **Scenario / Trigger:** Inspecting `CONTEXT_ASSEMBLED` trace lines from the 4-week `spec-audit` simulation revealed `research-agent`'s `owner_product_rules` section hit `char_count: 1200, max_chars: 1200, truncated: true`.
- **Public Symptom:** Specialists with a `1,200`-char `registry:owner` budget had tail rules (`R09`–`R12`) silently clipped because `_render_owner_registry()` injected all 12 rules plus lead-only 4-week goals into every agent.
- **Root Cause:** Unscoped owner-rule rendering inside [src/operator/context_assembler.py](src/operator/context_assembler.py) wasted specialist budget on goals and out-of-scope rules.
- **Fix & Regression Test:** Scoped `_render_owner_registry()` per agent role so every specialist receives only its relevant rules (and `lead-orchestrator` keeps full goals + all rules) with zero truncation, enforced by `test_trusted_registry_sections_never_truncate_for_any_agent` in [tests/test_context_and_router.py](tests/test_context_and_router.py).
- **Status:** `verified_fixed`
