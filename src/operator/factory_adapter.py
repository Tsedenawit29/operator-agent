"""Mock Factory contract v1 adapter (`submit_order`, `order_status`) persisted in SQLite WAL."""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from schemas.product import ProductRegistry


class FactoryContractError(ValueError):
    """Raised when an order submission violates Factory contract v1 schema requirements."""


class DuplicateFactoryOrderError(RuntimeError):
    """Raised if submit_order attempts to reuse an existing idempotency_key."""


@dataclass(frozen=True)
class FactoryOrder:
    """Persisted order state exposed by Factory contract v1."""

    order_id: str
    idempotency_key: str
    product_id: str
    product_sku: str
    prospect_id: str
    owner_approval_id: str
    pricing_version: str
    status: str
    payload: dict[str, Any]
    artifact: dict[str, Any] | None
    submitted_at: datetime
    updated_at: datetime
    expected_fulfillment_days: int


def _to_iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.isoformat()


class FactoryContractV1Adapter:
    """SQLite-backed Factory contract v1 front door validating schema contracts strictly."""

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
                CREATE TABLE IF NOT EXISTS factory_orders (
                    order_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id TEXT NOT NULL UNIQUE,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    product_id TEXT NOT NULL,
                    product_sku TEXT NOT NULL,
                    prospect_id TEXT NOT NULL,
                    owner_approval_id TEXT NOT NULL,
                    pricing_version TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    artifact_json TEXT NULL,
                    defect_mode TEXT NULL,
                    submitted_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    expected_fulfillment_days INTEGER NOT NULL
                );
                """
            )

    @staticmethod
    def _row_to_order(row: sqlite3.Row) -> FactoryOrder:
        artifact_raw = row["artifact_json"]
        return FactoryOrder(
            order_id=row["order_id"],
            idempotency_key=row["idempotency_key"],
            product_id=row["product_id"],
            product_sku=row["product_sku"],
            prospect_id=row["prospect_id"],
            owner_approval_id=row["owner_approval_id"],
            pricing_version=row["pricing_version"],
            status=row["status"],
            payload=json.loads(row["payload_json"]),
            artifact=json.loads(artifact_raw) if artifact_raw is not None else None,
            submitted_at=datetime.fromisoformat(row["submitted_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            expected_fulfillment_days=int(row["expected_fulfillment_days"]),
        )

    def submit_order(
        self,
        product: ProductRegistry,
        *,
        idempotency_key: str,
        payload: dict[str, Any],
        timestamp: datetime | None = None,
    ) -> FactoryOrder:
        """Validate required contract fields and submit an order to Factory contract v1."""
        contract = product.delivery.factory_contract
        if product.delivery.channel_type != "factory_contract_v1" or contract is None:
            raise FactoryContractError(
                f"Product '{product.product_id}' is not configured for factory_contract_v1"
            )
        if not idempotency_key.strip():
            raise FactoryContractError("submit_order requires a non-empty idempotency_key")

        missing_or_blank = [
            field
            for field in contract.required_input_fields
            if field not in payload or not str(payload[field] or "").strip()
        ]
        if missing_or_blank:
            raise FactoryContractError(
                f"Factory contract v1 rejected payload for '{product.product_id}': "
                f"missing or blank required fields {missing_or_blank}"
            )

        ts = timestamp if timestamp is not None else datetime.now(tz=UTC)
        ts_iso = _to_iso(ts)
        order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT INTO factory_orders (
                        order_id, idempotency_key, product_id, product_sku,
                        prospect_id, owner_approval_id, pricing_version,
                        status, payload_json, artifact_json, defect_mode,
                        submitted_at, updated_at, expected_fulfillment_days
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'accepted', ?, NULL, NULL, ?, ?, ?)
                    """,
                    (
                        order_id,
                        idempotency_key,
                        product.product_id,
                        contract.product_sku,
                        str(payload["prospect_id"]),
                        str(payload["owner_approval_id"]),
                        str(payload["pricing_version"]),
                        json.dumps(payload, sort_keys=True),
                        ts_iso,
                        ts_iso,
                        contract.expected_fulfillment_days,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM factory_orders WHERE order_id = ?",
                    (order_id,),
                ).fetchone()
                conn.execute("COMMIT")
                return self._row_to_order(row)
            except sqlite3.IntegrityError as exc:
                conn.execute("ROLLBACK")
                raise DuplicateFactoryOrderError(
                    f"Duplicate Factory order rejected for idempotency_key '{idempotency_key}'"
                ) from exc
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def inject_defect(self, order_id: str, defect_mode: str = "missing_checklist_sections") -> None:
        """Configure a simulated order to emit an incomplete artifact for verifier QA tests."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE factory_orders SET defect_mode = ? WHERE order_id = ?",
                (defect_mode, order_id),
            )

    def _build_artifact(self, row: sqlite3.Row) -> dict[str, Any]:
        defect = row["defect_mode"]
        base: dict[str, Any] = {
            "contract_version": "v1",
            "order_id": row["order_id"],
            "product_id": row["product_id"],
            "product_sku": row["product_sku"],
            "owner_approval_id": row["owner_approval_id"],
            "pricing_version": row["pricing_version"],
        }
        if defect == "missing_checklist_sections":
            base["sections_completed"] = ["schema_strictness"]
            base["findings_summary"] = "Incomplete draft missing idempotency and trust-boundary checks."
            base["checklist_passed"] = False
            return base

        base["sections_completed"] = [
            "schema_strictness",
            "idempotency_and_crash_recovery",
            "trust_boundaries_and_policy_tiers",
            "prioritized_p0_p2_findings",
        ]
        base["findings_summary"] = (
            f"Completed {row['product_sku']} verification report matching checklist criteria."
        )
        base["checklist_passed"] = True
        return base

    def order_status(self, order_id: str, *, now: datetime | None = None) -> FactoryOrder:
        """Advance and return deterministic Factory contract v1 order status at `now`."""
        current = now if now is not None else datetime.now(tz=UTC)
        if current.tzinfo is None:
            current = current.replace(tzinfo=UTC)

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM factory_orders WHERE order_id = ?",
                    (order_id,),
                ).fetchone()
                if row is None:
                    raise FactoryContractError(f"Unknown Factory order_id '{order_id}'")

                submitted_at = datetime.fromisoformat(row["submitted_at"])
                elapsed_hours = (current - submitted_at).total_seconds() / 3600.0
                target_hours = int(row["expected_fulfillment_days"]) * 24

                if elapsed_hours >= target_hours:
                    new_status = "delivered"
                    artifact = self._build_artifact(row)
                elif elapsed_hours >= 12.0:
                    new_status = "in_progress"
                    artifact = None
                else:
                    new_status = "accepted"
                    artifact = None

                if new_status != row["status"] or (
                    artifact is not None and row["artifact_json"] is None
                ):
                    conn.execute(
                        """
                        UPDATE factory_orders
                        SET status = ?, artifact_json = ?, updated_at = ?
                        WHERE order_id = ?
                        """,
                        (
                            new_status,
                            json.dumps(artifact, sort_keys=True) if artifact is not None else None,
                            _to_iso(current),
                            order_id,
                        ),
                    )
                    row = conn.execute(
                        "SELECT * FROM factory_orders WHERE order_id = ?",
                        (order_id,),
                    ).fetchone()
                conn.execute("COMMIT")
                return self._row_to_order(row)
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def list_orders(self) -> list[FactoryOrder]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM factory_orders ORDER BY order_seq ASC").fetchall()
        return [self._row_to_order(row) for row in rows]
