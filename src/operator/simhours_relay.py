"""Sim Hours Relay transport worker connecting `verified-operator-agent` (`operator@1.0.0`)."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import httpx
from operator_agent.llm_client import load_dotenv_file
from operator_agent.market_week_runtime import MarketWeekRuntime, create_default_runtime
from operator_agent.mcp_http import MCPHTTPError, StreamableHTTPMCPClient

MAX_REPLY_BYTES = 60 * 1024  # Safely under Sim Hours' 64 KiB cap


def _log(event: str, **data: Any) -> None:
    record = {"ts": datetime.now(tz=UTC).isoformat(), "event": event, **data}
    sys.stderr.write(json.dumps(record, default=str) + "\n")
    sys.stderr.flush()


def _redact_item_for_log(item: dict[str, Any]) -> dict[str, Any]:
    """Return a log-safe copy of an incoming relay item with tokens and secrets scrubbed."""
    safe: dict[str, Any] = {}
    for key, val in item.items():
        kl = key.lower()
        if any(tok in kl for tok in ("token", "secret", "authorization", "password", "api_key")) or kl == "headers":
            safe[key] = "***redacted***"
        elif isinstance(val, dict):
            safe[key] = _redact_item_for_log(val)
        else:
            safe[key] = val
    return safe


def truncate_reply_payload(payload: Any, max_bytes: int = MAX_REPLY_BYTES) -> Any:
    """Keep reply payload strictly under 64 KiB."""
    encoded = json.dumps(payload, default=str).encode("utf-8")
    if len(encoded) < max_bytes:
        return payload
    preview = encoded[: max(256, max_bytes - 512)].decode("utf-8", errors="ignore")
    return {"truncated": True, "original_bytes": len(encoded), "preview": preview}


def extract_inbox_item(raw: Any) -> dict[str, Any] | None:
    """Normalize `endpoint_inbox_next` payload into a single item dict or None if empty."""
    if not isinstance(raw, dict):
        return None
    if raw.get("empty") is True:
        return None
    candidate = raw.get("item") if "item" in raw else raw.get("message", raw)
    if not isinstance(candidate, dict):
        return None
    message_id = candidate.get("message_id") or candidate.get("id") or candidate.get("messageId")
    kind = candidate.get("kind")
    if not message_id or not kind:
        return None
    normalized = dict(candidate)
    normalized["message_id"] = str(message_id)
    normalized["kind"] = str(kind)
    return normalized


def build_reply_args(
    reply_schema: dict[str, Any] | None,
    *,
    message_id: str,
    ok: bool,
    output: Any = None,
    error_code: str = "tool_error",
    error_message: str | None = None,
) -> dict[str, Any]:
    """Build `endpoint_reply` arguments dynamically matching the server's `inputSchema`."""
    props = reply_schema.get("properties", {}) if isinstance(reply_schema, dict) else {}
    id_key = next((k for k in ("message_id", "messageId", "id") if k in props), "message_id")
    args: dict[str, Any] = {id_key: message_id}

    if "ok" in props:
        args["ok"] = ok
    elif "success" in props:
        args["success"] = ok

    output_key = next(
        (k for k in ("output", "result", "body", "payload", "data", "response") if k in props),
        "output",
    )
    error_key = next((k for k in ("error", "err", "error_message") if k in props), "error")

    if ok:
        args[output_key] = truncate_reply_payload(output if output is not None else {})
    else:
        err_obj = {"code": error_code, "message": (error_message or "Tool error")[:500]}
        args[error_key] = err_obj
    return args


