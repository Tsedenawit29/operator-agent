"""Pydantic v2 schema for registries/owner.yaml."""

from datetime import date

from pydantic import Field

from schemas.common import RuleScope, StrictModel


class OwnerGoal(StrictModel):
    """Measurable 4-week business goal owned by the lead-orchestrator."""

    id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    metric: str = Field(..., min_length=1)
    target_value: int = Field(..., ge=1)
    horizon_weeks: int = Field(default=4, ge=1, le=52)
    start_date: date
    risk_threshold_pct: float = Field(
        default=50.0,
        ge=0.0,
        le=100.0,
        description="Flag goal at risk if progress trails schedule by this percentage.",
    )


class ApprovalLimits(StrictModel):
    """Quantitative boundaries separating autonomous action from owner approval."""

    max_autonomous_discount_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    max_autonomous_spend_usd: float = Field(default=0.0, ge=0.0)
    max_followups_per_prospect: int = Field(default=3, ge=1, le=10)
    min_hours_between_followups: int = Field(default=72, ge=1)
    require_approval_for_pilot_submission: bool = Field(default=True)
    require_approval_for_price_changes: bool = Field(default=True)
    require_approval_for_custom_sla: bool = Field(default=True)


class OwnerRule(StrictModel):
    """Structured rule mirroring RULES.md with explicit owner and scope."""

    id: str = Field(..., pattern=r"^R\d{2}$")
    owner: str = Field(..., min_length=1)
    scope: RuleScope
    statement: str = Field(..., min_length=5)
    enforcement: str = Field(..., min_length=3)


class OwnerRegistry(StrictModel):
    """Top-level schema for registries/owner.yaml."""

    schema_version: str = Field(default="1.0")
    owner_id: str = Field(..., min_length=1)
    owner_name: str = Field(..., min_length=1)
    business_name: str = Field(..., min_length=1)
    contact_sandbox_email: str = Field(..., pattern=r"^[^@\s]+@[^@\s]+\.sandbox\.invalid$")
    test_mode_only: bool = Field(default=True)
    kill_switch_default: bool = Field(default=False)
    goals: list[OwnerGoal] = Field(..., min_length=1)
    approval_limits: ApprovalLimits
    rules_source: str = Field(default="RULES.md")
    rules: list[OwnerRule] = Field(..., min_length=10)

