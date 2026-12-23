"""Pydantic v2 schema for 3-scope cross-thread memory entries."""

from datetime import datetime
from typing import Any

from pydantic import Field

from schemas.common import MemoryScope, StrictModel


class MemoryEntry(StrictModel):
    """Single immutable fact/record stored in the 3-scope memory store.

    Updates never mutate prior rows in place; instead, a new entry records
    `supersedes_id` pointing to the prior entry ID, forming an auditable
    replacement chain. Right-to-be-forgotten removes/tombstones all entries
    matching `entity_id`.
    """

    entry_id: str = Field(..., min_length=1)
    scope: MemoryScope
    entity_id: str = Field(
        ...,
        min_length=1,
        description="Entity key (e.g., prospect_id, order_id, or business key).",
    )
    key: str = Field(..., min_length=1, description="Fact attribute key within the scope.")
    value: Any = Field(..., description="Structured JSON-serializable fact payload.")
    source: str = Field(
        ...,
        min_length=1,
        description="Origin of the fact (e.g., 'agent:research-agent', 'mail:msg-12', 'owner:approval').",
    )
    timestamp: datetime = Field(..., description="Virtual or UTC ISO-8601 timestamp.")
    supersedes_id: str | None = Field(
        default=None,
        description="Optional prior entry_id replaced by this entry.",
    )
    tags: list[str] = Field(default_factory=list)

