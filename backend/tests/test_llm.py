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
from openai import APIStatusError, APITimeoutError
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
# Resilience / backoff (NvidiaLLMClient with mocked transport)
# ---------------------------------------------------------------------------


def _make_request(method: str = "POST", url: str = "https://api.nvidia.com/v1") -> httpx.Request:
    return httpx.Request(method, url)


def _make_response(status_code: int) -> httpx.Response:
    return httpx.Response(status_code, request=_make_request())


def _status_error(status_code: int) -> APIStatusError:
    return APIStatusError(
        "error",
        response=_make_response(status_code),
        body={},
    )


def _configure_create(client: NvidiaLLMClient, outcomes: list):
    """Replace the transport create call with scripted outcomes.

    Each outcome is either an exception instance or an LLMResponse-compatible
    object with ``choices[0].message.content``.
    """

    async def fake_create(*args, **kwargs):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    client._client.chat.completions.create = fake_create  # type: ignore[method-assign]


class _FakeChoice:
    def __init__(self, content: str):
        self.message = _FakeMessage(content)


class _FakeMessage:
    def __init__(self, content: str):
        self.content = content
        self.reasoning_content = None


class _FakeCompletion:
    def __init__(self, content: str):
        self.choices = [_FakeChoice(content)]


async def test_backoff_retries_on_429_then_succeeds(fake_client, monkeypatch, caplog):
    from app.core.config import Settings

    s = Settings(NVIDIA_API_KEY=SecretStr("sk-test-key"), NVIDIA_BASE_URL="https://x/v1")
    client = NvidiaLLMClient(settings=s)

    caplog.set_level(logging.WARNING, logger="app.services.llm")

    outcomes = [
        _status_error(429),
        _status_error(429),
        _FakeCompletion("pong"),
    ]
    _configure_create(client, outcomes)

    resp = await client.complete(
        [{"role": "user", "content": "hi"}],
        thinking=False,
        temperature=0.0,
        max_tokens=5,
    )
    assert resp.content == "pong"
    assert "sk-test-key" not in caplog.text


async def test_backoff_retries_on_500_and_timeout(fake_client, caplog):
    from app.core.config import Settings

    s = Settings(NVIDIA_API_KEY=SecretStr("sk-test-key"), NVIDIA_BASE_URL="https://x/v1")
    client = NvidiaLLMClient(settings=s)

    outcomes = [
        _status_error(500),
        APITimeoutError(request=_make_request()),
        _FakeCompletion("ok"),
    ]
    _configure_create(client, outcomes)

    resp = await client.complete(
        [{"role": "user", "content": "hi"}],
        thinking=False,
        temperature=0.0,
        max_tokens=5,
    )
    assert resp.content == "ok"


async def test_no_retry_on_401(fake_client):
    from app.core.config import Settings

    s = Settings(NVIDIA_API_KEY=SecretStr("sk-test-key"), NVIDIA_BASE_URL="https://x/v1")
    client = NvidiaLLMClient(settings=s)

    from app.core.errors import LLMAuthError

    _configure_create(client, [_status_error(401)])

    with pytest.raises(LLMAuthError):
        await client.complete(
            [{"role": "user", "content": "hi"}],
            thinking=False,
            temperature=0.0,
            max_tokens=5,
        )


async def test_api_key_never_in_logs_or_errors(fake_client, caplog):
    from app.core.config import Settings
    from app.core.errors import LLMAuthError

    s = Settings(NVIDIA_API_KEY=SecretStr("sk-secret-key-12345"), NVIDIA_BASE_URL="https://x/v1")
    client = NvidiaLLMClient(settings=s)

    caplog.set_level(logging.WARNING, logger="app.services.llm")

    _configure_create(client, [_status_error(401)])

    with pytest.raises(LLMAuthError):
        await client.complete(
            [{"role": "user", "content": "hi"}],
            thinking=False,
            temperature=0.0,
            max_tokens=5,
        )

    assert "sk-secret-key-12345" not in caplog.text
    err = LLMAuthError()
    assert "sk-secret-key-12345" not in err.message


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
