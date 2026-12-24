"""Append-only structured JSONL trace logger backed by strict TraceEvent schemas."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from schemas.trace import TraceEvent, TraceEventType


class TraceLogger:
    """Append-only JSONL writer and reader for structured agent audit events."""

    def __init__(self, log_path: Path | str) -> None:
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, event: TraceEvent) -> TraceEvent:
        """Validate and append a single TraceEvent line to the JSONL file."""
        validated = TraceEvent.model_validate(event)
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(validated.model_dump_json() + "\n")
        return validated

    def emit(
        self,
        *,
        trace_id: str,
        agent_id: str,
        event_type: TraceEventType | str,
        timestamp: datetime | None = None,
        thread_id: str | None = None,
        entity_id: str | None = None,
        idempotency_key: str | None = None,
        payload: dict[str, Any] | None = None,
        event_id: str | None = None,
    ) -> TraceEvent:
        """Construct, validate, and append a TraceEvent."""
        ts = timestamp if timestamp is not None else datetime.now(tz=UTC)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        event = TraceEvent(
            trace_id=trace_id,
            event_id=event_id or f"evt-{uuid.uuid4().hex[:12]}",
            timestamp=ts,
            agent_id=agent_id,
            event_type=TraceEventType(event_type),
            thread_id=thread_id,
            entity_id=entity_id,
            idempotency_key=idempotency_key,
            payload=dict(payload or {}),
        )
        return self.append(event)

    def read_events(
        self,
        *,
        trace_id: str | None = None,
        event_type: TraceEventType | str | None = None,
        entity_id: str | None = None,
    ) -> list[TraceEvent]:
        """Read and filter persisted TraceEvents in append order."""
        if not self.log_path.is_file():
            return []
        target_type = TraceEventType(event_type) if event_type is not None else None
        results: list[TraceEvent] = []
        with self.log_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                event = TraceEvent.model_validate_json(stripped)
                if trace_id is not None and event.trace_id != trace_id:
                    continue
                if target_type is not None and event.event_type != target_type:
                    continue
                if entity_id is not None and event.entity_id != entity_id:
                    continue
                results.append(event)
        return results

