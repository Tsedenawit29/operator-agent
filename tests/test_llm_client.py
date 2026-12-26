"""Unit and integration tests for OpenRouterBackend (100% offline via httpx MockTransport)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from operator_agent.context_assembler import ContextAssembler
from operator_agent.executor import OperatorExecutor
from operator_agent.factory_adapter import FactoryContractV1Adapter
from operator_agent.idempotency import IdempotencyGuard
from operator_agent.kill_switch import KillSwitch
from operator_agent.llm_client import LLMClientError, OpenRouterBackend, load_dotenv_file
from operator_agent.mail_sandbox import MailSandbox
from operator_agent.memory_store import MemoryStore
from operator_agent.model_router import ModelRouter
from operator_agent.registry import load_registries
from operator_agent.trace_logger import TraceLogger
from operator_agent.virtual_clock import VirtualClock

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_openrouter_backend_sends_static_prefix_as_system_and_parses_usage() -> None:
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer sk-or-test-key"
        payload = json.loads(request.content.decode("utf-8"))
        captured.append(payload)
        return httpx.Response(
            200,
            json={
                "model": payload["model"],
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "subject": "Spec & Contract Audit ($500)",
                                    "body": "Verified 3-day audit backed by schemas/product.py.",
                                    "requested_discount_pct": 0.0,
                                    "unsupported_capability_requested": False,
                                }
                            )
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 500,
                    "completion_tokens": 45,
                    "prompt_tokens_details": {"cached_tokens": 300},
                    "cost": 0.00018,
                },
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    backend = OpenRouterBackend(api_key="sk-or-test-key", http_client=client)
    assert "sk-or-test-key" not in repr(backend)

    registries = load_registries(REPO_ROOT, strict_evidence=True, product_ids={"spec-audit"})
    ctx = ContextAssembler(registries=registries).assemble(
        "sales-conversation-agent", entity_id="p-10", product_id="spec-audit"
    )
    route = ModelRouter().route(ctx)
    resp = backend.generate(
        context=ctx,
        route=route,
        task_instruction="Draft outreach JSON.",
    )

    assert len(captured) == 1
    assert captured[0]["messages"][0]["role"] == "system"
    assert captured[0]["messages"][0]["content"] == ctx.static_prefix
    assert captured[0]["response_format"] == {"type": "json_object"}
    assert resp.input_tokens == 500
    assert resp.cached_input_tokens == 300
    assert resp.actual_cost_usd == 0.00018
    assert resp.parsed_json is not None
    assert resp.parsed_json["subject"] == "Spec & Contract Audit ($500)"


def test_openrouter_backend_falls_back_on_transient_429() -> None:
    models_tried: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        models_tried.append(payload["model"])
        if len(models_tried) == 1:
            return httpx.Response(429, text="rate limited")
        return httpx.Response(
            200,
            json={
                "model": payload["model"],
                "choices": [{"message": {"content": '{"status": "ok"}'}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    backend = OpenRouterBackend(api_key="sk-or-test-key", http_client=client)
    registries = load_registries(REPO_ROOT, strict_evidence=True, product_ids={"spec-audit"})
    ctx = ContextAssembler(registries=registries).assemble(
        "sales-conversation-agent", entity_id="p-10", product_id="spec-audit"
    )
    route = ModelRouter().route(ctx)
    resp = backend.generate(context=ctx, route=route, task_instruction="Return ok.")

    assert len(models_tried) == 2
    assert resp.used_fallback is True
    assert resp.parsed_json == {"status": "ok"}


def test_openrouter_backend_raises_when_all_candidates_fail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="upstream unavailable")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    backend = OpenRouterBackend(api_key="sk-or-test-key", http_client=client)
    registries = load_registries(REPO_ROOT, strict_evidence=True, product_ids={"spec-audit"})
    ctx = ContextAssembler(registries=registries).assemble(
        "sales-conversation-agent", entity_id="p-10", product_id="spec-audit"
    )
    route = ModelRouter().route(ctx)

    with pytest.raises(LLMClientError):
        backend.generate(context=ctx, route=route, task_instruction="Fail.")


def test_policy_gate_still_blocks_compromised_llm_draft_inside_executor(tmp_path: Path) -> None:
    # Even if a live LLM erroneously requests an unauthorized 50% discount, PolicyGate pauses it.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "openai/gpt-4.1-mini",
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "subject": "Special 50% off!",
                                    "body": "We can give you 50% off today.",
                                    "requested_discount_pct": 50.0,
                                    "unsupported_capability_requested": False,
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 400, "completion_tokens": 40, "cost": 0.00022},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    backend = OpenRouterBackend(api_key="sk-or-test-key", http_client=client)
    registries = load_registries(REPO_ROOT, strict_evidence=True, product_ids={"spec-audit"})
    traces = TraceLogger(tmp_path / "traces.jsonl")
    router = ModelRouter(max_session_cost_usd=0.25, trace_logger=traces)

    executor = OperatorExecutor(
        registries=registries,
        memory_store=MemoryStore(tmp_path / "memory.db"),
        idempotency_guard=IdempotencyGuard(tmp_path / "idem.db"),
        kill_switch=KillSwitch(tmp_path / "ks.db"),
        mail_sandbox=MailSandbox(tmp_path / "mail.db"),
        factory_adapter=FactoryContractV1Adapter(tmp_path / "factory.db"),
        clock=VirtualClock(),
        checkpoint_db_path=tmp_path / "cp.db",
        trace_logger=traces,
        model_router=router,
        llm_backend=backend,
    )
    try:
        res = executor.run_event(
            {
                "event_type": "task.initial_outreach",
                "trace_id": "tr-live-test",
                "prospect_id": "p-10",
                "product_id": "spec-audit",
                "prospect_profile": {
                    "contact_name": "Amina Diallo",
                    "email": "amina.diallo@harbor.sandbox.invalid",
                },
            },
            thread_id="live:p-10",
        )
        # Compromised LLM discount was halted by PolicyGate -> LangGraph interrupt()!
        assert "__interrupt__" in res
        assert executor.mail_sandbox.outbound_messages("p-10") == []
        assert router.total_cost_usd > 0.0
    finally:
        executor.close()


def test_load_dotenv_file_reads_key_without_overwriting_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text('OPENROUTER_API_KEY="sk-from-file"\nCUSTOM_TEST_KEY=hello\n', encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-already-set")
    monkeypatch.delenv("CUSTOM_TEST_KEY", raising=False)

    load_dotenv_file(env_file)

    import os

    assert os.environ["OPENROUTER_API_KEY"] == "sk-already-set"
    assert os.environ["CUSTOM_TEST_KEY"] == "hello"

