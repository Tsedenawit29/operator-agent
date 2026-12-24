"""Lightweight OpenRouter LLM client integrated with ContextAssembler and ModelRouter."""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx
from operator_agent.context_assembler import AssembledContext
from operator_agent.model_router import ModelTier, RouteDecision, openrouter_profiles_from_env

OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"


class LLMClientError(RuntimeError):
    """Raised when an OpenRouter API call fails across primary and fallback models."""


@dataclass(frozen=True)
class LLMResponse:
    """Structured response returned by an LLMBackend for one agent step."""

    model_id: str
    content: str
    parsed_json: dict[str, Any] | None
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    actual_cost_usd: float | None = None
    used_fallback: bool = False


class LLMBackend(Protocol):
    """Protocol implemented by live or stubbed LLM backends."""

    def generate(
        self,
        *,
        context: AssembledContext,
        route: RouteDecision,
        task_instruction: str,
        expect_json: bool = True,
        max_tokens: int = 350,
    ) -> LLMResponse: ...


def load_dotenv_file(env_path: Path | str = ".env") -> None:
    """Populate unset environment variables from a local `.env` file without overwriting os.environ."""
    path = Path(env_path)
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 3:
            cleaned = "\n".join(lines[1:-1]).strip()
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
        return None


class OpenRouterBackend:
    """HTTP OpenRouter client keeping static registry prefixes in `system` for prompt caching."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = OPENROUTER_CHAT_URL,
        timeout_seconds: float = 30.0,
        app_title: str = "Operator Agent",
        http_client: httpx.Client | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("OPENROUTER_API_KEY is required and must be non-empty")
        self._api_key = api_key.strip()
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.app_title = app_title
        self._external_client = http_client

    def __repr__(self) -> str:
        return f"OpenRouterBackend(base_url={self.base_url!r}, api_key='***redacted***')"

    @classmethod
    def from_env(
        cls,
        *,
        env_file: Path | str = ".env",
        timeout_seconds: float = 30.0,
    ) -> OpenRouterBackend:
        """Create backend from OPENROUTER_API_KEY in environment or local `.env`."""
        load_dotenv_file(env_file)
        api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
        if not api_key:
            raise ValueError(
                "OPENROUTER_API_KEY not set. Export OPENROUTER_API_KEY or add it to `.env`."
            )
        return cls(api_key=api_key, timeout_seconds=timeout_seconds)

    def _call_model(
        self,
        *,
        model_id: str,
        system_prompt: str,
        user_prompt: str,
        expect_json: bool,
        max_tokens: int,
    ) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "X-Title": self.app_title,
        }
        body: dict[str, Any] = {
            "model": model_id,
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if expect_json:
            body["response_format"] = {"type": "json_object"}

        if self._external_client is not None:
            response = self._external_client.post(
                self.base_url,
                headers=headers,
                json=body,
                timeout=self.timeout_seconds,
            )
        else:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                response = client.post(self.base_url, headers=headers, json=body)

        if response.status_code >= 400:
            raise LLMClientError(
                f"OpenRouter HTTP {response.status_code} for model '{model_id}': "
                f"{response.text[:300]}"
            )
        return response.json()

    def generate(
        self,
        *,
        context: AssembledContext,
        route: RouteDecision,
        task_instruction: str,
        expect_json: bool = True,
        max_tokens: int = 350,
    ) -> LLMResponse:
        """Call OpenRouter using static prefix as system message, falling back on transient errors."""
        user_content = (
            f"{context.dynamic_suffix}\n\n## task_instruction\n{task_instruction}"
            if context.dynamic_suffix
            else f"## task_instruction\n{task_instruction}"
        )

        candidates = [(route.model.model_id, False)]
        if route.fallback_model is not None and route.fallback_model.model_id != route.model.model_id:
            candidates.append((route.fallback_model.model_id, True))

        last_err: Exception | None = None
        for model_id, is_fallback in candidates:
            try:
                data = self._call_model(
                    model_id=model_id,
                    system_prompt=context.static_prefix,
                    user_prompt=user_content,
                    expect_json=expect_json,
                    max_tokens=max_tokens,
                )
                choices = data.get("choices") or []
                message_text = str(choices[0]["message"]["content"]) if choices else ""
                usage = data.get("usage") or {}
                prompt_tokens = int(usage.get("prompt_tokens", max(1, context.total_chars // 4)))
                completion_tokens = int(usage.get("completion_tokens", max(1, len(message_text) // 4)))
                prompt_details = usage.get("prompt_tokens_details") or {}
                cached_tokens = int(prompt_details.get("cached_tokens", 0))
                raw_cost = usage.get("cost")
                actual_cost = float(raw_cost) if raw_cost is not None else None

                return LLMResponse(
                    model_id=str(data.get("model") or model_id),
                    content=message_text,
                    parsed_json=_extract_json_object(message_text) if expect_json else None,
                    input_tokens=prompt_tokens,
                    cached_input_tokens=cached_tokens,
                    output_tokens=completion_tokens,
                    actual_cost_usd=actual_cost,
                    used_fallback=is_fallback,
                )
            except (LLMClientError, httpx.HTTPError, KeyError, IndexError) as exc:
                last_err = exc
                continue

        raise LLMClientError(f"OpenRouter call failed on all candidate models: {last_err}") from last_err


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify OpenRouter connectivity with a tiny smoke test")
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Send one minimal JSON request (<$0.001) to confirm OPENROUTER_API_KEY works",
    )
    parser.add_argument(
        "--tier",
        choices=["fast", "strong"],
        default="fast",
        help="Model tier to test (default: fast)",
    )
    args = parser.parse_args()

    if not args.smoke_test:
        parser.print_help()
        return

    backend = OpenRouterBackend.from_env()
    profiles = openrouter_profiles_from_env()
    tier = ModelTier(args.tier)
    profile = profiles[tier]
    dummy_ctx = AssembledContext(
        agent_id="smoke-test",
        registry_fingerprint="smoke",
        prefix_hash="smoke",
        static_prefix="You are a concise verification assistant. Reply only with valid JSON.",
        dynamic_suffix="",
        full_prompt="",
        sections=(),
        excluded_sources=(),
        pinned_commitments={},
        price_drift_detected=False,
        total_chars=80,
        budget_chars=1000,
    )
    dummy_route = RouteDecision(
        agent_id="smoke-test",
        tier=tier,
        model=profile,
        fallback_model=profiles[ModelTier.STRONG if tier == ModelTier.FAST else ModelTier.FAST],
        prefix_cache_key="smoke",
        prefix_cache_hit=False,
        escalated=False,
        reason="smoke_test",
    )
    resp = backend.generate(
        context=dummy_ctx,
        route=dummy_route,
        task_instruction='Return JSON: {"status": "ok", "product": "spec-audit"}',
        expect_json=True,
        max_tokens=40,
    )
    print(
        json.dumps(
            {
                "model_id": resp.model_id,
                "parsed_json": resp.parsed_json,
                "input_tokens": resp.input_tokens,
                "cached_input_tokens": resp.cached_input_tokens,
                "output_tokens": resp.output_tokens,
                "actual_cost_usd": resp.actual_cost_usd,
                "used_fallback": resp.used_fallback,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

