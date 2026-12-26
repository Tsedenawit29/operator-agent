"""Lightweight Streamable HTTP MCP JSON-RPC 2.0 client built on httpx."""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import httpx

MCP_PROTOCOL_VERSION = "2025-03-26"
TRANSIENT_HTTP_CODES = frozenset({408, 429, 500, 502, 503, 504})


class MCPHTTPError(RuntimeError):
    """Raised when an MCP Streamable HTTP request fails."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _is_transient_error(exc: Exception) -> bool:
    if isinstance(exc, MCPHTTPError) and exc.status_code in TRANSIENT_HTTP_CODES:
        return True
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return True
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "502",
            "503",
            "504",
            "bad gateway",
            "service unavailable",
            "gateway timeout",
            "timed out",
            "connection reset",
            "eof",
            "57p03",
            "08003",
        )
    )


def parse_mcp_tool_result(result: Any) -> Any:
    """Extract structured JSON content from an MCP `tools/call` result envelope."""
    if not isinstance(result, dict):
        return result
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    content = result.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str) and text.strip():
                    try:
                        return json.loads(text)
                    except json.JSONDecodeError:
                        return text
    return result


def unwrap_world_envelope(tool_name: str, parsed: Any) -> Any:
    """Unwrap Sim Hours `{ok, data, error}` and inner `{status, response}` tool envelopes."""
    current = parsed
    for _ in range(3):
        if not isinstance(current, dict):
            return current
        if current.get("ok") is False or current.get("status") == "error":
            raise MCPHTTPError(
                f"World tool '{tool_name}' rejected: {json.dumps(current, default=str)[:400]}"
            )
        if "ok" in current and "data" in current and current["data"] is not None:
            current = current["data"]
            continue
        if (
            "response" in current
            and current["response"] is not None
            and ("status" in current or "tool" in current or "replayed" in current)
        ):
            current = current["response"]
            continue
        if current.get("error") and current.get("ok") is not True:
            raise MCPHTTPError(
                f"World tool '{tool_name}' error: {json.dumps(current, default=str)[:400]}"
            )
        break
    return current


def _parse_json_or_sse(response: httpx.Response) -> dict[str, Any]:
    content_type = (response.headers.get("content-type") or "").lower()
    raw_text = response.text.strip()
    if not raw_text:
        return {}
    if "text/event-stream" in content_type or raw_text.startswith(("event:", "data:")):
        last_json: dict[str, Any] = {}
        for line in raw_text.splitlines():
            stripped = line.strip()
            if stripped.startswith("data:"):
                data_part = stripped[5:].strip()
                if not data_part or data_part == "[DONE]":
                    continue
                try:
                    parsed = json.loads(data_part)
                    if isinstance(parsed, dict):
                        last_json = parsed
                except json.JSONDecodeError:
                    continue
        return last_json
    parsed = response.json()
    return parsed if isinstance(parsed, dict) else {"result": parsed}


class StreamableHTTPMCPClient:
    """Stateless/session-aware Streamable HTTP MCP client with transient retry."""

    def __init__(
        self,
        url: str,
        *,
        bearer_token: str | None = None,
        extra_headers: dict[str, str] | None = None,
        client_name: str = "verified-operator-agent",
        client_version: str = "1.0.0",
        timeout_s: float = 30.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.url = url.strip()
        self._headers: dict[str, str] = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if extra_headers:
            self._headers.update(extra_headers)
        if bearer_token and "Authorization" not in self._headers:
            self._headers["Authorization"] = f"Bearer {bearer_token.strip()}"
        self.client_name = client_name
        self.client_version = client_version
        self.timeout_s = timeout_s
        self._client = http_client or httpx.Client(timeout=timeout_s)
        self._owns_client = http_client is None
        self._lock = threading.Lock()
        self._next_id = 0
        self._session_id: str | None = None
        self._initialized = False
        self._tools_cache: list[dict[str, Any]] | None = None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _next_rpc_id(self) -> int:
        with self._lock:
            self._next_id += 1
            return self._next_id

    def _build_headers(self, include_protocol: bool) -> dict[str, str]:
        headers = dict(self._headers)
        if include_protocol:
            headers["MCP-Protocol-Version"] = MCP_PROTOCOL_VERSION
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        is_notification: bool = False,
        timeout_s: float | None = None,
    ) -> Any:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not is_notification:
            payload["id"] = self._next_rpc_id()
        if params is not None:
            payload["params"] = params

        response = self._client.post(
            self.url,
            headers=self._build_headers(include_protocol=(method != "initialize")),
            json=payload,
            timeout=timeout_s or self.timeout_s,
        )
        session_hdr = response.headers.get("mcp-session-id") or response.headers.get(
            "Mcp-Session-Id"
        )
        if session_hdr:
            self._session_id = session_hdr

        if response.status_code == 202 and is_notification:
            return None
        if response.status_code >= 400:
            raise MCPHTTPError(
                f"MCP HTTP {response.status_code} on {method}: {response.text[:300]}",
                status_code=response.status_code,
            )

        if is_notification:
            return None

        envelope = _parse_json_or_sse(response)
        if "error" in envelope and envelope["error"] is not None:
            err = envelope["error"]
            raise MCPHTTPError(f"MCP JSON-RPC error on {method}: {json.dumps(err)[:300]}")
        return envelope.get("result")

    def initialize(self) -> dict[str, Any]:
        """Perform MCP initialize + notifications/initialized handshake."""
        result = self._rpc(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": self.client_name, "version": self.client_version},
            },
        )
        try:
            self._rpc("notifications/initialized", is_notification=True)
        except MCPHTTPError:
            pass
        self._initialized = True
        return result if isinstance(result, dict) else {}

    def ensure_initialized(self) -> None:
        if not self._initialized:
            self.initialize()

    def list_tools(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        """List MCP tools and cache their schemas."""
        if self._tools_cache is not None and not force_refresh:
            return list(self._tools_cache)
        self.ensure_initialized()
        result = self._rpc("tools/list", {})
        tools = result.get("tools", []) if isinstance(result, dict) else []
        self._tools_cache = [t for t in tools if isinstance(t, dict)]
        return list(self._tools_cache)

    def tool_schemas_by_name(self) -> dict[str, dict[str, Any]]:
        """Return `{tool_name: inputSchema}` map from cached `tools/list`."""
        return {
            str(tool["name"]): dict(tool.get("inputSchema") or {})
            for tool in self.list_tools()
            if "name" in tool
        }

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
        max_retries: int = 1,
    ) -> Any:
        """Call an MCP tool with bounded exponential backoff on transient failures."""
        self.ensure_initialized()
        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                raw = self._rpc(
                    "tools/call",
                    {"name": name, "arguments": dict(arguments or {})},
                    timeout_s=timeout_s,
                )
                return parse_mcp_tool_result(raw)
            except Exception as exc:
                last_exc = exc
                if attempt >= max_retries or not _is_transient_error(exc):
                    if isinstance(exc, MCPHTTPError):
                        raise
                    raise MCPHTTPError(f"MCP tool '{name}' transport error: {exc}") from exc
                if "session" in str(exc).lower():
                    with self._lock:
                        self._session_id = None
                        self._initialized = False
                    self.ensure_initialized()
                time.sleep(min(2.0, 0.35 * (2**attempt)))
        raise MCPHTTPError(f"MCP tool '{name}' failed after retries: {last_exc}") from last_exc
