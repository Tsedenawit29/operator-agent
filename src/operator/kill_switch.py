"""Persisted SQLite WAL kill switch checked prior to every side-effecting action."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


@dataclass(frozen=True)
class KillSwitchState:
    """Current persisted state of the emergency kill switch."""

    active: bool
    reason: str | None
    updated_by: str | None
    updated_at: datetime


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _to_iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.isoformat()


class KillSwitch:
    """Durable emergency halt flag that agents can never override or release."""

    def __init__(self, db_path: Path | str, *, default_active: bool = False) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db(default_active=default_active)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_db(self, *, default_active: bool) -> None:
        now_iso = _to_iso(_utc_now())
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kill_switch_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    active INTEGER NOT NULL,
                    reason TEXT NULL,
                    updated_by TEXT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS kill_switch_events (
                    event_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    action TEXT NOT NULL,
                    active INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO kill_switch_state (id, active, reason, updated_by, updated_at)
                VALUES (1, ?, ?, ?, ?)
                """,
                (1 if default_active else 0, "initialized", "system", now_iso),
            )

    def status(self) -> KillSwitchState:
        """Read current persisted kill-switch state."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT active, reason, updated_by, updated_at FROM kill_switch_state WHERE id = 1"
            ).fetchone()
        return KillSwitchState(
            active=bool(row["active"]),
            reason=row["reason"],
            updated_by=row["updated_by"],
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def is_active(self) -> bool:
        """Return True if the kill switch is currently engaged."""
        return self.status().active

    def engage(
        self,
        reason: str,
        *,
        actor: str = "owner",
        timestamp: datetime | None = None,
    ) -> KillSwitchState:
        """Engage the kill switch immediately to halt all external side effects."""
        if not reason.strip():
            raise ValueError("Kill switch engage reason must be non-empty")
        ts = timestamp if timestamp is not None else _utc_now()
        ts_iso = _to_iso(ts)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    UPDATE kill_switch_state
                    SET active = 1, reason = ?, updated_by = ?, updated_at = ?
                    WHERE id = 1
                    """,
                    (reason.strip(), actor, ts_iso),
                )
                conn.execute(
                    """
                    INSERT INTO kill_switch_events (action, active, reason, actor, timestamp)
                    VALUES ('ENGAGE', 1, ?, ?, ?)
                    """,
                    (reason.strip(), actor, ts_iso),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self.status()

    def release(
        self,
        reason: str,
        *,
        actor: str = "owner",
        timestamp: datetime | None = None,
    ) -> KillSwitchState:
        """Release the kill switch. Only owner actors may release; agents are forbidden."""
        if not reason.strip():
            raise ValueError("Kill switch release reason must be non-empty")
        if actor.startswith("agent:") or not (
            actor == "owner" or actor.startswith(("owner-", "owner:"))
        ):
            raise PermissionError(
                f"Actor '{actor}' is not permitted to release the kill switch; "
                "only an owner actor may release it"
            )
        ts = timestamp if timestamp is not None else _utc_now()
        ts_iso = _to_iso(ts)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    UPDATE kill_switch_state
                    SET active = 0, reason = ?, updated_by = ?, updated_at = ?
                    WHERE id = 1
                    """,
                    (reason.strip(), actor, ts_iso),
                )
                conn.execute(
                    """
                    INSERT INTO kill_switch_events (action, active, reason, actor, timestamp)
                    VALUES ('RELEASE', 0, ?, ?, ?)
                    """,
                    (reason.strip(), actor, ts_iso),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self.status()

    def history(self) -> list[dict[str, str | bool]]:
        """Return chronological audit log of kill switch engagements and releases."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT action, active, reason, actor, timestamp
                FROM kill_switch_events
                ORDER BY event_seq ASC
                """
            ).fetchall()
        return [
            {
                "action": row["action"],
                "active": bool(row["active"]),
                "reason": row["reason"],
                "actor": row["actor"],
                "timestamp": row["timestamp"],
            }
            for row in rows
        ]
