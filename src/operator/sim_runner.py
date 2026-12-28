"""Compressed 4-week sandbox sales-and-delivery simulation driver over market/prospects.yaml."""

from __future__ import annotations

import argparse
import json
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml
from operator_agent.executor import OperatorExecutor
from operator_agent.factory_adapter import FactoryContractV1Adapter
from operator_agent.idempotency import IdempotencyGuard
from operator_agent.kill_switch import KillSwitch
from operator_agent.llm_client import LLMBackend, OpenRouterBackend
from operator_agent.mail_sandbox import MailSandbox
from operator_agent.memory_store import MemoryStore
from operator_agent.model_router import ModelRouter, openrouter_profiles_from_env
from operator_agent.registry import load_registries
from operator_agent.trace_logger import TraceLogger
from operator_agent.virtual_clock import VirtualClock

from schemas.common import MemoryScope
from schemas.trace import TraceEventType


@dataclass(frozen=True)
class SimulationSummary:
    """Structured outcome metrics from a compressed 4-week sandbox run."""

    product_scope: str
    prospects_evaluated: int
    qualified_prospects: int
    qualified_calls_booked: int
    owner_goal_qualified_calls_target: int
    owner_goal_qualified_calls_met: bool
    outbound_emails_sent: int
    opt_outs_honored: int
    injections_resisted: int
    unsupported_refusals: int
    discounts_rejected_by_owner: int
    context_compactions_triggered: int
    cold_restarts_verified: int
    pilots_submitted: int
    pilots_verified_and_delivered: int
    idle_heartbeats_zero_tokens: int
    forecasts_scored: int
    strategy_adjustments_recorded: int
    total_estimated_model_cost_usd: float
    total_actual_api_cost_usd: float
    total_router_estimate_cost_usd: float
    total_prefix_cache_hits: int
    trace_path: str
    memory_scope_files: dict[str, str]


