"""Tests for the Nemotron LLM client (no network).

Uses FakeLLMClient for deterministic behavior and monkeypatches the underlying
OpenAI client for resilience tests.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterable, Optional

import httpx2 as httpx  # openai SDK's HTTP types; keeps fake errors type-correct
import pytest
from app.services.llm import (
    LLMClient,
    LLMOutputError,
    LLMResponse,
    NvidiaLLMClient,
    strip_reasoning,
)
from pydantic import BaseModel, SecretStr

THINK_OPEN = "<think>"
THINK_CLOSE = "</think>"


@dataclass
class RecordedCall:
    messages: list[dict]
    thinking: bool
    temperature: float
    max_tokens: int


class FakeLLMClient(LLMClient):
    """Scripted LLM client for deterministic tests."""

    def __init__(self) -> None:
        self.calls: list[RecordedCall] = []
        self.scripted_responses: list[str] = []
        self.scripted_json: list[str] = []
        self.raise_on: Optional[type[Exception]] = None
        self.raise_at: Optional[int] = None
        self._json_index = 0

    async def complete(
        self,
        messages: Iterable[dict],
        *,
        thinking: bool,
        temperature: float,
        max_tokens: int,
    ) -> LLMResponse:
        call = RecordedCall(
            messages=list(messages),
            thinking=thinking,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        self.calls.append(call)

        if self.raise_on is not None and (
            self.raise_at is None or len(self.calls) - 1 == self.raise_at
        ):
            raise self.raise_on("boom")

        if self.scripted_responses:
            content = self.scripted_responses.pop(0)
        elif self.scripted_json:
            content = self.scripted_json.pop(0)
        else:
            content = "ok"

        return LLMResponse(content=content)


@pytest.fixture
def fake_client() -> FakeLLMClient:
    return FakeLLMClient()


def _wrap_think(text: str) -> str:
    return f"{THINK_OPEN}{text}{THINK_CLOSE}"


# ---------------------------------------------------------------------------
# strip_reasoning
# ---------------------------------------------------------------------------


def test_strip_reasoning_removes_think_tags():
    text = f"Here is {_wrap_think('secret reasoning')} the answer."
    result = strip_reasoning(text)
    assert "secret reasoning" not in result
    assert "Here is" in result and "the answer." in result


def test_strip_reasoning_missing_closing_tag():
    text = f"Answer {THINK_OPEN}reasoning that never closes"
    assert strip_reasoning(text) == "Answer"


def test_strip_reasoning_no_reasoning():
    text = "Just the answer, nothing else."
    assert strip_reasoning(text) == text


def test_strip_reasoning_multiple_think_blocks():
    text = f"{_wrap_think('one')} middle {_wrap_think('two')} end"
    result = strip_reasoning(text)
    assert "one" not in result
    assert "two" not in result
    assert "middle" in result
    assert "end" in result


def test_strip_reasoning_reasoning_content_field_in_text():
    text = 'answer {"reasoning_content": "hidden", "final": "ok"}'
    result = strip_reasoning(text)
    assert "reasoning_content" not in result
    assert "ok" in result


# ---------------------------------------------------------------------------
# JSON extraction helpers (via complete_json)
# ---------------------------------------------------------------------------


class Point(BaseModel):
    x: int
    y: int


async def test_complete_json_clean(fake_client: FakeLLMClient):
    fake_client.scripted_json = ['{"x": 1, "y": 2}']
    result = await fake_client.complete_json([], Point)
    assert result == Point(x=1, y=2)


async def test_complete_json_fenced(fake_client: FakeLLMClient):
    fake_client.scripted_json = ['```json\n{"x": 3, "y": 4}\n```']
    result = await fake_client.complete_json([], Point)
    assert result == Point(x=3, y=4)


async def test_complete_json_prose_around(fake_client: FakeLLMClient):
    fake_client.scripted_json = ['Sure, here is the object: {"x": 5, "y": 6} hope that helps.']
    result = await fake_client.complete_json([], Point)
    assert result == Point(x=5, y=6)


async def test_complete_json_nested_and_braces_in_strings(fake_client: FakeLLMClient):
    fake_client.scripted_json = ['{"x": 1, "y": 2, "note": "a {b} c", "z": {"nested": 3}}']
    result = await fake_client.complete_json([], Point)
    assert result == Point(x=1, y=2)


async def test_complete_json_invalid_then_retry(fake_client: FakeLLMClient):
    # First attempt invalid, second valid (error fed back internally).
    fake_client.scripted_json = ["not json at all", '{"x": 7, "y": 8}']
    result = await fake_client.complete_json([], Point)
    assert result == Point(x=7, y=8)
    assert len(fake_client.calls) == 2


async def test_complete_json_raises_after_max_attempts(fake_client: FakeLLMClient):
    fake_client.scripted_json = ["bad", "also bad", "still bad"]
    with pytest.raises(LLMOutputError):
        await fake_client.complete_json([], Point)
    assert len(fake_client.calls) == 3


# ---------------------------------------------------------------------------
# Resilience (NvidiaLLMClient over a mocked HTTP transport)
#
# The old hand-written retry loop (time.sleep backoff) was removed in Phase 3: HTTP
# retries are now the SDK's own (LLM_SDK_MAX_RETRIES). These tests drive the real SDK
# through httpx2.MockTransport. Failover/cooldown tests live in test_llm_failover.py.
# ---------------------------------------------------------------------------


def _completion_json(content: str) -> dict:
    return {
        "id": "c",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def _scripted_client(key: str, outcomes: list, retries: int = 2):
    """NvidiaLLMClient whose HTTP calls return ``outcomes`` in order."""
    from app.core.config import Settings
    from app.services.llm import CooldownRegistry

    def handler(request: httpx.Request) -> httpx.Response:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, int):
            return httpx.Response(outcome, json={"error": "x"}, headers={"retry-after-ms": "0"})
        return httpx.Response(200, json=_completion_json(outcome))

    s = Settings(
        NVIDIA_API_KEY=SecretStr(key),
        NVIDIA_BASE_URL="https://x.test/v1",
        LLM_SDK_MAX_RETRIES=retries,
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return NvidiaLLMClient(settings=s, http_client=http, cooldowns=CooldownRegistry())


async def test_sdk_retries_on_429_then_succeeds(caplog):
    caplog.set_level(logging.WARNING, logger="app.services.llm")
    outcomes: list = [429, 429, "pong"]
    client = _scripted_client("sk-test-key", outcomes)
    resp = await client.complete(
        [{"role": "user", "content": "hi"}], thinking=False, temperature=0.1, max_tokens=5
    )
    assert resp.content == "pong"
    assert outcomes == []
    assert "sk-test-key" not in caplog.text


async def test_sdk_retries_on_500_and_timeout():
    outcomes: list = [500, httpx.ReadTimeout("slow"), "ok"]
    client = _scripted_client("sk-test-key", outcomes)
    resp = await client.complete(
        [{"role": "user", "content": "hi"}], thinking=False, temperature=0.1, max_tokens=5
    )
    assert resp.content == "ok"


async def test_no_retry_on_401():
    from app.core.errors import LLMAuthError

    outcomes: list = [401, "never reached"]
    client = _scripted_client("sk-test-key", outcomes)
    with pytest.raises(LLMAuthError):
        await client.complete(
            [{"role": "user", "content": "hi"}], thinking=False, temperature=0.1, max_tokens=5
        )
    assert outcomes == ["never reached"]


async def test_api_key_never_in_logs_or_errors(caplog):
    from app.core.errors import LLMAuthError

    caplog.set_level(logging.DEBUG)
    client = _scripted_client("sk-secret-key-12345", [401])
    with pytest.raises(LLMAuthError) as info:
        await client.complete(
            [{"role": "user", "content": "hi"}], thinking=False, temperature=0.1, max_tokens=5
        )
    assert "sk-secret-key-12345" not in caplog.text
    assert "sk-secret-key-12345" not in info.value.message
    assert "sk-secret-key-12345" not in repr(client.providers)


# ---------------------------------------------------------------------------
# /api/llm/ping (fake clients; no network)
# ---------------------------------------------------------------------------


def _ping_with(client_factory, tmp_path):
    from app.core.config import Settings
    from app.main import create_app
    from app.routers.llm import get_llm_client
    from fastapi.testclient import TestClient

    settings = Settings(DATA_DIR=str(tmp_path / "data"))
    app = create_app(settings)
    app.dependency_overrides[get_llm_client] = client_factory
    with TestClient(app) as c:
        return c.post("/api/llm/ping")


def test_ping_returns_answering_model(tmp_path):
    class Answering(LLMClient):
        async def complete(self, messages, *, thinking, temperature, max_tokens):
            assert [m["content"] for m in messages] == ["Reply with exactly the word pong."]
            assert thinking is False
            return LLMResponse(content="pong", model="fallback-model")

    r = _ping_with(Answering, tmp_path)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["model"] == "fallback-model" and body["latency_ms"] >= 0


def test_ping_all_models_unavailable_is_503(tmp_path):
    from app.core.errors import ModelUnavailable

    class Down(LLMClient):
        async def complete(self, messages, *, thinking, temperature, max_tokens):
            raise ModelUnavailable()

    r = _ping_with(Down, tmp_path)
    assert r.status_code == 503
    assert r.json() == {
        "error": {
            "code": "model_unavailable",
            "message": "No language model is available right now. Try again later.",
        }
    }


def test_ping_auth_error_is_401(tmp_path):
    from app.core.errors import LLMAuthError

    class Rejected(LLMClient):
        async def complete(self, messages, *, thinking, temperature, max_tokens):
            raise LLMAuthError()

    r = _ping_with(Rejected, tmp_path)
    assert r.status_code == 401 and r.json()["error"]["code"] == "llm_auth_error"


def test_ping_accepts_no_user_prompt(tmp_path):
    seen: list = []

    class Recording(LLMClient):
        async def complete(self, messages, *, thinking, temperature, max_tokens):
            seen.append(list(messages))
            return LLMResponse(content="pong", model="m")

    from app.core.config import Settings
    from app.main import create_app
    from app.routers.llm import get_llm_client
    from fastapi.testclient import TestClient

    app = create_app(Settings(DATA_DIR=str(tmp_path / "data")))
    app.dependency_overrides[get_llm_client] = Recording
    with TestClient(app) as c:
        c.post("/api/llm/ping", json={"prompt": "INJECTED-PROMPT"}, params={"prompt": "Q-PROMPT"})
    assert "INJECTED-PROMPT" not in str(seen) and "Q-PROMPT" not in str(seen)


# ---------------------------------------------------------------------------
# Health endpoint
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_health_endpoint():
    from app.main import app
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# Live smoke test (run once, manually, with a real NVIDIA_API_KEY)
# ---------------------------------------------------------------------------


@pytest.mark.live
def test_live_llm_ping_endpoint():
    """Real POST /api/llm/ping; no user prompt, no key or prompt logging."""
    from app.core.config import get_settings
    from app.main import create_app
    from fastapi.testclient import TestClient

    settings = get_settings()
    if not settings.NVIDIA_API_KEY or not settings.NVIDIA_API_KEY.get_secret_value():
        pytest.skip("NVIDIA_API_KEY is not configured; live ping not run")

    with TestClient(create_app(settings)) as client:
        response = client.post("/api/llm/ping")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["model"]
    assert body["latency_ms"] >= 0
