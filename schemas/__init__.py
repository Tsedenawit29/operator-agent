"""Strict Pydantic v2 schemas for the Operator Agent repository.

Every schema enforces `extra="forbid"` so typos, unknown keys, or unapproved
fields in YAML registries, memory records, policy decisions, and trace events
fail fast at load or validation time.
"""

from schemas.agent import (
    AgentPolicyTierMap,
    AgentRegistry,
    ContextRecipe,
    ContextSectionSpec,
    TriggerSpec,
)
from schemas.common import MemoryScope, PolicyTier, RuleScope, StrictModel
from schemas.memory import MemoryEntry
from schemas.owner import ApprovalLimits, OwnerGoal, OwnerRegistry, OwnerRule
from schemas.policy import PolicyActionRequest, PolicyDecision
from schemas.product import (
    CapabilityClaim,
    DeliveryChannelSpec,
    FactoryContractV1Config,
    PricingOption,
    ProductRegistry,
)
from schemas.trace import TraceEvent, TraceEventType

__all__ = [
    "AgentPolicyTierMap",
    "AgentRegistry",
    "ApprovalLimits",
    "CapabilityClaim",
    "ContextRecipe",
    "ContextSectionSpec",
    "DeliveryChannelSpec",
    "FactoryContractV1Config",
    "MemoryEntry",
    "MemoryScope",
    "OwnerGoal",
    "OwnerRegistry",
    "OwnerRule",
    "PolicyActionRequest",
    "PolicyDecision",
    "PolicyTier",
    "PricingOption",
    "ProductRegistry",
    "RuleScope",
    "StrictModel",
    "TraceEvent",
    "TraceEventType",
    "TriggerSpec",
]

