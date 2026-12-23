"""Pydantic v2 schema for registries/agents/*.yaml."""

from typing import Literal

from pydantic import Field

from schemas.common import MemoryScope, PolicyTier, StrictModel


class ContextSectionSpec(StrictModel):
    """One bounded section inside an agent's assembled context recipe."""

    name: str = Field(..., min_length=1)
    source: str = Field(
        ...,
        min_length=1,
        description="Single source of truth identifier (e.g., 'registry:owner', 'memory:prospect').",
    )
    max_chars: int = Field(..., ge=64, le=32000)
    required: bool = Field(default=True)
    trust_level: Literal["trusted_system", "trusted_registry", "untrusted_external"] = Field(
        default="trusted_registry",
        description="Untrusted external content must be isolated inside data delimiters.",
    )


class ContextRecipe(StrictModel):
    """Strict context assembly specification and size budget for an agent."""

    total_max_chars: int = Field(..., ge=512, le=64000)
    compaction_strategy: str = Field(..., min_length=5)
    preserved_commitment_fields: list[str] = Field(default_factory=list)
    sections: list[ContextSectionSpec] = Field(..., min_length=1)


class TriggerSpec(StrictModel):
    """Event or schedule that activates an agent."""

    event: str = Field(..., min_length=1)
    description: str = Field(..., min_length=5)


class AgentPolicyTierMap(StrictModel):
    """Mapping of action names allowed/gated for this agent."""

    act: list[str] = Field(default_factory=list)
    act_and_tell: list[str] = Field(default_factory=list)
    wait_for_approval: list[str] = Field(default_factory=list)
    never: list[str] = Field(default_factory=list)

    def tier_for(self, action: str) -> PolicyTier | None:
        """Return the configured PolicyTier for an action, or None if undeclared."""
        if action in self.never:
            return PolicyTier.NEVER
        if action in self.wait_for_approval:
            return PolicyTier.WAIT_FOR_APPROVAL
        if action in self.act_and_tell:
            return PolicyTier.ACT_AND_TELL
        if action in self.act:
            return PolicyTier.ACT
        return None


class AgentRegistry(StrictModel):
    """Top-level schema for registries/agents/*.yaml."""

    schema_version: str = Field(default="1.0")
    agent_id: str = Field(..., pattern=r"^[a-z0-9-]+$")
    name: str = Field(..., min_length=1)
    role: Literal["lead", "specialist"]
    mission: str = Field(..., min_length=10)
    context_recipe: ContextRecipe
    memory_scopes_read: list[MemoryScope] = Field(..., min_length=1)
    memory_scopes_write: list[MemoryScope] = Field(default_factory=list)
    tools: list[str] = Field(..., min_length=1)
    policy_tiers: AgentPolicyTierMap
    triggers: list[TriggerSpec] = Field(..., min_length=1)