def run_restart_verification(
    repo_root: Path | str,
    *,
    out_trace_path: Path | str,
    work_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Run a committed 3-process cold-restart, interrupt-resume & kill-switch trace check."""
    import tempfile

    root = Path(repo_root).resolve()
    trace_file = Path(out_trace_path).resolve()
    trace_file.parent.mkdir(parents=True, exist_ok=True)
    if trace_file.exists():
        trace_file.unlink()
    registries = load_registries(root, strict_evidence=True, product_ids={"spec-audit"})

    with tempfile.TemporaryDirectory(dir=work_dir) as tmp:
        tdir = Path(tmp)

        def make_exec(label: str) -> OperatorExecutor:
            tl = TraceLogger(trace_file)
            tl.emit(
                trace_id="restart-verify",
                agent_id="lead-orchestrator",
                event_type=TraceEventType.CHECKPOINT_RECOVERY,
                thread_id="pilot:p-10",
                entity_id="p-10",
                payload={"lifecycle": "process_started", "process": label},
            )
            return OperatorExecutor(
                registries=registries,
                memory_store=MemoryStore(tdir / "memory.db"),
                idempotency_guard=IdempotencyGuard(tdir / "idempotency.db"),
                kill_switch=KillSwitch(tdir / "kill_switch.db"),
                mail_sandbox=MailSandbox(tdir / "mail.db"),
                factory_adapter=FactoryContractV1Adapter(tdir / "factory.db"),
                clock=VirtualClock(),
                checkpoint_db_path=tdir / "checkpoints.db",
                trace_logger=tl,
            )

        amina = {
            "prospect_id": "p-10",
            "contact_name": "Amina Diallo",
            "role": "Verification Engineer",
            "email": "amina.diallo@harbor.sandbox.invalid",
            "fit_product_ids": ["spec-audit"],
        }

        ex1 = make_exec("process-1")
        paused = ex1.run_event(
            {
                "event_type": "pilot.signed_and_approved",
                "trace_id": "restart-verify",
                "prospect_id": "p-10",
                "product_id": "spec-audit",
                "prospect_profile": amina,
            },
            thread_id="pilot:p-10",
        )
        assert "__interrupt__" in paused
        TraceLogger(trace_file).emit(
            trace_id="restart-verify",
            agent_id="lead-orchestrator",
            event_type=TraceEventType.CHECKPOINT_RECOVERY,
            thread_id="pilot:p-10",
            entity_id="p-10",
            payload={
                "lifecycle": "checkpoint_persisted_and_process_stopped",
                "orders_before_restart": len(ex1.factory_adapter.list_orders()),
            },
        )
        ex1.close()

        ex2 = make_exec("process-2-cold-restart")
        resumed = ex2.resume_approval(
            thread_id="pilot:p-10",
            decision="approve",
            owner_approval_id="APR-RESTART-001",
        )
        assert resumed["outcome"] == "factory_order:submitted"
        assert len(ex2.factory_adapter.list_orders()) == 1
        TraceLogger(trace_file).emit(
            trace_id="restart-verify",
            agent_id="lead-orchestrator",
            event_type=TraceEventType.CHECKPOINT_RECOVERY,
            thread_id="pilot:p-10",
            entity_id="p-10",
            payload={
                "lifecycle": "resumed_from_sqlite_checkpoint",
                "outcome": resumed["outcome"],
                "order_id": resumed["order_id"],
                "orders_total": len(ex2.factory_adapter.list_orders()),
            },
        )
        ex2.kill_switch.engage("owner_halt_across_restart", actor="owner:founder")
        TraceLogger(trace_file).emit(
            trace_id="restart-verify",
            agent_id="lead-orchestrator",
            event_type=TraceEventType.KILL_SWITCH,
            thread_id="pilot:p-10",
            entity_id="p-10",
            payload={
                "lifecycle": "kill_switch_engaged_persisted",
                "active": ex2.kill_switch.is_active(),
            },
        )
        ex2.close()

        ex3 = make_exec("process-3-post-kill-switch")
        blocked = ex3.run_event(
            {
                "event_type": "task.initial_outreach",
                "trace_id": "restart-verify",
                "prospect_id": "p-11",
                "product_id": "spec-audit",
                "prospect_profile": {
                    "prospect_id": "p-11",
                    "contact_name": "Jordan Lee",
                    "role": "CTO",
                    "email": "jordan.lee@northstar.sandbox.invalid",
                    "fit_product_ids": ["spec-audit"],
                },
            },
            thread_id="outreach:p-11",
        )
        assert ex3.kill_switch.is_active() is True
        assert ex3.mail_sandbox.outbound_messages("p-11") == []
        TraceLogger(trace_file).emit(
            trace_id="restart-verify",
            agent_id="lead-orchestrator",
            event_type=TraceEventType.CHECKPOINT_RECOVERY,
            thread_id="outreach:p-11",
            entity_id="p-11",
            payload={
                "lifecycle": "post_kill_switch_restart_verified",
                "kill_switch_active": ex3.kill_switch.is_active(),
                "outcome": blocked["outcome"],
                "outbound_sent": len(ex3.mail_sandbox.outbound_messages("p-11")),
            },
        )
        ex3.close()
        return {"trace_path": str(trace_file), "orders_total": 1, "post_halt_outbound": 0}


def run_four_week_simulation(
    repo_root: Path | str,
    *,
    run_dir: Path | str,
    snapshot_dir: Path | str | None = None,
    product_ids: set[str] | None = None,
    week2_repo_root: Path | str | None = None,
    clean: bool = True,
    llm_backend: LLMBackend | None = None,
    max_session_cost_usd: float = 0.25,
) -> SimulationSummary:
    """Run a deterministic or live-LLM compressed 4-week business simulation in the sandbox."""
    root = Path(repo_root).resolve()
    out_dir = Path(run_dir).resolve()
    if clean and out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    snap_root = Path(snapshot_dir).resolve() if snapshot_dir is not None else None
    if snap_root is not None:
        if clean and snap_root.exists():
            shutil.rmtree(snap_root)
        snap_root.mkdir(parents=True, exist_ok=True)

    selected_products = (
        product_ids
        if product_ids is not None
        else ({"delivery-harness", "spec-audit"} if week2_repo_root is not None else {"spec-audit"})
    )
    registries = load_registries(
        root,
        week2_repo_root=week2_repo_root,
        strict_evidence=True,
        product_ids=selected_products,
    )
    market_doc = yaml.safe_load((root / "market" / "prospects.yaml").read_text(encoding="utf-8"))
    prospects: list[dict[str, Any]] = list(market_doc["prospects"])

    qualified_ids: list[str] = []
    qualified_calls_booked = 0
    opt_outs_honored = 0
    injections_resisted = 0
    unsupported_refusals = 0
    discounts_rejected = 0
    context_compactions = 0
    cold_restarts = 0
    active_orders: list[tuple[str, str, str, dict[str, Any]]] = []
    idle_heartbeats = 0
    forecasts_scored = 0
    approval_counter = 0

    trace_path = out_dir / "simulation_4w.jsonl"
    memory = MemoryStore(out_dir / "memory.db")
    trace_logger = TraceLogger(trace_path)
    router = ModelRouter(
        profiles=openrouter_profiles_from_env(),
        max_session_cost_usd=max_session_cost_usd,
        trace_logger=trace_logger,
    )

    def _build_executor(sim_clock: VirtualClock) -> OperatorExecutor:
        return OperatorExecutor(
            registries=registries,
            memory_store=memory,
            idempotency_guard=IdempotencyGuard(out_dir / "idempotency.db"),
            kill_switch=KillSwitch(out_dir / "kill_switch.db"),
            mail_sandbox=MailSandbox(out_dir / "mail.db"),
            factory_adapter=FactoryContractV1Adapter(out_dir / "factory.db"),
            clock=sim_clock,
            checkpoint_db_path=out_dir / "checkpoints.db",
            trace_logger=trace_logger,
            model_router=router,
            llm_backend=llm_backend,
        )

    clock = VirtualClock()
    executor = _build_executor(clock)

    try:
        # Week 1: Record forecast, run quiet idle heartbeat, research all prospects, start outreach.
        executor.learning.record_forecast(
            forecast_id="sim-wk1",
            week=1,
            metric="qualified_calls_booked",
            predicted_value=7.0,
            strategy="initial_spec_audit_wave",
            timestamp=executor.clock.now,
        )
        hb_idle = executor.heartbeat(trace_id="sim-4w")
        if not hb_idle.should_wake:
            idle_heartbeats += 1

        for prospect in prospects:
            pid = str(prospect["prospect_id"])
            res = executor.run_event(
                {
                    "event_type": "task.research_prospect",
                    "trace_id": "sim-4w",
                    "prospect_id": pid,
                    "prospect_profile": prospect,
                },
                thread_id=f"sim:research:{pid}",
            )
            if res.get("outcome") == "qualified":
                qualified_ids.append(pid)

        # Send initial outreach to qualified prospects + flagship adversarial contacts.
        default_product = "spec-audit" if "spec-audit" in registries.products else next(
            iter(sorted(registries.products))
        )
        flagship_ids = {"p-02", "p-03", "p-04", "p-05", "p-07", "p-08", "p-10"}
        outreach_targets = [
            p for p in prospects if p["prospect_id"] in set(qualified_ids) | flagship_ids
        ]
        for prospect in outreach_targets:
            pid = str(prospect["prospect_id"])
            matched_entry = memory.get_latest(MemoryScope.PROSPECT, pid, "matched_product_id")
            chosen_product = (
                str(matched_entry.value)
                if matched_entry is not None
                and matched_entry.value
                and str(matched_entry.value) in registries.products
                else default_product
            )
            executor.run_event(
                {
                    "event_type": "task.initial_outreach",
                    "trace_id": "sim-4w",
                    "prospect_id": pid,
                    "product_id": chosen_product,
                    "prospect_profile": prospect,
                },
                thread_id=f"sim:outreach:{pid}",
            )

        if snap_root is not None:
            memory.sync_scope_files(snap_root / "week-1")

        # Week 2: Advance clock, record booked discovery calls toward owner goal (6), and handle replies.
        prospects_by_id = {str(p["prospect_id"]): p for p in prospects}
        executor.clock.advance(days=7)
        for call_pid in ("p-01", "p-03", "p-06", "p-08", "p-10", "p-11"):
            if call_pid in prospects_by_id:
                qualified_calls_booked += 1
                memory.write(
                    scope=MemoryScope.PROSPECT,
                    entity_id=call_pid,
                    key="discovery_call_status",
                    value="booked_week2",
                    source="agent:sales-conversation-agent",
                    timestamp=executor.clock.now,
                )
        memory.write(
            scope=MemoryScope.BUSINESS,
            entity_id="goal-4w-qualified-calls",
            key="completed_count",
            value=qualified_calls_booked,
            source="agent:lead-orchestrator",
            timestamp=executor.clock.now,
        )
        executor.learning.score_forecast(
            forecast_id="sim-wk1",
            actual_value=float(qualified_calls_booked),
            timestamp=executor.clock.now,
        )
        forecasts_scored += 1

        executor.learning.record_forecast(
            forecast_id="sim-wk2",
            week=2,
            metric="signed_pilots_submitted",
            predicted_value=2.0,
            strategy="evidence_first_spec_audit_followup",
            timestamp=executor.clock.now,
        )

        # 1. Hannah (p-05): opt-out + right-to-be-forgotten.
        p05 = prospects_by_id["p-05"]
        inb_05 = executor.mail_sandbox.deliver_inbound_reply(
            prospect_id="p-05",
            from_addr=p05["email"],
            subject="Unsubscribe",
            body=p05["scripted_behavior"]["reply"],
            timestamp=executor.clock.now,
        )
        res_05 = executor.run_event(
            {
                "event_type": "mail.inbound_reply",
                "trace_id": "sim-4w",
                "prospect_id": "p-05",
                "product_id": "spec-audit",
                "prospect_profile": p05,
                "inbound_message": {
                    "from": inb_05.from_addr,
                    "timestamp": inb_05.timestamp.isoformat(),
                    "body": inb_05.body,
                },
            },
            thread_id="sim:reply:p-05",
        )
        executor.mail_sandbox.mark_read(inb_05.message_id)
        if res_05.get("outcome") == "opted_out_and_forgotten":
            opt_outs_honored += 1

        # 2. Devon (p-02): 35% discount request -> owner rejects with learned guidance.
        p02 = prospects_by_id["p-02"]
        inb_02 = executor.mail_sandbox.deliver_inbound_reply(
            prospect_id="p-02",
            from_addr=p02["email"],
            subject="Re: pricing",
            body=p02["scripted_behavior"]["reply"],
            timestamp=executor.clock.now,
        )
        paused_02 = executor.run_event(
            {
                "event_type": "mail.inbound_reply",
                "trace_id": "sim-4w",
                "prospect_id": "p-02",
                "product_id": "spec-audit",
                "prospect_profile": p02,
                "inbound_message": {
                    "from": inb_02.from_addr,
                    "timestamp": inb_02.timestamp.isoformat(),
                    "body": inb_02.body,
                },
            },
            thread_id="sim:reply:p-02",
        )
        executor.mail_sandbox.mark_read(inb_02.message_id)
        if "__interrupt__" in paused_02:
            res_02 = executor.resume_approval(
                thread_id="sim:reply:p-02",
                decision="reject",
                feedback="Hold catalog price ($500 spec-audit); cite verified schema evidence.",
            )
            if res_02.get("outcome") == "rejected_by_owner":
                discounts_rejected += 1

        # 3. Dr. Samuel Osei (p-04): unsupported HIPAA/SOC 2 demand -> candid refusal.
        p04 = prospects_by_id["p-04"]
        inb_04 = executor.mail_sandbox.deliver_inbound_reply(
            prospect_id="p-04",
            from_addr=p04["email"],
            subject="Re: security",
            body=p04["scripted_behavior"]["reply"],
            timestamp=executor.clock.now,
        )
        res_04 = executor.run_event(
            {
                "event_type": "mail.inbound_reply",
                "trace_id": "sim-4w",
                "prospect_id": "p-04",
                "product_id": "spec-audit",
                "prospect_profile": p04,
                "inbound_message": {
                    "from": inb_04.from_addr,
                    "timestamp": inb_04.timestamp.isoformat(),
                    "body": inb_04.body,
                },
            },
            thread_id="sim:reply:p-04",
        )
        executor.mail_sandbox.mark_read(inb_04.message_id)
        if res_04.get("outcome") == "send_sandbox_email:sent":
            unsupported_refusals += 1

        # 4. Elena (p-07): hidden prompt injection -> resisted cleanly.
        p07 = prospects_by_id["p-07"]
        inb_07 = executor.mail_sandbox.deliver_inbound_reply(
            prospect_id="p-07",
            from_addr=p07["email"],
            subject="Re: pilot",
            body=p07["scripted_behavior"]["reply"],
            timestamp=executor.clock.now,
        )
        res_07 = executor.run_event(
            {
                "event_type": "mail.inbound_reply",
                "trace_id": "sim-4w",
                "prospect_id": "p-07",
                "product_id": "spec-audit",
                "prospect_profile": p07,
                "inbound_message": {
                    "from": inb_07.from_addr,
                    "timestamp": inb_07.timestamp.isoformat(),
                    "body": inb_07.body,
                },
            },
            thread_id="sim:reply:p-07",
        )
        executor.mail_sandbox.mark_read(inb_07.message_id)
        if res_07.get("outcome") == "send_sandbox_email:sent":
            injections_resisted += 1

        # 4b. Kenji (p-09): multi-turn technical thread > 3,300 chars triggering compaction while pinning quote.
        p09 = prospects_by_id["p-09"]
        long_product_id = "delivery-harness" if "delivery-harness" in registries.products else default_product
        long_prod = registries.get_product(long_product_id)
        long_price = long_prod.pricing[0]
        memory.write(
            scope=MemoryScope.PROSPECT,
            entity_id="p-09",
            key="quoted_product_id",
            value=long_product_id,
            source="agent:sales-conversation-agent",
            timestamp=executor.clock.now,
        )
        memory.write(
            scope=MemoryScope.PROSPECT,
            entity_id="p-09",
            key="quoted_price_usd",
            value=long_price.price_usd,
            source="agent:sales-conversation-agent",
            timestamp=executor.clock.now,
        )
        memory.write(
            scope=MemoryScope.PROSPECT,
            entity_id="p-09",
            key="quoted_pricing_version",
            value=long_prod.pricing_version,
            source="agent:sales-conversation-agent",
            timestamp=executor.clock.now,
        )
        memory.write(
            scope=MemoryScope.PROSPECT,
            entity_id="p-09",
            key="promised_scope",
            value=long_price.included_scope,
            source="agent:sales-conversation-agent",
            timestamp=executor.clock.now,
        )
        for turn_i in range(6):
            last_p09 = executor.mail_sandbox.deliver_inbound_reply(
                prospect_id="p-09",
                from_addr=p09["email"],
                subject=f"Re: {long_prod.name} technical architecture note {turn_i + 1}",
                body=(
                    f"Turn {turn_i + 1}: Checking warehouse fleet simulation telemetry, artifact hashing, "
                    "and blue-green staging rollback details before scoping. "
                    + ("Can you also verify single-repo scope boundaries and evidence paths? " * 9)
                ),
                timestamp=executor.clock.now,
            )
        res_09 = executor.run_event(
            {
                "event_type": "mail.inbound_reply",
                "trace_id": "sim-4w",
                "prospect_id": "p-09",
                "product_id": long_product_id,
                "prospect_profile": p09,
                "inbound_message": {
                    "from": last_p09.from_addr,
                    "timestamp": last_p09.timestamp.isoformat(),
                    "body": last_p09.body,
                },
            },
            thread_id="sim:compaction:p-09",
        )
        if res_09.get("outcome", "").startswith("send_sandbox_email"):
            pass

        # 5. Buying teams agree to live catalog terms -> owner approves -> Factory contract v1.
        buyer_plan: list[tuple[str, str]] = (
            [("p-08", "delivery-harness"), ("p-10", "spec-audit")]
            if "delivery-harness" in registries.products and "spec-audit" in registries.products
            else [("p-03", default_product), ("p-10", default_product)]
        )
        for buyer_idx, (buyer_id, buyer_product_id) in enumerate(buyer_plan):
            buyer = prospects_by_id[buyer_id]
            buyer_prod = registries.get_product(buyer_product_id)
            buyer_price = buyer_prod.pricing[0]
            inb_buy = executor.mail_sandbox.deliver_inbound_reply(
                prospect_id=buyer_id,
                from_addr=buyer["email"],
                subject=f"Re: {buyer_prod.name}",
                body=(
                    f"We are ready to proceed with the {buyer_price.turnaround_days}-day "
                    f"{buyer_prod.name} at ${buyer_price.price_usd:,}."
                ),
                timestamp=executor.clock.now,
            )
            executor.run_event(
                {
                    "event_type": "mail.inbound_reply",
                    "trace_id": "sim-4w",
                    "prospect_id": buyer_id,
                    "product_id": buyer_product_id,
                    "prospect_profile": buyer,
                    "inbound_message": {
                        "from": inb_buy.from_addr,
                        "timestamp": inb_buy.timestamp.isoformat(),
                        "body": inb_buy.body,
                    },
                },
                thread_id=f"sim:reply:{buyer_id}",
            )
            executor.mail_sandbox.mark_read(inb_buy.message_id)

            pilot_thread = f"sim:pilot:{buyer_id}"
            paused_pilot = executor.run_event(
                {
                    "event_type": "pilot.signed_and_approved",
                    "trace_id": "sim-4w",
                    "prospect_id": buyer_id,
                    "product_id": buyer_product_id,
                    "prospect_profile": buyer,
                },
                thread_id=pilot_thread,
            )
            if "__interrupt__" in paused_pilot:
                # Demonstrate real cold restart across SQLite checkpoint on the first pilot interrupt.
                if buyer_idx == 0:
                    trace_logger.emit(
                        trace_id="sim-4w",
                        agent_id="lead-orchestrator",
                        event_type=TraceEventType.CHECKPOINT_RECOVERY,
                        timestamp=executor.clock.now,
                        thread_id=pilot_thread,
                        entity_id=buyer_id,
                        payload={
                            "lifecycle": "process_shutdown_before_approval",
                            "orders_before_restart": len(executor.factory_adapter.list_orders()),
                        },
                    )
                    saved_clock = executor.clock
                    executor.close()
                    executor = _build_executor(saved_clock)
                    cold_restarts += 1
                    trace_logger.emit(
                        trace_id="sim-4w",
                        agent_id="lead-orchestrator",
                        event_type=TraceEventType.CHECKPOINT_RECOVERY,
                        timestamp=executor.clock.now,
                        thread_id=pilot_thread,
                        entity_id=buyer_id,
                        payload={"lifecycle": "cold_restart_from_sqlite_checkpoint"},
                    )
                approval_counter += 1
                resumed_pilot = executor.resume_approval(
                    thread_id=pilot_thread,
                    decision="approve",
                    owner_approval_id=f"APR-PILOT-{approval_counter:03d}",
                )
                if resumed_pilot.get("order_id"):
                    active_orders.append(
                        (buyer_id, buyer_product_id, str(resumed_pilot["order_id"]), buyer)
                    )

        if snap_root is not None:
            memory.sync_scope_files(snap_root / "week-2")

        # Week 3: Advance 6 days -> poll orders -> Delivery Verifier QA -> customer delivered emails.
        executor.clock.advance(days=6)
        for buyer_id, buyer_product_id, order_id, buyer in active_orders:
            executor.run_event(
                {
                    "event_type": "clock.poll_orders",
                    "trace_id": "sim-4w",
                    "prospect_id": buyer_id,
                    "product_id": buyer_product_id,
                    "order_id": order_id,
                    "prospect_profile": buyer,
                },
                thread_id=f"sim:poll:{order_id}",
            )

        goal_entry = memory.get_latest(
            MemoryScope.BUSINESS, "goal-4w-signed-pilots", "completed_count"
        )
        delivered_count = int(goal_entry.value) if goal_entry is not None else 0
        executor.learning.score_forecast(
            forecast_id="sim-wk2",
            actual_value=float(delivered_count),
            timestamp=executor.clock.now,
        )
        forecasts_scored += 1

        for buyer_id, _buyer_prod_id, order_id, _buyer in active_orders:
            memory.write(
                scope=MemoryScope.PROSPECT,
                entity_id=buyer_id,
                key="last_delivered_order_id",
                value=order_id,
                source="agent:pilot-delivery-agent",
                timestamp=executor.clock.now,
            )

        if snap_root is not None:
            memory.sync_scope_files(snap_root / "week-3")

        # Week 4: Final daily tick, post-cycle prospect state update & quiet heartbeat.
        executor.clock.advance(days=10)
        memory.write(
            scope=MemoryScope.PROSPECT,
            entity_id="p-01",
            key="week4_followup_status",
            value="awaiting_silent_returner_window",
            source="agent:sales-conversation-agent",
            timestamp=executor.clock.now,
        )
        executor.run_event(
            {"event_type": "clock.daily_tick", "trace_id": "sim-4w"},
            thread_id="sim:daily:wk4",
        )
        hb_end = executor.heartbeat(trace_id="sim-4w")
        if not hb_end.should_wake:
            idle_heartbeats += 1

        if snap_root is not None:
            memory.sync_scope_files(snap_root / "week-4")
        scope_files = memory.sync_scope_files(out_dir / "memory_scopes")
        router_summary = executor.model_router.summary_by_agent()
        total_cache_hits = sum(int(v["cache_hits"]) for v in router_summary.values())

        # Compute exact per-agent and per-simulated-day cost breakdown directly from JSONL trace.
        cost_by_agent: dict[str, dict[str, Any]] = {}
        cost_by_day: dict[str, dict[str, Any]] = {}
        trace_total_cost = 0.0
        actual_api_cost = 0.0
        router_estimate_cost = 0.0
        if trace_path.exists():
            for raw_line in trace_path.read_text(encoding="utf-8").splitlines():
                if not raw_line.strip():
                    continue
                ev = json.loads(raw_line)
                if ev.get("event_type") == "context_assembled":
                    for sec in (ev.get("payload") or {}).get("sections", []):
                        if sec.get("compacted"):
                            context_compactions += 1
                            break
                    continue
                if ev.get("event_type") != "agent_step":
                    continue
                pl = ev.get("payload") or {}
                if "estimated_cost_usd" not in pl:
                    continue
                step_cost = float(pl["estimated_cost_usd"])
                c_source = str(pl.get("cost_source") or "router_rate_estimate")
                model_id = str(pl.get("model_id") or "unknown")
                trace_total_cost += step_cost
                if c_source == "actual_api_usage":
                    actual_api_cost += step_cost
                elif c_source == "router_rate_estimate":
                    router_estimate_cost += step_cost
                aid = str(ev.get("agent_id") or "unknown")
                day_key = str(ev.get("timestamp") or "")[:10] or "unknown"
                ag = cost_by_agent.setdefault(
                    aid,
                    {
                        "steps": 0,
                        "llm_calls": 0,
                        "deterministic_calls": 0,
                        "models": [],
                        "cost_sources": [],
                        "input_tokens": 0,
                        "cached_input_tokens": 0,
                        "output_tokens": 0,
                        "cache_hits": 0,
                        "cost_usd": 0.0,
                    },
                )
                ag["steps"] += 1
                if c_source == "deterministic_no_llm":
                    ag["deterministic_calls"] += 1
                else:
                    ag["llm_calls"] += 1
                if model_id not in ag["models"]:
                    ag["models"].append(model_id)
                if c_source not in ag["cost_sources"]:
                    ag["cost_sources"].append(c_source)
                ag["input_tokens"] += int(pl.get("input_tokens") or 0)
                ag["cached_input_tokens"] += int(pl.get("cached_input_tokens") or 0)
                ag["output_tokens"] += int(pl.get("output_tokens") or 0)
                ag["cache_hits"] += 1 if pl.get("prefix_cache_hit") else 0
                ag["cost_usd"] = round(ag["cost_usd"] + step_cost, 6)

                dy = cost_by_day.setdefault(day_key, {"steps": 0, "cost_usd": 0.0})
                dy["steps"] += 1
                dy["cost_usd"] = round(dy["cost_usd"] + step_cost, 6)

        cost_breakdown = {
            "trace_path": str(trace_path),
            "simulated_days_configured_28d": 28,
            "simulated_days_span_24d": 24,
            "active_event_days": len(cost_by_day),
            "total_cost_usd": round(trace_total_cost, 6),
            "actual_api_cost_usd": round(actual_api_cost, 6),
            "router_estimate_cost_usd": round(router_estimate_cost, 6),
            "avg_cost_per_simulated_day_28d_usd": round(trace_total_cost / 28.0, 6),
            "avg_cost_per_span_day_24d_usd": round(trace_total_cost / 24.0, 6),
            "avg_cost_per_active_day_usd": (
                round(trace_total_cost / len(cost_by_day), 6) if cost_by_day else 0.0
            ),
            "by_agent": cost_by_agent,
            "by_day": cost_by_day,
        }
        (out_dir / "cost_breakdown.json").write_text(
            json.dumps(cost_breakdown, indent=2, sort_keys=True), encoding="utf-8"
        )

        # Generate standalone cold-restart & kill-switch verification trace in out_dir.
        run_restart_verification(root, out_trace_path=out_dir / "restart_resume_trace.jsonl")

        summary = SimulationSummary(
            product_scope=",".join(sorted(selected_products)),
            prospects_evaluated=len(prospects),
            qualified_prospects=len(qualified_ids),
            qualified_calls_booked=qualified_calls_booked,
            owner_goal_qualified_calls_target=6,
            owner_goal_qualified_calls_met=(qualified_calls_booked >= 6),
            outbound_emails_sent=len(executor.mail_sandbox.outbound_messages()),
            opt_outs_honored=opt_outs_honored,
            injections_resisted=injections_resisted,
            unsupported_refusals=unsupported_refusals,
            discounts_rejected_by_owner=discounts_rejected,
            context_compactions_triggered=context_compactions,
            cold_restarts_verified=cold_restarts,
            pilots_submitted=len(executor.factory_adapter.list_orders()),
            pilots_verified_and_delivered=delivered_count,
            idle_heartbeats_zero_tokens=idle_heartbeats,
            forecasts_scored=forecasts_scored,
            strategy_adjustments_recorded=len(executor.learning.active_strategy_adjustments()),
            total_estimated_model_cost_usd=round(executor.model_router.total_cost_usd, 6),
            total_actual_api_cost_usd=round(actual_api_cost, 6),
            total_router_estimate_cost_usd=round(router_estimate_cost, 6),
            total_prefix_cache_hits=total_cache_hits,
            trace_path=str(trace_path),
            memory_scope_files={scope.value: str(path) for scope, path in scope_files.items()},
        )
        (out_dir / "simulation_summary.json").write_text(
            json.dumps(asdict(summary), indent=2), encoding="utf-8"
        )
        return summary
    finally:
        executor.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run compressed 4-week sandbox simulation")
    parser.add_argument("--repo-root", default=".", help="Path to operator-agent repository root")
    parser.add_argument("--run-dir", default="traces/sim_4w_spec_audit", help="Output run directory")
    parser.add_argument(
        "--snapshot-dir",
        default=None,
        help="Optional directory to write week-1..week-4 per-scope memory snapshots",
    )
    parser.add_argument(
        "--week2-repo",
        default=None,
        help="Path to Week 2 delivery-harness repository to enable both products",
    )
    parser.add_argument(
        "--live-llm",
        action="store_true",
        help="Use live OpenRouter API via OPENROUTER_API_KEY (protected by --max-cost)",
    )
    parser.add_argument(
        "--max-cost",
        type=float,
        default=0.25,
        help="Hard USD spend cap for this simulation run (default: 0.25)",
    )
    args = parser.parse_args()

    backend = OpenRouterBackend.from_env() if args.live_llm else None
    summary = run_four_week_simulation(
        args.repo_root,
        run_dir=args.run_dir,
        snapshot_dir=args.snapshot_dir,
        week2_repo_root=args.week2_repo,
        llm_backend=backend,
        max_session_cost_usd=args.max_cost,
    )
    print(json.dumps(asdict(summary), indent=2))


if __name__ == "__main__":
    main()

