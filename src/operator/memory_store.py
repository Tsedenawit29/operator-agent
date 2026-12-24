"""Three-scope SQLite cross-thread memory store (`prospect`, `system_work`, `business`)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from schemas.common import MemoryScope
from schemas.memory import MemoryEntry


class MemoryStoreError(ValueError):
    """Base error for memory store invariant violations."""


class EntityForgottenError(MemoryStoreError):
    """Raised when attempting to write prospect memory for a forgotten entity."""


@dataclass(frozen=True)
class ForgetReceipt:
    """Audit record returned after right-to-be-forgotten erasure."""

    entity_id: str
    forgotten_at: datetime
    deleted_entries_count: int
    reason: str
    source: str


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _to_iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.isoformat()


class MemoryStore:
    """Append-only, 3-scope SQLite memory store with replacement chains and erasure."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memory_entries (
                    row_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    entry_id TEXT NOT NULL UNIQUE,
                    scope TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    source TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    supersedes_id TEXT NULL,
                    tags_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_memory_scope_entity_key
                    ON memory_entries (scope, entity_id, key, row_seq);

                CREATE INDEX IF NOT EXISTS idx_memory_entity
                    ON memory_entries (entity_id);

                CREATE TABLE IF NOT EXISTS forgotten_entities (
                    entity_id TEXT PRIMARY KEY,
                    forgotten_at TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    source TEXT NOT NULL,
                    deleted_entries_count INTEGER NOT NULL
                );
                """
            )

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> MemoryEntry:
        return MemoryEntry(
            entry_id=row["entry_id"],
            scope=MemoryScope(row["scope"]),
            entity_id=row["entity_id"],
            key=row["key"],
            value=json.loads(row["value_json"]),
            source=row["source"],
            timestamp=datetime.fromisoformat(row["timestamp"]),
            supersedes_id=row["supersedes_id"],
            tags=json.loads(row["tags_json"]),
        )

    def write(
        self,
        *,
        scope: MemoryScope | str,
        entity_id: str,
        key: str,
        value: Any,
        source: str,
        timestamp: datetime | None = None,
        supersedes_id: str | None = None,
        tags: list[str] | None = None,
        entry_id: str | None = None,
    ) -> MemoryEntry:
        """Append a new immutable memory entry, chaining `supersedes_id` automatically."""
        resolved_scope = MemoryScope(scope)
        ts = timestamp if timestamp is not None else _utc_now()
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if resolved_scope == MemoryScope.PROSPECT:
                    forgotten = conn.execute(
                        "SELECT 1 FROM forgotten_entities WHERE entity_id = ?",
                        (entity_id,),
                    ).fetchone()
                    if forgotten is not None:
                        raise EntityForgottenError(
                            f"Cannot write prospect memory for forgotten entity '{entity_id}'"
                        )

                latest = conn.execute(
                    """
                    SELECT entry_id FROM memory_entries
                    WHERE scope = ? AND entity_id = ? AND key = ?
                    ORDER BY row_seq DESC
                    LIMIT 1
                    """,
                    (resolved_scope.value, entity_id, key),
                ).fetchone()

                resolved_supersedes = supersedes_id
                if resolved_supersedes is None and latest is not None:
                    resolved_supersedes = latest["entry_id"]
                elif resolved_supersedes is not None:
                    prior = conn.execute(
                        """
                        SELECT scope, entity_id, key FROM memory_entries
                        WHERE entry_id = ?
                        """,
                        (resolved_supersedes,),
                    ).fetchone()
                    if prior is None:
                        raise MemoryStoreError(
                            f"supersedes_id '{resolved_supersedes}' does not exist"
                        )
                    if (
                        prior["scope"] != resolved_scope.value
                        or prior["entity_id"] != entity_id
                        or prior["key"] != key
                    ):
                        raise MemoryStoreError(
                            f"supersedes_id '{resolved_supersedes}' belongs to a different "
                            "(scope, entity_id, key)"
                        )

                entry = MemoryEntry(
                    entry_id=entry_id or f"mem-{uuid.uuid4().hex[:12]}",
                    scope=resolved_scope,
                    entity_id=entity_id,
                    key=key,
                    value=value,
                    source=source,
                    timestamp=ts,
                    supersedes_id=resolved_supersedes,
                    tags=list(tags or []),
                )

                conn.execute(
                    """
                    INSERT INTO memory_entries (
                        entry_id, scope, entity_id, key, value_json,
                        source, timestamp, supersedes_id, tags_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.entry_id,
                        entry.scope.value,
                        entry.entity_id,
                        entry.key,
                        json.dumps(entry.value, sort_keys=True),
                        entry.source,
                        _to_iso(entry.timestamp),
                        entry.supersedes_id,
                        json.dumps(entry.tags),
                    ),
                )
                conn.execute("COMMIT")
                return entry
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def get_latest(
        self,
        scope: MemoryScope | str,
        entity_id: str,
        key: str,
    ) -> MemoryEntry | None:
        """Return the latest non-superseded entry for (scope, entity_id, key)."""
        resolved_scope = MemoryScope(scope)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM memory_entries
                WHERE scope = ? AND entity_id = ? AND key = ?
                ORDER BY row_seq DESC
                LIMIT 1
                """,
                (resolved_scope.value, entity_id, key),
            ).fetchone()
        return self._row_to_entry(row) if row is not None else None

    def get_entity_state(
        self,
        scope: MemoryScope | str,
        entity_id: str,
    ) -> dict[str, MemoryEntry]:
        """Return the current latest entry per key for an entity within a scope."""
        resolved_scope = MemoryScope(scope)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT m.*
                FROM memory_entries AS m
                INNER JOIN (
                    SELECT key, MAX(row_seq) AS max_seq
                    FROM memory_entries
                    WHERE scope = ? AND entity_id = ?
                    GROUP BY key
                ) AS latest
                    ON m.key = latest.key AND m.row_seq = latest.max_seq
                WHERE m.scope = ? AND m.entity_id = ?
                ORDER BY m.key ASC
                """,
                (resolved_scope.value, entity_id, resolved_scope.value, entity_id),
            ).fetchall()
        return {row["key"]: self._row_to_entry(row) for row in rows}

    def get_history(
        self,
        scope: MemoryScope | str,
        entity_id: str,
        key: str | None = None,
    ) -> list[MemoryEntry]:
        """Return chronological append-only history for an entity (and optional key)."""
        resolved_scope = MemoryScope(scope)
        with self._connect() as conn:
            if key is None:
                rows = conn.execute(
                    """
                    SELECT * FROM memory_entries
                    WHERE scope = ? AND entity_id = ?
                    ORDER BY row_seq ASC
                    """,
                    (resolved_scope.value, entity_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM memory_entries
                    WHERE scope = ? AND entity_id = ? AND key = ?
                    ORDER BY row_seq ASC
                    """,
                    (resolved_scope.value, entity_id, key),
                ).fetchall()
        return [self._row_to_entry(row) for row in rows]

    def list_latest_by_scope(
        self,
        scope: MemoryScope | str,
        *,
        entity_id: str | None = None,
    ) -> list[MemoryEntry]:
        """List all current active entries in a scope (optionally filtered by entity_id)."""
        resolved_scope = MemoryScope(scope)
        with self._connect() as conn:
            if entity_id is not None:
                return list(self.get_entity_state(resolved_scope, entity_id).values())
            rows = conn.execute(
                """
                SELECT m.*
                FROM memory_entries AS m
                INNER JOIN (
                    SELECT entity_id, key, MAX(row_seq) AS max_seq
                    FROM memory_entries
                    WHERE scope = ?
                    GROUP BY entity_id, key
                ) AS latest
                    ON m.entity_id = latest.entity_id
                    AND m.key = latest.key
                    AND m.row_seq = latest.max_seq
                WHERE m.scope = ?
                ORDER BY m.entity_id ASC, m.key ASC
                """,
                (resolved_scope.value, resolved_scope.value),
            ).fetchall()
        return [self._row_to_entry(row) for row in rows]

    def forget(
        self,
        entity_id: str,
        *,
        reason: str = "opt_out_right_to_be_forgotten",
        source: str = "policy:forget",
        timestamp: datetime | None = None,
    ) -> ForgetReceipt:
        """Erase all stored memory entries for `entity_id` and record a durable tombstone."""
        ts = timestamp if timestamp is not None else _utc_now()
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = conn.execute(
                    "DELETE FROM memory_entries WHERE entity_id = ?",
                    (entity_id,),
                )
                deleted = cursor.rowcount
                existing = conn.execute(
                    "SELECT deleted_entries_count FROM forgotten_entities WHERE entity_id = ?",
                    (entity_id,),
                ).fetchone()
                total_deleted = deleted + (
                    int(existing["deleted_entries_count"]) if existing is not None else 0
                )
                conn.execute(
                    """
                    INSERT INTO forgotten_entities (
                        entity_id, forgotten_at, reason, source, deleted_entries_count
                    )
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(entity_id) DO UPDATE SET
                        forgotten_at = excluded.forgotten_at,
                        reason = excluded.reason,
                        source = excluded.source,
                        deleted_entries_count = excluded.deleted_entries_count
                    """,
                    (entity_id, _to_iso(ts), reason, source, total_deleted),
                )
                conn.execute("COMMIT")
                return ForgetReceipt(
                    entity_id=entity_id,
                    forgotten_at=ts,
                    deleted_entries_count=deleted,
                    reason=reason,
                    source=source,
                )
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def is_forgotten(self, entity_id: str) -> bool:
        """Return True if `entity_id` has been erased via `forget()`."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM forgotten_entities WHERE entity_id = ?",
                (entity_id,),
            ).fetchone()
        return row is not None

    def export_json(self, output_path: Path | str) -> Path:
        """Export current latest memory state per scope and tombstone IDs as JSON."""
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            forgotten_rows = conn.execute(
                "SELECT entity_id, forgotten_at, reason FROM forgotten_entities ORDER BY entity_id"
            ).fetchall()
        snapshot = {
            "scopes": {
                scope.value: [
                    entry.model_dump(mode="json")
                    for entry in self.list_latest_by_scope(scope)
                ]
                for scope in MemoryScope
            },
            "forgotten_entities": [dict(row) for row in forgotten_rows],
        }
        target.write_text(json.dumps(snapshot, indent=2, sort_keys=True), encoding="utf-8")
        return target

    def sync_scope_files(self, output_dir: Path | str) -> dict[MemoryScope, Path]:
        """Write inspectable per-scope JSON files (`prospect.json`, `system_work.json`, `business.json`)."""
        base = Path(output_dir)
        base.mkdir(parents=True, exist_ok=True)
        written: dict[MemoryScope, Path] = {}
        for scope in MemoryScope:
            entries = [
                entry.model_dump(mode="json") for entry in self.list_latest_by_scope(scope)
            ]
            path = base / f"{scope.value}.json"
            path.write_text(json.dumps(entries, indent=2, sort_keys=True), encoding="utf-8")
            written[scope] = path

        with self._connect() as conn:
            forgotten_rows = conn.execute(
                "SELECT entity_id, forgotten_at, reason, source FROM forgotten_entities "
                "ORDER BY entity_id"
            ).fetchall()
        (base / "forgotten_entities.json").write_text(
            json.dumps([dict(row) for row in forgotten_rows], indent=2, sort_keys=True),
            encoding="utf-8",
        )
        return written
