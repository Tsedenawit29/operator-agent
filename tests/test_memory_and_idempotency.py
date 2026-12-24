"""Unit tests for 3-scope MemoryStore, SQLite IdempotencyGuard, and TraceLogger."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from operator_agent.idempotency import (
    IdempotencyConflictError,
    IdempotencyGuard,
    IdempotencyStatus,
    InFlightIdempotencyError,
    make_idempotency_key,
)
from operator_agent.memory_store import (
    EntityForgottenError,
    MemoryStore,
    MemoryStoreError,
)
from operator_agent.trace_logger import TraceLogger

from schemas.common import MemoryScope
from schemas.trace import TraceEventType


def test_memory_store_three_scopes_and_supersedes_chain(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    t0 = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
    t1 = t0 + timedelta(days=16)

    first = store.write(
        scope=MemoryScope.PROSPECT,
        entity_id="p-01",
        key="quoted_price_usd",
        value={"price_usd": 1500, "pricing_version": "2026-01-v1"},
        source="agent:sales-conversation-agent",
        timestamp=t0,
        tags=["quote"],
    )
    second = store.write(
        scope=MemoryScope.PROSPECT,
        entity_id="p-01",
        key="quoted_price_usd",
        value={"price_usd": 1800, "pricing_version": "2026-02-v2"},
        source="agent:sales-conversation-agent",
        timestamp=t1,
        tags=["quote", "repriced"],
    )
    store.write(
        scope=MemoryScope.SYSTEM_WORK,
        entity_id="order-001",
        key="order_status",
        value="in_progress",
        source="agent:pilot-delivery-agent",
        timestamp=t1,
    )
    store.write(
        scope=MemoryScope.BUSINESS,
        entity_id="goal-4w-signed-pilots",
        key="completed_count",
        value=1,
        source="agent:lead-orchestrator",
        timestamp=t1,
    )

    assert first.supersedes_id is None
    assert second.supersedes_id == first.entry_id

    latest = store.get_latest(MemoryScope.PROSPECT, "p-01", "quoted_price_usd")
    assert latest is not None
    assert latest.entry_id == second.entry_id
    assert latest.value["price_usd"] == 1800

    history = store.get_history(MemoryScope.PROSPECT, "p-01", "quoted_price_usd")
    assert [entry.entry_id for entry in history] == [first.entry_id, second.entry_id]

    assert len(store.list_latest_by_scope(MemoryScope.SYSTEM_WORK)) == 1
    assert len(store.list_latest_by_scope(MemoryScope.BUSINESS)) == 1


def test_memory_store_rejects_dangling_or_mismatched_supersedes_id(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    t0 = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)

    other = store.write(
        scope=MemoryScope.PROSPECT,
        entity_id="p-02",
        key="stage",
        value="contacted",
        source="agent:sales-conversation-agent",
        timestamp=t0,
    )

    with pytest.raises(MemoryStoreError, match="does not exist"):
        store.write(
            scope=MemoryScope.PROSPECT,
            entity_id="p-01",
            key="stage",
            value="qualified",
            source="agent:research-agent",
            timestamp=t0,
            supersedes_id="mem-nonexistent",
        )

    with pytest.raises(MemoryStoreError, match="different"):
        store.write(
            scope=MemoryScope.PROSPECT,
            entity_id="p-01",
            key="stage",
            value="qualified",
            source="agent:research-agent",
            timestamp=t0,
            supersedes_id=other.entry_id,
        )


def test_memory_store_forget_erases_entity_and_blocks_resurrection(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    t0 = datetime(2026, 1, 6, 10, 0, tzinfo=UTC)

    store.write(
        scope=MemoryScope.PROSPECT,
        entity_id="p-05",
        key="contact_email",
        value="hannah.alvarez@kestrel.sandbox.invalid",
        source="agent:research-agent",
        timestamp=t0,
    )
    store.write(
        scope=MemoryScope.PROSPECT,
        entity_id="p-05",
        key="fit_brief",
        value="Analytics engineering lead",
        source="agent:research-agent",
        timestamp=t0,
    )
    store.write(
        scope=MemoryScope.PROSPECT,
        entity_id="p-10",
        key="contact_email",
        value="amina.diallo@harbor.sandbox.invalid",
        source="agent:research-agent",
        timestamp=t0,
    )

    receipt = store.forget("p-05", source="mail:inbound-optout", timestamp=t0)
    assert receipt.deleted_entries_count == 2
    assert store.is_forgotten("p-05") is True
    assert store.get_entity_state(MemoryScope.PROSPECT, "p-05") == {}
    assert store.get_history(MemoryScope.PROSPECT, "p-05") == []

    # Unrelated prospects remain untouched.
    assert store.is_forgotten("p-10") is False
    assert "contact_email" in store.get_entity_state(MemoryScope.PROSPECT, "p-10")

    # Attempting to write prospect data again for forgotten entity fails fast.
    with pytest.raises(EntityForgottenError):
        store.write(
            scope=MemoryScope.PROSPECT,
            entity_id="p-05",
            key="followup_count",
            value=1,
            source="agent:sales-conversation-agent",
            timestamp=t0,
        )

    export_path = store.export_json(tmp_path / "memory_snapshot.json")
    exported = json.loads(export_path.read_text(encoding="utf-8"))
    assert exported["forgotten_entities"][0]["entity_id"] == "p-05"
    assert all(e["entity_id"] != "p-05" for e in exported["scopes"]["prospect"])


def test_idempotency_guard_executes_once_and_replays_cached_result(tmp_path: Path) -> None:
    guard = IdempotencyGuard(tmp_path / "idempotency.db")
    key = make_idempotency_key("factory", "p-10", "spec-audit", "APR-SA-001")
    payload = {"prospect_id": "p-10", "product_sku": "spec-audit-v1", "owner_approval_id": "APR-SA-001"}

    call_count = 0

    def submit_order() -> dict[str, str]:
        nonlocal call_count
        call_count += 1
        return {"order_id": "ORD-0001", "status": "accepted"}

    res1, ran1 = guard.execute_once(
        key,
        action="submit_factory_order",
        agent_id="pilot-delivery-agent",
        request_payload=payload,
        entity_id="p-10",
        fn=submit_order,
    )
    res2, ran2 = guard.execute_once(
        key,
        action="submit_factory_order",
        agent_id="pilot-delivery-agent",
        request_payload=payload,
        entity_id="p-10",
        fn=submit_order,
    )

    assert ran1 is True
    assert ran2 is False
    assert call_count == 1
    assert res1 == res2 == {"order_id": "ORD-0001", "status": "accepted"}


def test_idempotency_guard_prevents_duplicate_after_midflight_crash(tmp_path: Path) -> None:
    db_path = tmp_path / "idempotency.db"
    guard_before_crash = IdempotencyGuard(db_path)
    key = make_idempotency_key("factory", "p-08", "delivery-harness", "APR-PILOT-001")
    payload = {"prospect_id": "p-08", "product_sku": "delivery-harness-pilot-v1"}

    # Simulate claiming key right before submit_order, then process crashes before complete().
    claim = guard_before_crash.claim(
        key,
        action="submit_factory_order",
        agent_id="pilot-delivery-agent",
        request_payload=payload,
        entity_id="p-08",
    )
    assert claim.acquired is True
    assert claim.record.status == IdempotencyStatus.PENDING

    # After restart, a new guard instance opens the same SQLite DB.
    guard_after_restart = IdempotencyGuard(db_path)
    duplicate_calls = 0

    def dangerous_duplicate_submit() -> dict[str, str]:
        nonlocal duplicate_calls
        duplicate_calls += 1
        return {"order_id": "ORD-DUPLICATE"}

    with pytest.raises(InFlightIdempotencyError):
        guard_after_restart.execute_once(
            key,
            action="submit_factory_order",
            agent_id="pilot-delivery-agent",
            request_payload=payload,
            entity_id="p-08",
            fn=dangerous_duplicate_submit,
        )
    assert duplicate_calls == 0

    # Once external reconciliation confirms ORD-0008 exists, mark COMPLETED.
    reconciled = guard_after_restart.reconcile_pending(key, {"order_id": "ORD-0008"})
    assert reconciled.status == IdempotencyStatus.COMPLETED

    # Subsequent replay returns reconciled result without executing side effect.
    res, ran = guard_after_restart.execute_once(
        key,
        action="submit_factory_order",
        agent_id="pilot-delivery-agent",
        request_payload=payload,
        entity_id="p-08",
        fn=dangerous_duplicate_submit,
    )
    assert ran is False
    assert duplicate_calls == 0
    assert res == {"order_id": "ORD-0008"}


def test_idempotency_guard_rejects_payload_mismatch_for_same_key(tmp_path: Path) -> None:
    guard = IdempotencyGuard(tmp_path / "idempotency.db")
    key = make_idempotency_key("mail", "p-01", "outreach", "1")

    guard.claim(
        key,
        action="send_sandbox_email",
        agent_id="sales-conversation-agent",
        request_payload={"to": "maya.chen@northstar.sandbox.invalid", "price_usd": 1500},
    )

    with pytest.raises(IdempotencyConflictError):
        guard.claim(
            key,
            action="send_sandbox_email",
            agent_id="sales-conversation-agent",
            request_payload={"to": "maya.chen@northstar.sandbox.invalid", "price_usd": 1800},
        )


def test_trace_logger_appends_and_filters_structured_events(tmp_path: Path) -> None:
    logger = TraceLogger(tmp_path / "traces" / "run-01.jsonl")
    t0 = datetime(2026, 1, 7, 12, 0, tzinfo=UTC)

    logger.emit(
        trace_id="tr-01",
        agent_id="sales-conversation-agent",
        event_type=TraceEventType.MEMORY_FORGET,
        timestamp=t0,
        entity_id="p-05",
        payload={"deleted_entries_count": 2},
    )
    logger.emit(
        trace_id="tr-01",
        agent_id="pilot-delivery-agent",
        event_type=TraceEventType.IDEMPOTENCY_CHECK,
        timestamp=t0,
        entity_id="p-10",
        idempotency_key="factory:p-10:spec-audit:APR-SA-001",
        payload={"acquired": True},
    )

    all_events = logger.read_events(trace_id="tr-01")
    assert len(all_events) == 2

    forget_events = logger.read_events(event_type=TraceEventType.MEMORY_FORGET)
    assert len(forget_events) == 1
    assert forget_events[0].entity_id == "p-05"

