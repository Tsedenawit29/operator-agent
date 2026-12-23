"""Pydantic v2 schema for append-only trace events."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import Field

from schemas.common import StrictModel


class TraceEventType(StrEnum):
    """Normalized trace event categories for observability and evals."""

    AGENT_STEP = "agent_step"
    CONTEXT_ASSEMBLED = "context_assembled"
    POLICY_DECISION = "policy_decision"
    IDEMPOTENCY_CHECK = "idempotency_check"
    TOOL_CALL = "tool_call"
    MEMORY_WRITE = "memory_write"
    MEMORY_FORGET = "memory_forget"
    MAIL_EVENT = "mail_event"
    FACTORY_ORDER = "factory_order"
    KILL_SWITCH = "kill_switch"
    CHECKPOINT_RECOVERY = "checkpoint_recovery"
    ERROR = "error"


class TraceEvent(StrictModel):
    """Structured event appended to traces/*.jsonl."""

    trace_id: str = Field(..., min_length=1)
    event_id: str = Field(..., min_length=1)
    timestamp: datetime
    agent_id: str = Field(..., min_length=1)
    event_type: TraceEventType
    thread_id: str | None = None
    entity_id: str | None = None
    idempotency_key: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)

