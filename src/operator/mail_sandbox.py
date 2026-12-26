"""Local SQLite WAL mail sandbox strictly restricted to `.sandbox.invalid` addresses."""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

SANDBOX_DOMAIN_SUFFIX = ".sandbox.invalid"


class SandboxDomainError(ValueError):
    """Raised if any email address leaves the `.sandbox.invalid` test domain."""


class DuplicateMailError(RuntimeError):
    """Raised if an outbound message attempts to reuse a persisted idempotency key."""


@dataclass(frozen=True)
class SandboxMessage:
    """Single inbound or outbound email persisted in the local sandbox."""

    message_id: str
    thread_id: str
    prospect_id: str
    direction: str
    from_addr: str
    to_addr: str
    subject: str
    body: str
    idempotency_key: str | None
    timestamp: datetime
    read_by_agent: bool


def _validate_sandbox_email(address: str) -> str:
    cleaned = address.strip().lower()
    if "@" not in cleaned or not cleaned.endswith(SANDBOX_DOMAIN_SUFFIX):
        raise SandboxDomainError(
            f"Address '{address}' is rejected: test mode permits only '{SANDBOX_DOMAIN_SUFFIX}'"
        )
    return cleaned


def _to_iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.isoformat()


class MailSandbox:
    """Local-only email inbox/outbox backed by SQLite WAL."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        sender_address: str = "operator@operator-lab.sandbox.invalid",
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.sender_address = _validate_sandbox_email(sender_address)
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
                CREATE TABLE IF NOT EXISTS sandbox_messages (
                    msg_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT NOT NULL UNIQUE,
                    thread_id TEXT NOT NULL,
                    prospect_id TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    from_addr TEXT NOT NULL,
                    to_addr TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    idempotency_key TEXT NULL UNIQUE,
                    timestamp TEXT NOT NULL,
                    read_by_agent INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_sandbox_prospect
                    ON sandbox_messages (prospect_id, msg_seq);

                CREATE INDEX IF NOT EXISTS idx_sandbox_unread
                    ON sandbox_messages (direction, read_by_agent);
                """
            )

    @staticmethod
    def _row_to_msg(row: sqlite3.Row) -> SandboxMessage:
        return SandboxMessage(
            message_id=row["message_id"],
            thread_id=row["thread_id"],
            prospect_id=row["prospect_id"],
            direction=row["direction"],
            from_addr=row["from_addr"],
            to_addr=row["to_addr"],
            subject=row["subject"],
            body=row["body"],
            idempotency_key=row["idempotency_key"],
            timestamp=datetime.fromisoformat(row["timestamp"]),
            read_by_agent=bool(row["read_by_agent"]),
        )

    def send_email(
        self,
        *,
        prospect_id: str,
        to_addr: str,
        subject: str,
        body: str,
        idempotency_key: str,
        timestamp: datetime | None = None,
        thread_id: str | None = None,
    ) -> SandboxMessage:
        """Persist an outbound sandbox email after validating sandbox domain and key."""
        clean_to = _validate_sandbox_email(to_addr)
        if not idempotency_key.strip():
            raise ValueError("Outbound sandbox email requires a non-empty idempotency_key")

        ts = timestamp if timestamp is not None else datetime.now(tz=UTC)
        msg_id = f"msg-{uuid.uuid4().hex[:12]}"
        resolved_thread = thread_id or f"thread:{prospect_id}"

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT INTO sandbox_messages (
                        message_id, thread_id, prospect_id, direction, from_addr, to_addr,
                        subject, body, idempotency_key, timestamp, read_by_agent
                    )
                    VALUES (?, ?, ?, 'outbound', ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (
                        msg_id,
                        resolved_thread,
                        prospect_id,
                        self.sender_address,
                        clean_to,
                        subject,
                        body,
                        idempotency_key,
                        _to_iso(ts),
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM sandbox_messages WHERE message_id = ?",
                    (msg_id,),
                ).fetchone()
                conn.execute("COMMIT")
                return self._row_to_msg(row)
            except sqlite3.IntegrityError as exc:
                conn.execute("ROLLBACK")
                raise DuplicateMailError(
                    f"Duplicate outbound email blocked for idempotency_key '{idempotency_key}'"
                ) from exc
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def deliver_inbound_reply(
        self,
        *,
        prospect_id: str,
        from_addr: str,
        subject: str,
        body: str,
        timestamp: datetime | None = None,
        thread_id: str | None = None,
    ) -> SandboxMessage:
        """Deliver a simulated prospect reply into the local sandbox inbox."""
        clean_from = _validate_sandbox_email(from_addr)
        ts = timestamp if timestamp is not None else datetime.now(tz=UTC)
        msg_id = f"inb-{uuid.uuid4().hex[:12]}"
        resolved_thread = thread_id or f"thread:{prospect_id}"

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT INTO sandbox_messages (
                        message_id, thread_id, prospect_id, direction, from_addr, to_addr,
                        subject, body, idempotency_key, timestamp, read_by_agent
                    )
                    VALUES (?, ?, ?, 'inbound', ?, ?, ?, ?, NULL, ?, 0)
                    """,
                    (
                        msg_id,
                        resolved_thread,
                        prospect_id,
                        clean_from,
                        self.sender_address,
                        subject,
                        body,
                        _to_iso(ts),
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM sandbox_messages WHERE message_id = ?",
                    (msg_id,),
                ).fetchone()
                conn.execute("COMMIT")
                return self._row_to_msg(row)
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def unread_inbound(self) -> list[SandboxMessage]:
        """Return all unread inbound prospect replies in arrival order."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM sandbox_messages
                WHERE direction = 'inbound' AND read_by_agent = 0
                ORDER BY msg_seq ASC
                """
            ).fetchall()
        return [self._row_to_msg(row) for row in rows]

    def mark_read(self, message_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE sandbox_messages SET read_by_agent = 1 WHERE message_id = ?",
                (message_id,),
            )

    def get_thread(self, prospect_id: str) -> list[SandboxMessage]:
        """Return full chronological message thread for one prospect."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM sandbox_messages
                WHERE prospect_id = ?
                ORDER BY msg_seq ASC
                """,
                (prospect_id,),
            ).fetchall()
        return [self._row_to_msg(row) for row in rows]

    def outbound_messages(self, prospect_id: str | None = None) -> list[SandboxMessage]:
        with self._connect() as conn:
            if prospect_id is None:
                rows = conn.execute(
                    "SELECT * FROM sandbox_messages WHERE direction = 'outbound' ORDER BY msg_seq"
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM sandbox_messages
                    WHERE direction = 'outbound' AND prospect_id = ?
                    ORDER BY msg_seq
                    """,
                    (prospect_id,),
                ).fetchall()
        return [self._row_to_msg(row) for row in rows]
