"""Shared base model and core enumerations for all Operator Agent schemas."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class StrictModel(BaseModel):
    """Base Pydantic v2 model forbidding undeclared fields."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PolicyTier(StrEnum):
    """Four deterministic autonomy/policy tiers governing side effects."""

    ACT = "act"
    ACT_AND_TELL = "act_and_tell"
    WAIT_FOR_APPROVAL = "wait_for_approval"
    NEVER = "never"


class MemoryScope(StrEnum):
    """Three cross-thread memory scopes."""

    PROSPECT = "prospect"
    SYSTEM_WORK = "system_work"
    BUSINESS = "business"


class RuleScope(StrEnum):
    """Scope of an owner rule defined in RULES.md and registries/owner.yaml."""

    BUSINESS = "business"
    PRODUCT = "product"
    AGENT = "agent"

