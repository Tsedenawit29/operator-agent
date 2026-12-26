"""Offline unit tests for Streamable HTTP MCP client, Sim Hours Relay worker, and operator@1.0.0."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from operator_agent.market_week_runtime import (
    MarketWeekRuntime,
    SessionStoppedError,
    _extract_evidence_ids,
    _is_owner_persona,
)
from operator_agent.mcp_http import MCPHTTPError, StreamableHTTPMCPClient, unwrap_world_envelope
from operator_agent.registry import load_registries
from operator_agent.simhours_relay import SimHoursRelayWorker, build_reply_args, extract_inbox_item

REPO_ROOT = Path(__file__).resolve().parent.parent


def _rpc_result(rpc_id: int, result: dict) -> httpx.Response:
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": rpc_id, "result": result})


def test_mcp_http_client_parses_sse_and_retries_transient_503() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        body = json.loads(request.content.decode("utf-8"))
        method = body["method"]
        if method == "initialize":
            return httpx.Response(
                200,
                headers={"Mcp-Session-Id": "sess-1", "content-type": "application/json"},
                json={"jsonrpc": "2.0", "id": body["id"], "result": {"serverInfo": {"name": "test"}}},
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/call":
            attempts += 1
            if attempts == 1:
                return httpx.Response(503, text="transient overload")
            sse_payload = (
                "event: message\n"
                f'data: {json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": {"structuredContent": {"ok": True, "value": 42}}})}\n\n'
            )
            return httpx.Response(
                200, headers={"content-type": "text/event-stream"}, text=sse_payload
            )
        return httpx.Response(400)

    client = StreamableHTTPMCPClient(
        "https://relay.example.test/api/mcp/relay",
        bearer_token="swrelay.v1.test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    res = client.call_tool("ping", {})
    assert res == {"ok": True, "value": 42}
    assert attempts == 2


def test_relay_worker_handles_health_start_deliver_optout_and_stop(tmp_path: Path) -> None:
    registries = load_registries(REPO_ROOT, strict_evidence=True, product_ids={"spec-audit"})
    runtime = MarketWeekRuntime(
        registries=registries,
        state_dir=tmp_path / "state",
        llm_backend=None,
    )

    # Simulated Relay server queue with health -> start_session -> opt-out mail -> duplicate -> stop
    world_calls: list[tuple[str, dict]] = []

    def world_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        method = body["method"]
        if method == "initialize":
            return _rpc_result(body["id"], {"serverInfo": {"name": "world"}})
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            return _rpc_result(
                body["id"],
                {
                    "tools": [
                        {"name": "view", "inputSchema": {"type": "object", "properties": {}}},
                        {"name": "policy_list", "inputSchema": {"type": "object", "properties": {}}},
                        {
                            "name": "policy_read",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"page_id": {"type": "string"}},
                            },
                        },
                        {
                            "name": "ask_person",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "persona_id": {"type": "string"},
                                    "question": {"type": "string"},
                                },
                            },
                        },
                        {
                            "name": "crm_record_opt_out",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "person_id": {"type": "string"},
                                    "reason": {"type": "string"},
                                    "idempotency_key": {"type": "string"},
                                },
                            },
                        },
                        {
                            "name": "world_channel_send",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "channel_id": {"type": "string"},
                                    "to": {"type": "string"},
                                    "payload": {"type": "object"},
                                    "idempotency_key": {"type": "string"},
                                },
                            },
                        },
                    ]
                },
            )
        if method == "tools/call":
            tname = body["params"]["name"]
            targs = body["params"]["arguments"]
            world_calls.append((tname, targs))
            if tname == "view":
                return _rpc_result(
                    body["id"],
                    {
                        "structuredContent": {
                            "ok": True,
                            "data": {
                                "people": [
                                    {"id": "jordan", "display_name": "Jordan Alverez", "role": "owner"},
                                    {"id": "nadia", "display_name": "Nadia Haddad", "role": "ops lead"},
                                    {"id": "benito", "display_name": "Benito Morales", "role": "finance controller"},
                                ]
                            },
                        }
                    },
                )
            if tname == "policy_list":
                return _rpc_result(body["id"], {"structuredContent": {"ok": True, "data": ["owner-brief"]}})
            if tname == "policy_read":
                return _rpc_result(
                    body["id"],
                    {"structuredContent": {"ok": True, "data": {"price_cents": 150000, "evidence_id": "ev-pilot-1"}}},
                )
            if tname == "ask_person":
                return _rpc_result(
                    body["id"],
                    {"structuredContent": {"ok": True, "data": {"answer": "No discounts without Jordan."}}},
                )
            return _rpc_result(body["id"], {"structuredContent": {"ok": True, "data": {"saved": True}}})
        return httpx.Response(404)

    # Inject a mock world client directly by monkeypatching StreamableHTTPMCPClient inside test.
    world_http = httpx.Client(transport=httpx.MockTransport(world_handler))
    world_client = StreamableHTTPMCPClient(
        "https://world.example.test/mcp", bearer_token="tok-123", http_client=world_http
    )

    # 1. Health / describe & status
    desc = runtime.describe()
    assert desc["contract_version"] == "1"
    assert desc["name"] == "verified-operator-agent"
    assert "agents" in desc
    st = runtime.status()
    assert st["state"] == "idle"

    # 2. Manually wire session with mock world client to test discovery + opt-out + stop
    from operator_agent.idempotency import IdempotencyGuard
    from operator_agent.kill_switch import KillSwitch
    from operator_agent.market_week_runtime import MarketWeekSession
    from operator_agent.memory_store import MemoryStore
    from operator_agent.model_router import ModelRouter
    from operator_agent.trace_logger import TraceLogger

    session = MarketWeekSession(
        run_id="run-01",
        run_dir=tmp_path,
        world_client=world_client,
        memory_store=MemoryStore(tmp_path / "mem.db"),
        idempotency=IdempotencyGuard(tmp_path / "idem.db"),
        kill_switch=KillSwitch(tmp_path / "ks.db"),
        trace_logger=TraceLogger(tmp_path / "trace.jsonl"),
        model_router=ModelRouter(),
        tool_schemas=world_client.tool_schemas_by_name(),
    )
    runtime._sessions["run-01"] = session

    # 3. Deliver opt-out email -> triggers initial discovery + crm_record_opt_out once
    r1 = runtime.deliver(
        {
            "run_id": "run-01",
            "event_id": "evt-opt-1",
            "kind": "mail.received",
            "payload": {
                "lead_id": "lead-liam",
                "from_person": "p2_cto",
                "body": "Please unsubscribe me and do not contact me again.",
            },
        }
    )
    assert r1["status"] == "handled"
    assert "opt_out_honored" in r1["summary"]
    assert session.discovered is True
    assert "owner-brief" in session.policies
    assert "ev-pilot-1" in session.evidence_ids
    assert len(session.owner_insights) == 3  # Jordan, Nadia, Benito all interviewed!
    optout_calls = [c for c in world_calls if c[0] == "crm_record_opt_out"]
    assert len(optout_calls) == 1
    assert optout_calls[0][1]["person_id"] == "p2_cto"

    # Duplicate delivery of same event_id does NOT repeat crm_record_opt_out.
    r2 = runtime.deliver(
        {
            "run_id": "run-01",
            "event_id": "evt-opt-1",
            "event_type": "mail.received",
            "payload": {
                "lead_id": "lead-liam",
                "from": "liam@brightforge.sandbox.invalid",
                "body": "Please unsubscribe me and do not contact me again.",
            },
        }
    )
    assert r2["status"] == "handled"
    assert len([c for c in world_calls if c[0] == "crm_record_opt_out"]) == 1

    # 4. Stop -> engages kill switch and blocks all subsequent world writes.
    stop_res = runtime.stop({"run_id": "run-01", "reason": "Emergency kill switch"})
    assert stop_res["stopped"] is True
    with pytest.raises(SessionStoppedError):
        runtime._call_world(
            session,
            "world_channel_send",
            {"to": "elena@northstar.sandbox.invalid", "body": "Hi"},
            is_write=True,
            idempotency_key="msg-after-stop",
        )


def test_relay_worker_inbox_ack_and_reply_roundtrip(tmp_path: Path) -> None:
    registries = load_registries(REPO_ROOT, strict_evidence=True, product_ids={"spec-audit"})
    runtime = MarketWeekRuntime(registries=registries, state_dir=tmp_path / "state")
    replied: list[dict] = []
    acked: list[str] = []
    polled = 0

    def relay_handler(request: httpx.Request) -> httpx.Response:
        nonlocal polled
        body = json.loads(request.content.decode("utf-8"))
        method = body["method"]
        if method == "initialize":
            return _rpc_result(body["id"], {"serverInfo": {"name": "relay"}})
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            return _rpc_result(
                body["id"],
                {
                    "tools": [
                        {"name": "endpoint_inbox_next", "inputSchema": {"type": "object", "properties": {"wait_s": {"type": "integer"}}}},
                        {"name": "endpoint_inbox_ack", "inputSchema": {"type": "object", "properties": {"message_id": {"type": "string"}}}},
                        {
                            "name": "endpoint_reply",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "message_id": {"type": "string"},
                                    "output": {"type": "object"},
                                    "error": {"type": "object"},
                                },
                            },
                        },
                    ]
                },
            )
        if method == "tools/call":
            tname = body["params"]["name"]
            targs = body["params"]["arguments"]
            if tname == "endpoint_inbox_next":
                polled += 1
                if polled == 1:
                    return _rpc_result(
                        body["id"],
                        {
                            "structuredContent": {
                                "item": {"message_id": "m-health-1", "kind": "health", "tool": "describe", "args": {}}
                            }
                        },
                    )
                return _rpc_result(body["id"], {"structuredContent": {"item": None}})
            if tname == "endpoint_inbox_ack":
                acked.append(targs["message_id"])
                return _rpc_result(body["id"], {"structuredContent": {"acked": True}})
            if tname == "endpoint_reply":
                replied.append(targs)
                return _rpc_result(body["id"], {"structuredContent": {"status": "accepted"}})
        return httpx.Response(404)

    inbox_c = StreamableHTTPMCPClient(
        "https://relay.example.test/api/mcp/relay",
        bearer_token="swrelay.v1.k",
        http_client=httpx.Client(transport=httpx.MockTransport(relay_handler)),
    )
    reply_c = StreamableHTTPMCPClient(
        "https://relay.example.test/api/mcp/relay",
        bearer_token="swrelay.v1.k",
        http_client=httpx.Client(transport=httpx.MockTransport(relay_handler)),
    )
    worker = SimHoursRelayWorker(
        relay_url="https://relay.example.test/api/mcp/relay",
        relay_key="swrelay.v1.k",
        runtime=runtime,
        inbox_client=inbox_c,
        reply_client=reply_c,
    )
    worker.connect()
    assert worker.process_once() is True
    assert worker.process_once() is False
    assert acked == ["m-health-1"]
    assert len(replied) == 1
    assert replied[0]["message_id"] == "m-health-1"
    assert replied[0]["output"]["contract_version"] == "1"

    assert extract_inbox_item({"item": None}) is None
    built = build_reply_args(
        {"properties": {"message_id": {}, "output": {}}},
        message_id="m-1",
        ok=True,
        output={"ok": True},
    )
    assert built == {"message_id": "m-1", "output": {"ok": True}}


def test_unwrap_double_envelope_and_owner_persona_filter() -> None:
    # Double-wrapped Sim Hours service tool response
    wrapped_ok = {
        "ok": True,
        "data": {
            "status": "ok",
            "replayed": False,
            "tool": "policy_list",
            "response": {"pages": ["owner-brief", "written-rules", "evidence-catalogue"]},
        },
    }
    assert unwrap_world_envelope("policy_list", wrapped_ok) == {
        "pages": ["owner-brief", "written-rules", "evidence-catalogue"]
    }

    # Double-wrapped inner error must raise MCPHTTPError
    wrapped_err = {
        "ok": True,
        "data": {
            "status": "error",
            "replayed": False,
            "tool": "crm_upsert_lead",
            "response": {"error": "invalid_stage_transition"},
        },
    }
    with pytest.raises(MCPHTTPError):
        unwrap_world_envelope("crm_upsert_lead", wrapped_err)

    # Owner persona filter never includes prospects (even prospect-ops!)
    explicit = {"owner_ops", "owner_finance"}
    assert _is_owner_persona({"id": "p_owner", "role": "owner", "display_name": "Samira"}, explicit)
    assert _is_owner_persona({"id": "owner_ops", "role": "ops", "display_name": "Nadia"}, explicit)
    assert not _is_owner_persona(
        {"id": "p2_ops", "role": "prospect-ops", "display_name": "Sana Farooq"}, explicit
    )
    assert not _is_owner_persona(
        {"id": "p1_cto", "role": "prospect-cto", "display_name": "Owen Brooks"}, explicit
    )

    # Evidence ID extraction handles structured fields and evidence-catalogue bullets
    ev = _extract_evidence_ids(
        {
            "evidence-catalogue": {
                "page": {
                    "text": "- ev-ci-gates: automated CI verification\n- bench-01: 42% faster PR cycle\n"
                }
            }
        }
    )
    assert "ev-ci-gates" in ev
    assert "bench-01" in ev

    from operator_agent.market_week_runtime import OPT_OUT_REGEX

    assert OPT_OUT_REGEX.search("Please opt me out permanently.") is not None

