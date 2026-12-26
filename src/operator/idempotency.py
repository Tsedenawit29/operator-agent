"""SQLite WAL idempotency guard ensuring side effects execute at most once across crashes."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeVar

T = TypeVar("T")


class IdempotencyStatus(StrEnum):
    """Lifecycle states for a persisted side-effect idempotency key."""

    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class IdempotencyError(RuntimeError):
    """Base error raised by IdempotencyGuard."""


class IdempotencyConflictError(IdempotencyError):
    """Raised when an existing key is reused with a different request payload."""


class InFlightIdempotencyError(IdempotencyError):
    """Raised when a key is already PENDING from a prior crashed or concurrent execution."""


@dataclass(frozen=True)
class IdempotencyRecord:
    """Persisted row in the SQLite idempotency ledger."""

    idempotency_key: str
    action: str
    agent_id: str
    entity_id: str | None
    request_hash: str
    status: IdempotencyStatus
    result: Any
    error_message: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class IdempotencyClaim:
    """Result of attempting to claim an idempotency key prior to a side effect."""

    acquired: bool
    record: IdempotencyRecord


def make_idempotency_key(*parts: str) -> str:
    """Construct a normalized deterministic idempotency key from non-empty segments."""
    cleaned = [part.strip() for part in parts if part and part.strip()]
    if not cleaned:
        raise ValueError("At least one non-empty part is required for an idempotency key")
    return ":".join(cleaned)


def _hash_payload(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _to_iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.isoformat()


class IdempotencyGuard:
    """SQLite WAL guard enforcing exactly-once execution for emails and Factory orders."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS idempotency_keys (
                    idempotency_key TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    entity_id TEXT NULL,
                    request_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT NULL,
                    error_message TEXT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_idempotency_status
                    ON idempotency_keys (status, action);
                """
            )

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> IdempotencyRecord:
        result_raw = row["result_json"]
        return IdempotencyRecord(
            idempotency_key=row["idempotency_key"],
            action=row["action"],
            agent_id=row["agent_id"],
            entity_id=row["entity_id"],
            request_hash=row["request_hash"],
            status=IdempotencyStatus(row["status"]),
            result=json.loads(result_raw) if result_raw is not None else None,
            error_message=row["error_message"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def get(self, idempotency_key: str) -> IdempotencyRecord | None:
        """Fetch an existing idempotency record, if present."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM idempotency_keys WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def claim(
        self,
        idempotency_key: str,
        *,
        action: str,
        agent_id: str,
        request_payload: Any,
        entity_id: str | None = None,
        timestamp: datetime | None = None,
        allow_retry_failed: bool = False,
    ) -> IdempotencyClaim:
        """Atomically claim `idempotency_key` as PENDING before executing a side effect."""
        if not idempotency_key.strip():
            raise ValueError("idempotency_key must be non-empty")

        req_hash = _hash_payload(request_payload)
        ts = timestamp if timestamp is not None else _utc_now()
        ts_iso = _to_iso(ts)

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    "SELECT * FROM idempotency_keys WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()

                if existing is not None:
                    record = self._row_to_record(existing)
                    if record.action != action or record.request_hash != req_hash:
                        raise IdempotencyConflictError(
                            f"Idempotency key '{idempotency_key}' was already claimed with a "
                            "different action or request payload"
                        )
                    if allow_retry_failed and record.status == IdempotencyStatus.FAILED:
                        conn.execute(
                            """
                            UPDATE idempotency_keys
                            SET status = ?, error_message = NULL, updated_at = ?
                            WHERE idempotency_key = ?
                            """,
                            (IdempotencyStatus.PENDING.value, ts_iso, idempotency_key),
                        )
                        row = conn.execute(
                            "SELECT * FROM idempotency_keys WHERE idempotency_key = ?",
                            (idempotency_key,),
                        ).fetchone()
                        conn.execute("COMMIT")
                        return IdempotencyClaim(acquired=True, record=self._row_to_record(row))
                    conn.execute("COMMIT")
                    return IdempotencyClaim(acquired=False, record=record)

                conn.execute(
                    """
                    INSERT INTO idempotency_keys (
                        idempotency_key, action, agent_id, entity_id, request_hash,
                        status, result_json, error_message, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
                    """,
                    (
                        idempotency_key,
                        action,
                        agent_id,
                        entity_id,
                        req_hash,
                        IdempotencyStatus.PENDING.value,
                        ts_iso,
                        ts_iso,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM idempotency_keys WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                conn.execute("COMMIT")
                return IdempotencyClaim(acquired=True, record=self._row_to_record(row))
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def complete(
        self,
        idempotency_key: str,
        result: Any,
        *,
        timestamp: datetime | None = None,
    ) -> IdempotencyRecord:
        """Mark a PENDING key COMPLETED and store its JSON-serializable result."""
        ts_iso = _to_iso(timestamp if timestamp is not None else _utc_now())
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM idempotency_keys WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if row is None:
                    raise IdempotencyError(f"Unknown idempotency key '{idempotency_key}'")
                if row["status"] != IdempotencyStatus.PENDING.value:
                    raise IdempotencyError(
                        f"Cannot complete key '{idempotency_key}' from status '{row['status']}'"
                    )
                conn.execute(
                    """
                    UPDATE idempotency_keys
                    SET status = ?, result_json = ?, error_message = NULL, updated_at = ?
                    WHERE idempotency_key = ?
                    """,
                    (
                        IdempotencyStatus.COMPLETED.value,
                        json.dumps(result, sort_keys=True),
                        ts_iso,
                        idempotency_key,
                    ),
                )
                updated = conn.execute(
                    "SELECT * FROM idempotency_keys WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                conn.execute("COMMIT")
                return self._row_to_record(updated)
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def fail(
        self,
        idempotency_key: str,
        error_message: str,
        *,
        timestamp: datetime | None = None,
    ) -> IdempotencyRecord:
        """Mark a PENDING key FAILED when an operation aborted cleanly before side effects."""
        ts_iso = _to_iso(timestamp if timestamp is not None else _utc_now())
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM idempotency_keys WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if row is None:
                    raise IdempotencyError(f"Unknown idempotency key '{idempotency_key}'")
                if row["status"] != IdempotencyStatus.PENDING.value:
                    raise IdempotencyError(
                        f"Cannot fail key '{idempotency_key}' from status '{row['status']}'"
                    )
                conn.execute(
                    """
                    UPDATE idempotency_keys
                    SET status = ?, error_message = ?, updated_at = ?
                    WHERE idempotency_key = ?
                    """,
                    (IdempotencyStatus.FAILED.value, error_message, ts_iso, idempotency_key),
                )
                updated = conn.execute(
                    "SELECT * FROM idempotency_keys WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                conn.execute("COMMIT")
                return self._row_to_record(updated)
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def list_pending(self, *, action: str | None = None) -> list[IdempotencyRecord]:
        """List idempotency records still in PENDING state requiring crash reconciliation."""
        query = "SELECT * FROM idempotency_keys WHERE status = ?"
        params: list[Any] = [IdempotencyStatus.PENDING.value]
        if action is not None:
            query += " AND action = ?"
            params.append(action)
        query += " ORDER BY created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._row_to_record(row) for row in rows]

    def reconcile_pending(
        self,
        idempotency_key: str,
        result: Any,
        *,
        timestamp: datetime | None = None,
    ) -> IdempotencyRecord:
        """Finalize a crashed PENDING key after verifying external side-effect state."""
        return self.complete(idempotency_key, result, timestamp=timestamp)

    def execute_once(
        self,
        idempotency_key: str,
        *,
        action: str,
        agent_id: str,
        request_payload: Any,
        fn: Callable[[], T],
        entity_id: str | None = None,
        timestamp: datetime | None = None,
    ) -> tuple[Any, bool]:
        """Run `fn()` at most once for `idempotency_key`.

        Returns `(result, executed_now)`. If already COMPLETED, returns the stored result
        with `executed_now=False`. If left PENDING by a prior crash, raises
        `InFlightIdempotencyError` so recovery reconciles instead of double-executing.
        """
        claim = self.claim(
            idempotency_key,
            action=action,
            agent_id=agent_id,
            request_payload=request_payload,
            entity_id=entity_id,
            timestamp=timestamp,
        )
        if not claim.acquired:
            if claim.record.status == IdempotencyStatus.COMPLETED:
                return claim.record.result, False
            if claim.record.status == IdempotencyStatus.PENDING:
                raise InFlightIdempotencyError(
                    f"Idempotency key '{idempotency_key}' is already PENDING; "
                    "reconcile external state before retrying"
                )
            raise IdempotencyError(
                f"Idempotency key '{idempotency_key}' previously FAILED: "
                f"{claim.record.error_message}"
            )

        result = fn()
        self.complete(idempotency_key, result, timestamp=timestamp)
        return result, True
