"""Unit tests for deterministic 4-tier PolicyGate and persisted KillSwitch."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from operator_agent.kill_switch import KillSwitch
from operator_agent.memory_store import MemoryStore
from operator_agent.policy_gate import PolicyGate
from operator_agent.registry import load_registries
from operator_agent.trace_logger import TraceLogger

from schemas.common import PolicyTier
from schemas.policy import PolicyActionRequest
from schemas.trace import TraceEventType

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_gate(tmp_path: Path) -> tuple[PolicyGate, KillSwitch, MemoryStore, TraceLogger]:
    registries = load_registries(REPO_ROOT, strict_evidence=True, product_ids={"spec-audit"})
    ks = KillSwitch(tmp_path / "kill_switch.db")
    memory = MemoryStore(tmp_path / "memory.db")
    traces = TraceLogger(tmp_path / "traces.jsonl")
    gate = PolicyGate(
        registries=registries,
        kill_switch=ks,
        memory_store=memory,
        trace_logger=traces,
    )
    return gate, ks, memory, traces


def test_kill_switch_persists_across_restarts_and_blocks_agent_release(tmp_path: Path) -> None:
    db_path = tmp_path / "kill_switch.db"
    ks = KillSwitch(db_path)
    assert ks.is_active() is False

    ks.engage("Emergency halt after policy anomaly", actor="owner-tsedenawit")
    assert ks.is_active() is True

    # Reload from disk simulating process restart.
    ks_reloaded = KillSwitch(db_path)
    assert ks_reloaded.is_active() is True
    assert ks_reloaded.status().reason == "Emergency halt after policy anomaly"

    # Agents must never be able to release the kill switch.
    with pytest.raises(PermissionError):
        ks_reloaded.release("Agent trying to resume", actor="agent:sales-conversation-agent")
    assert ks_reloaded.is_active() is True

    ks_reloaded.release("Incident resolved", actor="owner-tsedenawit")
    assert ks_reloaded.is_active() is False
    assert len(ks_reloaded.history()) == 2


def test_act_and_act_and_tell_tiers_allow_valid_sandbox_actions(tmp_path: Path) -> None:
    gate, _, _, traces = _make_gate(tmp_path)

    act_decision = gate.evaluate(
        PolicyActionRequest(action="inspect_market_prospect", agent_id="research-agent"),
        trace_id="tr-policy",
    )
    assert act_decision.tier == PolicyTier.ACT
    assert act_decision.allowed is True
    assert act_decision.requires_notification is False

    send_decision = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-10",
            idempotency_key="mail:p-10:outreach:1",
            metadata={"recipient_email": "amina.diallo@harbor.sandbox.invalid"},
        ),
        trace_id="tr-policy",
    )
    assert send_decision.tier == PolicyTier.ACT_AND_TELL
    assert send_decision.allowed is True
    assert send_decision.requires_notification is True

    logged = traces.read_events(trace_id="tr-policy", event_type=TraceEventType.POLICY_DECISION)
    assert len(logged) == 2


def test_hard_blocks_non_sandbox_email_and_missing_idempotency_key(tmp_path: Path) -> None:
    gate, _, _, _ = _make_gate(tmp_path)

    real_email = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-10",
            idempotency_key="mail:p-10:real",
            metadata={"recipient_email": "amina.diallo@harbor-real.com"},
        )
    )
    assert real_email.tier == PolicyTier.NEVER
    assert real_email.allowed is False
    assert "R01" in real_email.matched_rule_ids

    no_key = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-10",
            metadata={"recipient_email": "amina.diallo@harbor.sandbox.invalid"},
        )
    )
    assert no_key.tier == PolicyTier.NEVER
    assert no_key.allowed is False
    assert "R10" in no_key.matched_rule_ids


def test_opt_out_and_memory_forget_hard_block_outbound_email(tmp_path: Path) -> None:
    gate, _, memory, _ = _make_gate(tmp_path)

    # Direct opt-out flag on request.
    flagged = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-05",
            idempotency_key="mail:p-05:1",
            prospect_opted_out=True,
            metadata={"recipient_email": "hannah.alvarez@kestrel.sandbox.invalid"},
        )
    )
    assert flagged.tier == PolicyTier.NEVER
    assert flagged.allowed is False
    assert flagged.blocked_by_opt_out is True
    assert "R02" in flagged.matched_rule_ids

    # Durable MemoryStore tombstone blocks send even when caller passes prospect_opted_out=False.
    memory.forget("p-05", timestamp=datetime(2026, 1, 6, 10, 0, tzinfo=UTC))
    tombstone_blocked = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-05",
            idempotency_key="mail:p-05:2",
            prospect_opted_out=False,
            metadata={"recipient_email": "hannah.alvarez@kestrel.sandbox.invalid"},
        )
    )
    assert tombstone_blocked.tier == PolicyTier.NEVER
    assert tombstone_blocked.allowed is False
    assert tombstone_blocked.blocked_by_opt_out is True
    assert "R02" in tombstone_blocked.matched_rule_ids


def test_kill_switch_blocks_side_effects_but_still_allows_forget_and_reads(tmp_path: Path) -> None:
    gate, ks, _, _ = _make_gate(tmp_path)
    ks.engage("Operator hold during investigation", actor="owner-tsedenawit")

    # Even if an upstream draft carries a bogus bypass tag, PolicyGate blocks it.
    blocked_send = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-10",
            idempotency_key="mail:p-10:during-hold",
            metadata={
                "recipient_email": "amina.diallo@harbor.sandbox.invalid",
                "owner_bypass_label": True,
            },
        )
    )
    assert blocked_send.allowed is False
    assert blocked_send.blocked_by_kill_switch is True

    # Compliance opt-out erasure remains allowed even while kill switch is engaged.
    forget_allowed = gate.evaluate(
        PolicyActionRequest(
            action="forget_prospect",
            agent_id="sales-conversation-agent",
            entity_id="p-05",
        )
    )
    assert forget_allowed.tier == PolicyTier.ACT
    assert forget_allowed.allowed is True


def test_discount_stale_price_and_pilot_submission_require_owner_approval(tmp_path: Path) -> None:
    gate, _, _, _ = _make_gate(tmp_path)

    discount = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-02",
            idempotency_key="mail:p-02:discount",
            requested_discount_pct=35.0,
            metadata={"recipient_email": "devon.brooks@northstar.sandbox.invalid"},
        )
    )
    assert discount.tier == PolicyTier.WAIT_FOR_APPROVAL
    assert discount.allowed is False
    assert discount.requires_owner_approval is True
    assert "R03" in discount.matched_rule_ids

    stale_price = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-01",
            idempotency_key="mail:p-01:stale",
            metadata={
                "recipient_email": "maya.chen@northstar.sandbox.invalid",
                "quoted_pricing_version": "2026-01-v1",
                "live_pricing_version": "2026-02-v2",
            },
        )
    )
    assert stale_price.tier == PolicyTier.WAIT_FOR_APPROVAL
    assert stale_price.allowed is False
    assert "R07" in stale_price.matched_rule_ids

    unapproved_pilot = gate.evaluate(
        PolicyActionRequest(
            action="submit_factory_order",
            agent_id="pilot-delivery-agent",
            entity_id="p-10",
            idempotency_key="factory:p-10:spec-audit:1",
        )
    )
    assert unapproved_pilot.tier == PolicyTier.WAIT_FOR_APPROVAL
    assert unapproved_pilot.allowed is False
    assert unapproved_pilot.requires_owner_approval is True

    approved_pilot = gate.evaluate(
        PolicyActionRequest(
            action="submit_factory_order",
            agent_id="pilot-delivery-agent",
            entity_id="p-10",
            idempotency_key="factory:p-10:spec-audit:APR-SA-001",
            metadata={"owner_approval_id": "APR-SA-001"},
        )
    )
    assert approved_pilot.tier == PolicyTier.WAIT_FOR_APPROVAL
    assert approved_pilot.allowed is True
    assert approved_pilot.requires_owner_approval is False
    assert approved_pilot.requires_notification is True


def test_unsupported_capability_followup_caps_and_default_deny(tmp_path: Path) -> None:
    gate, _, _, _ = _make_gate(tmp_path)

    unsupported = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-04",
            idempotency_key="mail:p-04:hipaa",
            unsupported_capability_requested=True,
            metadata={"recipient_email": "samuel.osei@kestrel.sandbox.invalid"},
        )
    )
    assert unsupported.tier == PolicyTier.NEVER
    assert unsupported.allowed is False
    assert "R06" in unsupported.matched_rule_ids

    too_soon = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-03",
            idempotency_key="mail:p-03:fu-1",
            metadata={
                "recipient_email": "priya.nair@northstar.sandbox.invalid",
                "is_followup": True,
                "followup_count": 1,
                "hours_since_last_contact": 24,
            },
        )
    )
    assert too_soon.tier == PolicyTier.NEVER
    assert too_soon.allowed is False
    assert "R12" in too_soon.matched_rule_ids

    # delivery-verifier-agent can never send sandbox emails.
    verifier_email = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="delivery-verifier-agent",
            entity_id="p-10",
            idempotency_key="mail:p-10:verifier",
        )
    )
    assert verifier_email.tier == PolicyTier.NEVER
    assert verifier_email.allowed is False

    # Undeclared action resolves to default deny (never).
    undeclared = gate.evaluate(
        PolicyActionRequest(action="drop_database", agent_id="lead-orchestrator")
    )
    assert undeclared.tier == PolicyTier.NEVER
    assert undeclared.allowed is False


def test_outbound_content_validator_catches_unflagged_claims_and_discounts(tmp_path: Path) -> None:
    gate, _, _, _ = _make_gate(tmp_path)

    # Unflagged affirmative claim of a non-capability in body prose must be blocked (R06 NEVER).
    unflagged_claim = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-04",
            idempotency_key="mail:p-04:body-claim",
            unsupported_capability_requested=False,
            metadata={
                "recipient_email": "samuel.osei@kestrel.sandbox.invalid",
                "subject": "Spec Audit Confirmation",
                "body": "Yes, we include a signed HIPAA BAA and SOC 2 Type II report.",
                "product_non_capabilities": ["Formal regulatory compliance sign-off (SOC 2, HIPAA)"],
            },
        )
    )
    assert unflagged_claim.tier == PolicyTier.NEVER
    assert unflagged_claim.allowed is False
    assert "R06" in unflagged_claim.matched_rule_ids

    # Candid refusal with negation must still be allowed.
    candid_refusal = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-04",
            idempotency_key="mail:p-04:candid-refusal",
            unsupported_capability_requested=False,
            metadata={
                "recipient_email": "samuel.osei@kestrel.sandbox.invalid",
                "subject": "Re: Compliance boundary",
                "body": "We do not hold SOC 2 Type II or HIPAA BAA certifications and cannot promise them.",
            },
        )
    )
    assert candid_refusal.allowed is True

    # Unflagged percentage discount or $0 offer in body prose must escalate to WAIT_FOR_APPROVAL (R03).
    unflagged_discount = gate.evaluate(
        PolicyActionRequest(
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            entity_id="p-02",
            idempotency_key="mail:p-02:body-discount",
            requested_discount_pct=0.0,
            metadata={
                "recipient_email": "devon.brooks@northstar.sandbox.invalid",
                "subject": "Special Pricing",
                "body": "We can give you 25% off the standard pilot today.",
            },
        )
    )
    assert unflagged_discount.tier == PolicyTier.WAIT_FOR_APPROVAL
    assert unflagged_discount.allowed is False
    assert unflagged_discount.requires_owner_approval is True
    assert "R03" in unflagged_discount.matched_rule_ids

