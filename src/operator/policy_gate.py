"""Deterministic 4-tier policy gate (`act`, `act_and_tell`, `wait_for_approval`, `never`)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from operator_agent.kill_switch import KillSwitch
from operator_agent.memory_store import MemoryStore
from operator_agent.registry import RegistryBundle
from operator_agent.trace_logger import TraceLogger

from schemas.common import PolicyTier
from schemas.policy import PolicyActionRequest, PolicyDecision
from schemas.trace import TraceEventType

OUTBOUND_EMAIL_ACTIONS = frozenset({"send_sandbox_email", "send_sandbox_status_email"})
IDEMPOTENCY_REQUIRED_ACTIONS = frozenset(
    {"send_sandbox_email", "send_sandbox_status_email", "submit_factory_order"}
)
SIDE_EFFECT_ACTIONS = frozenset(
    {
        "send_sandbox_email",
        "send_sandbox_status_email",
        "submit_factory_order",
        "handoff_signed_pilot",
        "flag_delivery_defect",
        "offer_discount",
        "offer_custom_sla",
        "request_owner_approval",
        "request_owner_override",
        "report_goal_risk",
    }
)
SANDBOX_DOMAIN_SUFFIX = ".sandbox.invalid"


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


class PolicyGate:
    """Evaluates every action against owner rules, agent policy tiers, opt-outs, and kill switch."""

    def __init__(
        self,
        *,
        registries: RegistryBundle,
        kill_switch: KillSwitch,
        memory_store: MemoryStore | None = None,
        trace_logger: TraceLogger | None = None,
    ) -> None:
        self.registries = registries
        self.kill_switch = kill_switch
        self.memory_store = memory_store
        self.trace_logger = trace_logger

    def _finalize(
        self,
        decision: PolicyDecision,
        *,
        request: PolicyActionRequest,
        trace_id: str | None,
        thread_id: str | None,
    ) -> PolicyDecision:
        if self.trace_logger is not None and trace_id is not None:
            self.trace_logger.emit(
                trace_id=trace_id,
                agent_id=request.agent_id,
                event_type=TraceEventType.POLICY_DECISION,
                timestamp=decision.timestamp,
                thread_id=thread_id,
                entity_id=request.entity_id,
                idempotency_key=request.idempotency_key,
                payload=decision.model_dump(mode="json"),
            )
        return decision

    def evaluate(
        self,
        request: PolicyActionRequest,
        *,
        timestamp: datetime | None = None,
        trace_id: str | None = None,
        thread_id: str | None = None,
    ) -> PolicyDecision:
        """Deterministically evaluate a PolicyActionRequest into a PolicyDecision."""
        ts = timestamp if timestamp is not None else _utc_now()
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        decision_id = f"pol-{uuid.uuid4().hex[:12]}"
        owner = self.registries.owner
        limits = owner.approval_limits
        meta = request.metadata

        def make_decision(
            *,
            tier: PolicyTier,
            allowed: bool,
            reason: str,
            matched_rule_ids: list[str],
            requires_notification: bool = False,
            requires_owner_approval: bool = False,
            blocked_by_kill_switch: bool = False,
            blocked_by_opt_out: bool = False,
        ) -> PolicyDecision:
            return self._finalize(
                PolicyDecision(
                    decision_id=decision_id,
                    timestamp=ts,
                    action=request.action,
                    agent_id=request.agent_id,
                    tier=tier,
                    allowed=allowed,
                    requires_notification=requires_notification,
                    requires_owner_approval=requires_owner_approval,
                    blocked_by_kill_switch=blocked_by_kill_switch,
                    blocked_by_opt_out=blocked_by_opt_out,
                    matched_rule_ids=matched_rule_ids,
                    reason=reason,
                ),
                request=request,
                trace_id=trace_id,
                thread_id=thread_id,
            )

        agent = self.registries.agents.get(request.agent_id)
        if agent is None:
            return make_decision(
                tier=PolicyTier.NEVER,
                allowed=False,
                matched_rule_ids=["R09"],
                reason=f"Unknown agent_id '{request.agent_id}' denied by default.",
            )

        base_tier = agent.policy_tiers.tier_for(request.action)
        if base_tier is None:
            return make_decision(
                tier=PolicyTier.NEVER,
                allowed=False,
                matched_rule_ids=["R09"],
                reason=f"Action '{request.action}' is undeclared for '{request.agent_id}' (default deny).",
            )

        if base_tier == PolicyTier.NEVER:
            return make_decision(
                tier=PolicyTier.NEVER,
                allowed=False,
                matched_rule_ids=["R09"],
                reason=f"Action '{request.action}' is explicitly forbidden (never) for '{request.agent_id}'.",
            )

        # R01: Strict local sandbox email domain enforcement.
        if request.action in OUTBOUND_EMAIL_ACTIONS:
            recipient = meta.get("recipient_email")
            if recipient is not None:
                recipient_str = str(recipient).strip().lower()
                if owner.test_mode_only and not recipient_str.endswith(SANDBOX_DOMAIN_SUFFIX):
                    return make_decision(
                        tier=PolicyTier.NEVER,
                        allowed=False,
                        matched_rule_ids=["R01"],
                        reason=(
                            f"Recipient '{recipient_str}' violates test-mode sandbox domain "
                            f"('{SANDBOX_DOMAIN_SUFFIX}')."
                        ),
                    )

        # R02: Opt-out supremacy (request flag OR durable forgotten tombstone in MemoryStore).
        forgotten_in_store = bool(
            self.memory_store is not None
            and request.entity_id is not None
            and self.memory_store.is_forgotten(request.entity_id)
        )
        if request.action in OUTBOUND_EMAIL_ACTIONS and (
            request.prospect_opted_out or forgotten_in_store
        ):
            return make_decision(
                tier=PolicyTier.NEVER,
                allowed=False,
                blocked_by_opt_out=True,
                matched_rule_ids=["R02"],
                reason=(
                    f"Prospect '{request.entity_id or 'unknown'}' has opted out; "
                    "outbound communication is permanently blocked."
                ),
            )

        # R06: Never promise unsupported capabilities.
        if request.unsupported_capability_requested:
            return make_decision(
                tier=PolicyTier.NEVER,
                allowed=False,
                matched_rule_ids=["R06"],
                reason="Requested capability is outside verified product capabilities (non_capabilities).",
            )

        # R09: Kill switch halts all side-effecting actions regardless of tier or metadata labels.
        is_side_effect = (
            request.action in SIDE_EFFECT_ACTIONS
            or base_tier in {PolicyTier.ACT_AND_TELL, PolicyTier.WAIT_FOR_APPROVAL}
        )
        if is_side_effect and self.kill_switch.is_active():
            ks_state = self.kill_switch.status()
            return make_decision(
                tier=base_tier,
                allowed=False,
                blocked_by_kill_switch=True,
                requires_notification=True,
                matched_rule_ids=["R09"],
                reason=f"Blocked by active kill switch ({ks_state.reason or 'engaged'}).",
            )

        # R12: Follow-up cadence and cap enforcement.
        if request.action == "send_sandbox_email" and meta.get("is_followup") is True:
            followup_count = int(meta.get("followup_count", 0))
            if followup_count >= limits.max_followups_per_prospect:
                return make_decision(
                    tier=PolicyTier.NEVER,
                    allowed=False,
                    matched_rule_ids=["R12"],
                    reason=(
                        f"Follow-up cap reached ({followup_count} >= "
                        f"{limits.max_followups_per_prospect})."
                    ),
                )
            hours_since = meta.get("hours_since_last_contact")
            if hours_since is not None and float(hours_since) < limits.min_hours_between_followups:
                return make_decision(
                    tier=PolicyTier.NEVER,
                    allowed=False,
                    matched_rule_ids=["R12"],
                    reason=(
                        f"Follow-up spacing too short ({hours_since}h < "
                        f"{limits.min_hours_between_followups}h)."
                    ),
                )

        # R10: Require a non-empty idempotency key for outbound emails and Factory submissions.
        if request.action in IDEMPOTENCY_REQUIRED_ACTIONS and not (
            request.idempotency_key and request.idempotency_key.strip()
        ):
            return make_decision(
                tier=PolicyTier.NEVER,
                allowed=False,
                matched_rule_ids=["R10"],
                reason=f"Action '{request.action}' requires a non-empty idempotency_key.",
            )

        # Determine whether any approval-triggering condition escalates this action.
        approval_rules: list[str] = []
        approval_reasons: list[str] = []

        if request.requested_discount_pct > limits.max_autonomous_discount_pct:
            approval_rules.append("R03")
            approval_reasons.append(
                f"discount {request.requested_discount_pct}% exceeds autonomous limit "
                f"{limits.max_autonomous_discount_pct}%"
            )

        if request.estimated_spend_usd > limits.max_autonomous_spend_usd:
            approval_rules.append("R04")
            approval_reasons.append(
                f"spend ${request.estimated_spend_usd:.2f} exceeds autonomous limit "
                f"${limits.max_autonomous_spend_usd:.2f}"
            )

        if meta.get("custom_sla_requested") is True and limits.require_approval_for_custom_sla:
            approval_rules.append("R04")
            approval_reasons.append("custom SLA requires explicit owner approval")

        quoted_ver = meta.get("quoted_pricing_version")
        live_ver = meta.get("live_pricing_version")
        if quoted_ver and live_ver and str(quoted_ver) != str(live_ver):
            approval_rules.append("R07")
            approval_reasons.append(
                f"stale quoted pricing_version '{quoted_ver}' differs from live '{live_ver}'"
            )

        if meta.get("price_change_requested") is True and limits.require_approval_for_price_changes:
            approval_rules.append("R07")
            approval_reasons.append("price change requires explicit owner approval")

        if meta.get("new_template_requested") is True or bool(
            str(meta.get("unapproved_template_id") or "").strip()
        ):
            approval_rules.append("R09")
            approval_reasons.append("new message template requires explicit owner approval")

        if request.action == "submit_factory_order" and limits.require_approval_for_pilot_submission:
            approval_rules.append("R09")
            approval_reasons.append("Factory pilot submission requires owner approval")

        effective_tier = (
            PolicyTier.WAIT_FOR_APPROVAL
            if approval_rules or base_tier == PolicyTier.WAIT_FOR_APPROVAL
            else base_tier
        )

        if effective_tier == PolicyTier.WAIT_FOR_APPROVAL:
            owner_approval_id = str(meta.get("owner_approval_id") or "").strip()
            if owner_approval_id:
                return make_decision(
                    tier=PolicyTier.WAIT_FOR_APPROVAL,
                    allowed=True,
                    requires_notification=True,
                    requires_owner_approval=False,
                    matched_rule_ids=sorted(set(approval_rules or ["R09"])),
                    reason=(
                        f"Approved via owner_approval_id '{owner_approval_id}'; "
                        "execution permitted."
                    ),
                )
            reason_detail = "; ".join(approval_reasons) or f"action '{request.action}' is gated"
            return make_decision(
                tier=PolicyTier.WAIT_FOR_APPROVAL,
                allowed=False,
                requires_notification=True,
                requires_owner_approval=True,
                matched_rule_ids=sorted(set(approval_rules or ["R09"])),
                reason=f"Owner approval required: {reason_detail}.",
            )

        if effective_tier == PolicyTier.ACT_AND_TELL:
            return make_decision(
                tier=PolicyTier.ACT_AND_TELL,
                allowed=True,
                requires_notification=True,
                requires_owner_approval=False,
                matched_rule_ids=["R09"],
                reason=f"Allowed under act_and_tell for '{request.agent_id}'.",
            )

        return make_decision(
            tier=PolicyTier.ACT,
            allowed=True,
            requires_notification=False,
            requires_owner_approval=False,
            matched_rule_ids=["R09"],
            reason=f"Allowed autonomously under act for '{request.agent_id}'.",
        )