class SimHoursRelayWorker:
    """Long-polling Relay worker dispatching `operator@1.0.0` items to MarketWeekRuntime."""

    def __init__(
        self,
        *,
        relay_url: str,
        relay_key: str,
        runtime: MarketWeekRuntime,
        wait_s: int = 20,
        inbox_client: StreamableHTTPMCPClient | None = None,
        reply_client: StreamableHTTPMCPClient | None = None,
    ) -> None:
        self.relay_url = relay_url.strip()
        self.relay_key = relay_key.strip()
        self.runtime = runtime
        self.wait_s = max(1, min(25, wait_s))
        self._inbox = inbox_client or StreamableHTTPMCPClient(
            self.relay_url,
            bearer_token=self.relay_key,
            client_name="verified-operator-agent-inbox",
            timeout_s=float(self.wait_s + 15),
        )
        self._reply = reply_client or StreamableHTTPMCPClient(
            self.relay_url,
            bearer_token=self.relay_key,
            client_name="verified-operator-agent-reply",
            timeout_s=15.0,
        )
        self._reply_schema: dict[str, Any] | None = None
        self._reply_lock = threading.Lock()
        self._seen_replies: dict[str, Any] = {}
        self._seen_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="relay-dispatch")

    def connect(self) -> dict[str, dict[str, Any]]:
        """Initialize inbox & reply sessions and discover exact Relay tool schemas."""
        self._inbox.initialize()
        self._reply.initialize()
        schemas = self._inbox.tool_schemas_by_name()
        self._reply_schema = schemas.get("endpoint_reply")
        _log("relay.connected", relay_url=self.relay_url, relay_tools=sorted(schemas))
        return schemas

    def close(self) -> None:
        self._stop_event.set()
        self._executor.shutdown(wait=False, cancel_futures=False)
        self._inbox.close()
        self._reply.close()

    def _safe_reply_tool(self, tool_name: str, args: dict[str, Any]) -> Any:
        with self._reply_lock:
            return self._reply.call_tool(tool_name, args, timeout_s=10.0, max_retries=1)

    def dispatch_item(self, item: dict[str, Any]) -> Any:
        """Dispatch a normalized Relay inbox item (`health`, `call`, `webhook`, `probe`)."""
        kind = item["kind"]
        tool = str(item.get("tool") or item.get("method") or item.get("name") or "")
        raw_args = (
            item.get("args")
            if isinstance(item.get("args"), dict)
            else (
                item.get("arguments")
                if isinstance(item.get("arguments"), dict)
                else (item.get("params") if isinstance(item.get("params"), dict) else {})
            )
        )
        merged_args = dict(raw_args)
        if item.get("run_id") and "run_id" not in merged_args:
            merged_args["run_id"] = item["run_id"]
        if item.get("deadline_ms") is not None:
            merged_args["_deadline_ms"] = item["deadline_ms"]

        if kind == "health" or tool in {"describe", "health", "ping"}:
            return self.runtime.describe()

        if kind == "webhook":
            webhook_args = dict(merged_args)
            if isinstance(item.get("body"), dict):
                webhook_args.setdefault("payload", item["body"])
            if item.get("webhook_id"):
                webhook_args.setdefault("event_id", item["webhook_id"])
            if item.get("type"):
                webhook_args.setdefault("event_type", item["type"])
            return self.runtime.deliver(webhook_args)

        if kind == "probe":
            return {"status": 200, "body": self.runtime.describe()}

        if tool == "start_session":
            return self.runtime.start_session(merged_args)
        if tool == "deliver":
            return self.runtime.deliver(merged_args)
        if tool == "status":
            return self.runtime.status(merged_args)
        if tool == "stop":
            return self.runtime.stop(merged_args)

        raise ValueError(f"Unsupported operator@1.0.0 tool '{tool}' (kind='{kind}')")

    def _execute_and_reply(self, item: dict[str, Any]) -> None:
        message_id = item["message_id"]
        try:
            output = self.dispatch_item(item)
            with self._seen_lock:
                self._seen_replies[message_id] = output
            reply_args = build_reply_args(
                self._reply_schema, message_id=message_id, ok=True, output=output
            )
            reply_res = self._safe_reply_tool("endpoint_reply", reply_args)
            _log(
                "relay.replied",
                message_id=message_id,
                kind=item["kind"],
                tool=item.get("tool"),
                reply_status=reply_res,
            )
        except (
            MCPHTTPError,
            httpx.HTTPError,
            RuntimeError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            OSError,
        ) as exc:
            _log("relay.dispatch_error", message_id=message_id, error=str(exc)[:300])
            reply_args = build_reply_args(
                self._reply_schema,
                message_id=message_id,
                ok=False,
                error_code="tool_error",
                error_message=str(exc),
            )
            try:
                self._safe_reply_tool("endpoint_reply", reply_args)
            except (MCPHTTPError, httpx.HTTPError, RuntimeError, OSError) as reply_exc:
                _log("relay.error_reply_failed", message_id=message_id, error=str(reply_exc)[:200])

    def process_once(self, *, async_dispatch: bool = False) -> bool:
        """Poll one item from Relay, ack it, execute it, and send the reply. Returns True if handled."""
        raw = self._inbox.call_tool(
            "endpoint_inbox_next",
            {"wait_s": self.wait_s},
            timeout_s=float(self.wait_s + 15),
            max_retries=0,
        )
        item = extract_inbox_item(raw)
        if item is None:
            return False

        message_id = item["message_id"]
        _log("relay.item_received", item=_redact_item_for_log(item))

        # Acknowledge immediately so Sim Hours does not re-offer while we work.
        try:
            self._safe_reply_tool("endpoint_inbox_ack", {"message_id": message_id})
        except (MCPHTTPError, RuntimeError, OSError) as exc:
            _log("relay.ack_warning", message_id=message_id, error=str(exc)[:200])

        with self._seen_lock:
            if message_id in self._seen_replies:
                cached_output = self._seen_replies[message_id]
                reply_args = build_reply_args(
                    self._reply_schema, message_id=message_id, ok=True, output=cached_output
                )
                self._safe_reply_tool("endpoint_reply", reply_args)
                return True

        kind = item["kind"]
        tool = str(item.get("tool") or item.get("method") or item.get("name") or "")
        is_fast_control = kind in {"health", "probe"} or tool in {
            "describe",
            "health",
            "ping",
            "status",
            "stop",
        }
        if async_dispatch and not is_fast_control:
            self._executor.submit(self._execute_and_reply, item)
        else:
            self._execute_and_reply(item)
        return True

    def run_forever(self) -> None:
        """Connect and continuously serve Sim Hours Relay items until SIGINT/SIGTERM."""
        self.connect()
        backoff = 1.0
        while not self._stop_event.is_set():
            try:
                self.process_once(async_dispatch=True)
                backoff = 1.0
            except KeyboardInterrupt:
                break
            except (
                MCPHTTPError,
                httpx.HTTPError,
                RuntimeError,
                ValueError,
                KeyError,
                TypeError,
                OSError,
            ) as exc:
                _log("relay.loop_error", error=str(exc)[:300], backoff_s=backoff)
                time.sleep(backoff)
                backoff = min(15.0, backoff * 2.0)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Sim Hours operator@1.0.0 Relay worker")
    parser.add_argument("--repo-root", default=".", help="Operator Agent repository root")
    parser.add_argument("--state-dir", default="memory/market_week", help="Per-run SQLite state dir")
    parser.add_argument("--week2-repo", default=None, help="Optional Week 2 delivery-harness path")
    parser.add_argument("--wait-s", type=int, default=20, help="Relay long-poll wait_s (1-25)")
    parser.add_argument(
        "--max-run-cost",
        type=float,
        default=0.80,
        help="Hard USD spend cap per Market Week run (default: 0.80)",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Disable live OpenRouter calls (useful for Check health / Check contract smoke checks)",
    )
    args = parser.parse_args()

    load_dotenv_file(os.path.join(args.repo_root, ".env"))
    relay_url = os.getenv("SIM_HOURS_RELAY_URL", "").strip()
    relay_key = os.getenv("SIM_HOURS_RELAY_KEY", "").strip()
    if not relay_url or not relay_key:
        raise SystemExit(
            "SIM_HOURS_RELAY_URL and SIM_HOURS_RELAY_KEY must be set in `.env` or environment."
        )

    week2 = args.week2_repo or os.getenv("WEEK2_REPO_PATH") or None
    runtime = create_default_runtime(
        args.repo_root,
        state_dir=args.state_dir,
        week2_repo_root=week2,
        use_live_llm=not args.offline,
        max_run_cost_usd=args.max_run_cost,
    )
    worker = SimHoursRelayWorker(
        relay_url=relay_url,
        relay_key=relay_key,
        runtime=runtime,
        wait_s=args.wait_s,
    )

    def _handle_sig(signum: int, _frame: Any) -> None:
        _log("relay.signal_shutdown", signal=signum)
        worker.close()

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    try:
        worker.run_forever()
    finally:
        worker.close()


if __name__ == "__main__":
    main()
