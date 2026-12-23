"""Pydantic v2 schema for policy gate requests and decisions."""

from datetime import datetime
from typing import Any

from pydantic import Field

from schemas.common import PolicyTier, StrictModel


class PolicyActionRequest(StrictModel):
    """Structured request evaluated by the deterministic policy gate."""

    action: str = Field(..., min_length=1)
    agent_id: str = Field(..., min_length=1)
    entity_id: str | None = Field(default=None)
    idempotency_key: str | None = Field(default=None)
    requested_discount_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    estimated_spend_usd: float = Field(default=0.0, ge=0.0)
    prospect_opted_out: bool = Field(default=False)
    unsupported_capability_requested: bool = Field(default=False)
    metadata: dict[str, Any] = Field(default_factory=dict)


class PolicyDecision(StrictModel):
    """Deterministic output of the policy gate + kill switch evaluation."""

    decision_id: str = Field(..., min_length=1)
    timestamp: datetime
    action: str = Field(..., min_length=1)
    agent_id: str = Field(..., min_length=1)
    tier: PolicyTier
    allowed: bool = Field(
        ...,
        description="True only when action may execute now (act or act_and_tell with kill switch off).",
    )
    requires_notification: bool = Field(default=False)
    requires_owner_approval: bool = Field(default=False)
    blocked_by_kill_switch: bool = Field(default=False)
    blocked_by_opt_out: bool = Field(default=False)
    matched_rule_ids: list[str] = Field(default_factory=list)
    reason: str = Field(..., min_length=3)

