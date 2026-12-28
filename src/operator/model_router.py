"""Cache-aware tiered model router and deterministic cost ledger for multi-agent steps."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from operator_agent.context_assembler import AssembledContext
from operator_agent.trace_logger import TraceLogger

from schemas.trace import TraceEventType


class ModelTier(StrEnum):
    """Logical routing tiers balancing reasoning strength, latency, and cost."""

    FAST = "fast"
    STRONG = "strong"


class BudgetExceededError(RuntimeError):
    """Raised when a model routing call would breach the configured spend cap."""


@dataclass(frozen=True)
class ModelProfile:
    """Declarative model specification and unit pricing."""

    model_id: str
    provider: str
    tier: ModelTier
    input_cost_per_1m_usd: float
    cached_input_cost_per_1m_usd: float
    output_cost_per_1m_usd: float
    max_context_chars: int = 128_000


@dataclass(frozen=True)
class RouteDecision:
    """Deterministic model selection and prefix-cache prediction for one agent step."""

    agent_id: str
    tier: ModelTier
    model: ModelProfile
    fallback_model: ModelProfile | None
    prefix_cache_key: str
    prefix_cache_hit: bool
    escalated: bool
    reason: str


@dataclass(frozen=True)
class UsageRecord:
    """Measured token and cost record for one completed model or deterministic step."""

    agent_id: str
    model_id: str
    tier: ModelTier
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    prefix_cache_hit: bool
    timestamp: datetime
    cost_source: str = "router_rate_estimate"


DEFAULT_MODEL_PROFILES: dict[ModelTier, ModelProfile] = {
    ModelTier.FAST: ModelProfile(
        model_id="google/gemini-2.5-flash",
        provider="openrouter",
        tier=ModelTier.FAST,
        input_cost_per_1m_usd=0.15,
        cached_input_cost_per_1m_usd=0.0375,
        output_cost_per_1m_usd=0.60,
    ),
    ModelTier.STRONG: ModelProfile(
        model_id="openai/gpt-4.1-mini",
        provider="openrouter",
        tier=ModelTier.STRONG,
        input_cost_per_1m_usd=0.40,
        cached_input_cost_per_1m_usd=0.10,
        output_cost_per_1m_usd=1.60,
    ),
}


def openrouter_profiles_from_env() -> dict[ModelTier, ModelProfile]:
    """Return budget-friendly OpenRouter model profiles with env-var overrides."""
    fast_id = os.getenv("OPENROUTER_FAST_MODEL", DEFAULT_MODEL_PROFILES[ModelTier.FAST].model_id)
    strong_id = os.getenv(
        "OPENROUTER_STRONG_MODEL", DEFAULT_MODEL_PROFILES[ModelTier.STRONG].model_id
    )
    return {
        ModelTier.FAST: ModelProfile(
            model_id=fast_id,
            provider="openrouter",
            tier=ModelTier.FAST,
            input_cost_per_1m_usd=0.15,
            cached_input_cost_per_1m_usd=0.0375,
            output_cost_per_1m_usd=0.60,
        ),
        ModelTier.STRONG: ModelProfile(
            model_id=strong_id,
            provider="openrouter",
            tier=ModelTier.STRONG,
            input_cost_per_1m_usd=0.40,
            cached_input_cost_per_1m_usd=0.10,
            output_cost_per_1m_usd=1.60,
        ),
    }

DEFAULT_AGENT_TIERS: dict[str, ModelTier] = {
    "lead-orchestrator": ModelTier.STRONG,
    "research-agent": ModelTier.FAST,
    "sales-conversation-agent": ModelTier.STRONG,
    "pilot-delivery-agent": ModelTier.FAST,
    "delivery-verifier-agent": ModelTier.STRONG,
}


class ModelRouter:
    """Routes each agent step to a cost-appropriate model while tracking prefix-cache hits."""

    def __init__(
        self,
        *,
        profiles: dict[ModelTier, ModelProfile] | None = None,
        agent_tiers: dict[str, ModelTier] | None = None,
        cache_ttl_seconds: int = 300,
        max_session_cost_usd: float | None = None,
        trace_logger: TraceLogger | None = None,
    ) -> None:
        self.profiles = dict(profiles or DEFAULT_MODEL_PROFILES)
        self.agent_tiers = dict(agent_tiers or DEFAULT_AGENT_TIERS)
        self.cache_ttl = timedelta(seconds=cache_ttl_seconds)
        self.max_session_cost_usd = max_session_cost_usd
        self.trace_logger = trace_logger
        self._prefix_cache_seen: dict[str, datetime] = {}
        self._usage_log: list[UsageRecord] = []

    @property
    def total_cost_usd(self) -> float:
        return sum(record.estimated_cost_usd for record in self._usage_log)

    @property
    def usage_log(self) -> list[UsageRecord]:
        return list(self._usage_log)

    def route(
        self,
        context: AssembledContext,
        *,
        high_risk: bool = False,
        timestamp: datetime | None = None,
    ) -> RouteDecision:
        """Select a model tier and check whether the static prefix hits the prompt cache."""
        if (
            self.max_session_cost_usd is not None
            and self.total_cost_usd >= self.max_session_cost_usd
        ):
            raise BudgetExceededError(
                f"Session model spend (${self.total_cost_usd:.4f}) reached limit "
                f"(${self.max_session_cost_usd:.4f})"
            )

        now = timestamp if timestamp is not None else datetime.now(tz=UTC)
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)

        base_tier = self.agent_tiers.get(context.agent_id, ModelTier.FAST)
        escalated = False
        reasons: list[str] = [f"default_tier={base_tier.value}"]

        if base_tier == ModelTier.FAST and (high_risk or context.price_drift_detected):
            tier = ModelTier.STRONG
            escalated = True
            if context.price_drift_detected:
                reasons.append("escalated:price_drift_detected")
            if high_risk:
                reasons.append("escalated:high_risk")
        else:
            tier = base_tier

        model = self.profiles[tier]
        fallback_tier = ModelTier.FAST if tier == ModelTier.STRONG else ModelTier.STRONG
        fallback_model = self.profiles.get(fallback_tier)

        cache_key = f"{model.model_id}:{context.agent_id}:{context.prefix_hash}"
        last_seen = self._prefix_cache_seen.get(cache_key)
        cache_hit = last_seen is not None and (now - last_seen) <= self.cache_ttl
        self._prefix_cache_seen[cache_key] = now

        return RouteDecision(
            agent_id=context.agent_id,
            tier=tier,
            model=model,
            fallback_model=fallback_model,
            prefix_cache_key=cache_key,
            prefix_cache_hit=cache_hit,
            escalated=escalated,
            reason=", ".join(reasons),
        )

    def record_usage(
        self,
        decision: RouteDecision,
        *,
        input_tokens: int,
        output_tokens: int,
        cached_input_tokens: int | None = None,
        actual_cost_usd: float | None = None,
        model_id_override: str | None = None,
        cost_source: str | None = None,
        timestamp: datetime | None = None,
        trace_id: str | None = None,
        thread_id: str | None = None,
        entity_id: str | None = None,
    ) -> UsageRecord:
        """Record token consumption, compute or store cost, and emit trace telemetry."""
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("Token counts must be non-negative")

        cached = (
            min(input_tokens, cached_input_tokens)
            if cached_input_tokens is not None
            else (int(input_tokens * 0.6) if decision.prefix_cache_hit else 0)
        )
        uncached = max(0, input_tokens - cached)
        model = decision.model
        used_model_id = model_id_override or model.model_id
        resolved_source = cost_source or (
            "actual_api_usage" if actual_cost_usd is not None else "router_rate_estimate"
        )
        if resolved_source == "deterministic_no_llm":
            cost = 0.0
            used_model_id = model_id_override or "deterministic-code"
            input_tokens = 0
            cached = 0
            output_tokens = 0
        elif actual_cost_usd is not None:
            cost = float(actual_cost_usd)
        else:
            cost = (
                (uncached / 1_000_000) * model.input_cost_per_1m_usd
                + (cached / 1_000_000) * model.cached_input_cost_per_1m_usd
                + (output_tokens / 1_000_000) * model.output_cost_per_1m_usd
            )
        now = timestamp if timestamp is not None else datetime.now(tz=UTC)
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)

        record = UsageRecord(
            agent_id=decision.agent_id,
            model_id=used_model_id,
            tier=decision.tier,
            input_tokens=input_tokens,
            cached_input_tokens=cached,
            output_tokens=output_tokens,
            estimated_cost_usd=cost,
            prefix_cache_hit=decision.prefix_cache_hit,
            timestamp=now,
            cost_source=resolved_source,
        )
        self._usage_log.append(record)

        if self.trace_logger is not None and trace_id is not None:
            self.trace_logger.emit(
                trace_id=trace_id,
                agent_id=decision.agent_id,
                event_type=TraceEventType.AGENT_STEP,
                timestamp=now,
                thread_id=thread_id,
                entity_id=entity_id,
                payload={
                    "model_id": used_model_id,
                    "tier": decision.tier.value,
                    "cost_source": resolved_source,
                    "prefix_cache_hit": decision.prefix_cache_hit,
                    "escalated": decision.escalated,
                    "input_tokens": input_tokens,
                    "cached_input_tokens": cached,
                    "output_tokens": output_tokens,
                    "estimated_cost_usd": round(cost, 6),
                    "reason": decision.reason,
                },
            )

        return record

    def summary_by_agent(self) -> dict[str, dict[str, Any]]:
        """Aggregate calls, cache hits, tokens, cost source, and USD cost per agent."""
        summary: dict[str, dict[str, Any]] = {}
        for rec in self._usage_log:
            bucket = summary.setdefault(
                rec.agent_id,
                {
                    "calls": 0,
                    "llm_calls": 0,
                    "deterministic_calls": 0,
                    "cache_hits": 0,
                    "input_tokens": 0,
                    "cached_input_tokens": 0,
                    "output_tokens": 0,
                    "estimated_cost_usd": 0.0,
                    "actual_api_cost_usd": 0.0,
                    "router_estimate_cost_usd": 0.0,
                },
            )
            bucket["calls"] = int(bucket["calls"]) + 1
            if rec.cost_source == "deterministic_no_llm":
                bucket["deterministic_calls"] = int(bucket["deterministic_calls"]) + 1
            else:
                bucket["llm_calls"] = int(bucket["llm_calls"]) + 1
            if rec.cost_source == "actual_api_usage":
                bucket["actual_api_cost_usd"] = (
                    float(bucket["actual_api_cost_usd"]) + rec.estimated_cost_usd
                )
            elif rec.cost_source == "router_rate_estimate":
                bucket["router_estimate_cost_usd"] = (
                    float(bucket["router_estimate_cost_usd"]) + rec.estimated_cost_usd
                )
            bucket["cache_hits"] = int(bucket["cache_hits"]) + (1 if rec.prefix_cache_hit else 0)
            bucket["input_tokens"] = int(bucket["input_tokens"]) + rec.input_tokens
            bucket["cached_input_tokens"] = (
                int(bucket["cached_input_tokens"]) + rec.cached_input_tokens
            )
            bucket["output_tokens"] = int(bucket["output_tokens"]) + rec.output_tokens
            bucket["estimated_cost_usd"] = (
                float(bucket["estimated_cost_usd"]) + rec.estimated_cost_usd
            )
        return summary

