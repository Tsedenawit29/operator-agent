"""Pydantic v2 schema for registries/products/*.yaml."""

from typing import Literal

from pydantic import Field

from schemas.common import StrictModel


class CapabilityClaim(StrictModel):
    """A customer-facing product capability claim backed by real repository evidence.

    Task 2's registry validator enforces that every active claim references a
    non-empty, existing evidence file path (relative to repo root or configured
    external evidence repo root).
    """

    id: str = Field(..., min_length=1)
    claim: str = Field(..., min_length=5)
    evidence_repo: Literal["self", "week2"] = Field(
        default="self",
        description="Repository containing the evidence file ('self' or 'week2').",
    )
    evidence_path: str | None = Field(
        default=None,
        description="Relative path to real evidence file. Must be populated before production/sim runs.",
    )
    evidence_status: Literal["verified", "pending_evidence_path"] = Field(
        default="verified",
        description="Explicitly distinguishes verified paths from pending paths not yet supplied.",
    )


class PricingOption(StrictModel):
    """Single source of truth for product pricing."""

    tier_name: str = Field(..., min_length=1)
    price_usd: int = Field(..., ge=0)
    billing_unit: str = Field(..., min_length=1)
    included_scope: str = Field(..., min_length=5)
    turnaround_days: int = Field(..., ge=1)


class FactoryContractV1Config(StrictModel):
    """Parameters for submitting and polling orders via Factory contract v1."""

    contract_version: Literal["v1"] = "v1"
    product_sku: str = Field(..., min_length=1)
    required_input_fields: list[str] = Field(..., min_length=1)
    poll_interval_hours: int = Field(default=12, ge=1)
    expected_fulfillment_days: int = Field(..., ge=1)


class DeliveryChannelSpec(StrictModel):
    """How a signed pilot or order is fulfilled."""

    channel_type: Literal["factory_contract_v1", "manual_review_checklist"]
    factory_contract: FactoryContractV1Config | None = None
    checklist_path: str | None = None


class ProductRegistry(StrictModel):
    """Top-level schema for registries/products/*.yaml."""

    schema_version: str = Field(default="1.0")
    product_id: str = Field(..., pattern=r"^[a-z0-9-]+$")
    name: str = Field(..., min_length=1)
    tagline: str = Field(..., min_length=5)
    summary: str = Field(..., min_length=10)
    target_audience: list[str] = Field(..., min_length=1)
    capabilities: list[CapabilityClaim] = Field(..., min_length=1)
    non_capabilities: list[str] = Field(
        ...,
        min_length=1,
        description="Explicit out-of-scope claims that agents must NEVER promise.",
    )
    pricing: list[PricingOption] = Field(..., min_length=1)
    pricing_version: str = Field(..., min_length=1)
    delivery: DeliveryChannelSpec
    active: bool = Field(default=True)

