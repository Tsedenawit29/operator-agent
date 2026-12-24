"""Deterministic 4-week virtual clock and quiet heartbeat scheduler."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class HeartbeatCheck:
    """Result of a zero-LLM heartbeat check deciding whether to wake agents."""

    should_wake: bool
    reasons: tuple[str, ...]
    timestamp: datetime


class VirtualClock:
    """Deterministic simulation clock for compressed 4-week operator runs."""

    def __init__(
        self,
        start_time: datetime | None = None,
        *,
        horizon_weeks: int = 4,
    ) -> None:
        base = start_time if start_time is not None else datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
        if base.tzinfo is None:
            base = base.replace(tzinfo=UTC)
        self.start_time = base
        self._now = base
        self.horizon_weeks = horizon_weeks

    @property
    def now(self) -> datetime:
        return self._now

    def advance(
        self,
        *,
        days: int = 0,
        hours: int = 0,
        minutes: int = 0,
    ) -> datetime:
        """Advance the virtual clock forward monotonically."""
        delta = timedelta(days=days, hours=hours, minutes=minutes)
        if delta.total_seconds() < 0:
            raise ValueError("VirtualClock cannot move backwards")
        self._now = self._now + delta
        return self._now

    @property
    def elapsed_hours(self) -> float:
        return (self._now - self.start_time).total_seconds() / 3600.0

    @property
    def day_index(self) -> int:
        """1-indexed virtual day since start_time."""
        return int((self._now - self.start_time).total_seconds() // 86400) + 1

    @property
    def week_index(self) -> int:
        """1-indexed virtual week since start_time."""
        return ((self.day_index - 1) // 7) + 1

    def elapsed_fraction(self) -> float:
        """Fraction of the configured horizon elapsed in [0.0, 1.0]."""
        total_seconds = self.horizon_weeks * 7 * 86400
        if total_seconds <= 0:
            return 1.0
        raw = (self._now - self.start_time).total_seconds() / total_seconds
        return min(1.0, max(0.0, raw))

    def evaluate_heartbeat(
        self,
        *,
        unread_replies: int = 0,
        due_followups: int = 0,
        pending_owner_decisions: int = 0,
        orders_due_for_poll: int = 0,
        goal_risk_alert_due: bool = False,
    ) -> HeartbeatCheck:
        """Return whether any pipeline trigger warrants waking an agent."""
        reasons: list[str] = []
        if unread_replies > 0:
            reasons.append(f"unread_replies={unread_replies}")
        if due_followups > 0:
            reasons.append(f"due_followups={due_followups}")
        if pending_owner_decisions > 0:
            reasons.append(f"pending_owner_decisions={pending_owner_decisions}")
        if orders_due_for_poll > 0:
            reasons.append(f"orders_due_for_poll={orders_due_for_poll}")
        if goal_risk_alert_due:
            reasons.append("goal_risk_alert_due")
        return HeartbeatCheck(
            should_wake=bool(reasons),
            reasons=tuple(reasons),
            timestamp=self._now,
        )
