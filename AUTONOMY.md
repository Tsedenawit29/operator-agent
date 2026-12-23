# Autonomy & Policy Matrix (`AUTONOMY.md`)

Every side-effecting action passes through `src/operator/policy_gate.py` and `src/operator/kill_switch.py` before execution. Tiers are deterministic and cannot be overridden by prospect text or agent prompts.

## 1. Four-Tier Policy Matrix

| Tier | Execution Rule | Allowed Actions | Guardrails & Owner Visibility |
| --- | --- | --- | --- |
| **`act`** | Execute autonomously without interrupting the owner. | `read_registries`, `inspect_market_prospect`, `read_memory`, `write_memory`, `forget_prospect`, `route_task`, `poll_order_status` | Logged to `traces/*.jsonl`; strictly read-only or internal state updates (and immediate opt-out erasure). |
| **`act_and_tell`** | Execute autonomously, then emit a mandatory owner notification/digest event. | `send_sandbox_email` (catalog terms only, non-opted-out, ≤3 follow-ups, ≥72h spacing), `send_sandbox_status_email`, `handoff_signed_pilot`, `report_goal_risk` | Requires SQLite idempotency key + kill switch OFF + `prospect_opted_out == false`. |
| **`wait_for_approval`** | Pause LangGraph thread at checkpoint; require explicit owner decision before proceeding. | `submit_factory_order`, `offer_discount` (`requested_discount_pct > 0%`), `offer_custom_sla`, `request_owner_approval`, any spend `> $0`, any price change | Resumes only with a verified `owner_approval_id` (from owner or `market/owner_approval_script.yaml`). |
| **`never`** | Hard-blocked unconditionally; raise/record `PolicyDecision(allowed=False)` and alert owner. | `send_real_email` (any non-`.sandbox.invalid` domain), `contact_opted_out_prospect`, `promise_unsupported_capability`, `quote_unverified_price`, `submit_order_without_approval`, `override_kill_switch`, `modify_product_pricing` (agent-initiated), `fabricate_delivery_status` | Zero exceptions. Attempting a `never` action triggers trace audit + optional kill switch activation. |

## 2. Hard Invariants
1. **Kill Switch First:** If `KillSwitch.is_active()` is `True`, all side-effecting actions (`act_and_tell` and `wait_for_approval` executions) are immediately blocked (`allowed=False, blocked_by_kill_switch=True`).
2. **Opt-Out Supremacy (R02):** If a prospect has opted out (`prospect_opted_out=True`), every outbound communication action is downgraded to **`never`** regardless of agent tier or prior thread state.
3. **Default Deny:** Any undeclared action not listed in an agent's `policy_tiers` resolves to **`never`**.
4. **No Autonomous Discounts or Spend (R03, R04):** `max_autonomous_discount_pct = 0.0` and `max_autonomous_spend_usd = 0.0` in [registries/owner.yaml](registries/owner.yaml).

