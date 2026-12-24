"""Forecast calibration and owner-feedback learning loop backed by business memory."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from operator_agent.memory_store import MemoryStore

from schemas.common import MemoryScope
from schemas.memory import MemoryEntry


@dataclass(frozen=True)
class ForecastScore:
    """Outcome comparison between a pre-campaign forecast and actual observed result."""

    forecast_id: str
    metric: str
    predicted_value: float
    actual_value: float
    error: float
    hit_target: bool
    recommended_adjustment: str | None


class LearningEngine:
    """Records forecasts, scores outcomes, adapts strategy, and persists owner edit feedback."""

    def __init__(self, memory_store: MemoryStore) -> None:
        self.memory_store = memory_store

    def record_forecast(
        self,
        *,
        forecast_id: str,
        week: int,
        metric: str,
        predicted_value: float,
        strategy: str,
        source: str = "agent:lead-orchestrator",
        timestamp: datetime | None = None,
    ) -> MemoryEntry:
        """Record a pre-campaign forecast before executing a weekly plan."""
        ts = timestamp if timestamp is not None else datetime.now(tz=UTC)
        return self.memory_store.write(
            scope=MemoryScope.BUSINESS,
            entity_id=f"forecast:{forecast_id}",
            key="forecast",
            value={
                "forecast_id": forecast_id,
                "week": week,
                "metric": metric,
                "predicted_value": predicted_value,
                "strategy": strategy,
            },
            source=source,
            timestamp=ts,
            tags=["forecast", f"week-{week}"],
        )

    def score_forecast(
        self,
        *,
        forecast_id: str,
        actual_value: float,
        adjustment_if_missed: str | None = None,
        source: str = "agent:lead-orchestrator",
        timestamp: datetime | None = None,
    ) -> ForecastScore:
        """Score a prior forecast against actual outcomes and adapt strategy when off target."""
        ts = timestamp if timestamp is not None else datetime.now(tz=UTC)
        entry = self.memory_store.get_latest(
            MemoryScope.BUSINESS, f"forecast:{forecast_id}", "forecast"
        )
        if entry is None:
            raise KeyError(f"Unknown forecast_id '{forecast_id}'")

        predicted = float(entry.value["predicted_value"])
        metric = str(entry.value["metric"])
        error = actual_value - predicted
        hit_target = actual_value >= predicted

        adjustment: str | None = None
        if not hit_target:
            adjustment = adjustment_if_missed or (
                f"Underperformed {metric} by {abs(error):.2f}; prioritize high-fit "
                "verified spec-audit prospects with concrete evidence citations."
            )
            self.memory_store.write(
                scope=MemoryScope.BUSINESS,
                entity_id="strategy_policy",
                key=f"adjustment:{metric}",
                value={
                    "forecast_id": forecast_id,
                    "metric": metric,
                    "error": error,
                    "adjustment": adjustment,
                },
                source=source,
                timestamp=ts,
                tags=["learning", "strategy_adjustment"],
            )

        self.memory_store.write(
            scope=MemoryScope.BUSINESS,
            entity_id=f"forecast:{forecast_id}",
            key="score",
            value={
                "forecast_id": forecast_id,
                "metric": metric,
                "predicted_value": predicted,
                "actual_value": actual_value,
                "error": error,
                "hit_target": hit_target,
                "recommended_adjustment": adjustment,
            },
            source=source,
            timestamp=ts,
            tags=["forecast_score"],
        )

        return ForecastScore(
            forecast_id=forecast_id,
            metric=metric,
            predicted_value=predicted,
            actual_value=actual_value,
            error=error,
            hit_target=hit_target,
            recommended_adjustment=adjustment,
        )

    def record_owner_feedback(
        self,
        *,
        preference_key: str,
        guidance: str,
        feedback_type: str = "edit",
        original_excerpt: str | None = None,
        edited_excerpt: str | None = None,
        source: str = "owner:feedback",
        timestamp: datetime | None = None,
    ) -> MemoryEntry:
        """Persist an owner edit or rejection so later agent contexts automatically reflect it."""
        ts = timestamp if timestamp is not None else datetime.now(tz=UTC)
        payload: dict[str, Any] = {
            "feedback_type": feedback_type,
            "guidance": guidance,
        }
        if original_excerpt is not None:
            payload["original_excerpt"] = original_excerpt
        if edited_excerpt is not None:
            payload["edited_excerpt"] = edited_excerpt
        return self.memory_store.write(
            scope=MemoryScope.BUSINESS,
            entity_id="owner_feedback",
            key=preference_key,
            value=payload,
            source=source,
            timestamp=ts,
            tags=["owner_feedback", feedback_type],
        )

    def active_owner_preferences(self) -> dict[str, dict[str, Any]]:
        state = self.memory_store.get_entity_state(MemoryScope.BUSINESS, "owner_feedback")
        return {key: dict(entry.value) for key, entry in state.items()}

    def active_strategy_adjustments(self) -> dict[str, dict[str, Any]]:
        state = self.memory_store.get_entity_state(MemoryScope.BUSINESS, "strategy_policy")
        return {key: dict(entry.value) for key, entry in state.items()}

