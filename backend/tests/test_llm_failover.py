"""Nemotron client hardening: SDK transport, typed errors, failover and cooldown (G31, G32).

No network: every request goes through an ``httpx2.MockTransport`` handed to the SDK as
``http_client``. The handler records each request so tests can assert which hosts were
contacted and what was sent.
"""

from __future__ import annotations

import ast
import json
import logging
from pathlib import Path
from typing import Any

import httpx2
import pytest
from app.core.config import LLMFallback, Settings
from app.core.errors import (
    LLMAuthError,
    LLMContentFiltered,
    LLMTruncated,
    ModelUnavailable,
)
from app.services.llm import CooldownRegistry, NvidiaLLMClient
from pydantic import SecretStr

PRIMARY = "http://primary.test/v1"
FB1 = "http://fallback-one.test/v1"
FB2 = "http://fallback-two.test/v1"
FAKE_KEY = "fake-primary-key"
FB_KEY = "fake-fallback-key"
MSGS = [{"role": "system", "content": "sys"}, {"role": "user", "content": "PROMPT-MARKER-77"}]


def completion(
    content: str | None = "pong", finish="stop", reasoning=None, choices=True, model="m"
):
    message: dict = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    return {
        "id": "cmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}] if choices else [],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
    }


class FakeServers:
    """Scripted per-host responses; records every request."""

    def __init__(self, script: dict[str, list]):
        self.script = script  # host -> list of (status, json) or Exception; last one repeats
        self.requests: list[tuple[str, dict]] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        host = request.url.host
        body = json.loads(request.content or b"{}")
        self.requests.append((host, body))
        outcomes = self.script.get(host)
        if not outcomes:
            raise AssertionError(f"unconfigured host contacted: {host}")
        outcome = outcomes.pop(0) if len(outcomes) > 1 else outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        status, payload = outcome
        return httpx2.Response(status, json=payload, headers={"retry-after-ms": "0"})

    def hosts(self) -> list[str]:
        return [h for h, _ in self.requests]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make_settings(fallbacks=(), **overrides) -> Settings:
    values: dict[str, Any] = dict(
        NVIDIA_API_KEY=SecretStr(FAKE_KEY),
        NVIDIA_BASE_URL=PRIMARY,
        NVIDIA_MODEL="primary-model",
        LLM_SDK_MAX_RETRIES=0,
        LLM_COOLDOWN_SECONDS=60,
        LLM_FALLBACKS=list(fallbacks),
    )
    values.update(overrides)
    return Settings(**values)


FALLBACK_1 = LLMFallback(name="fb1", base_url=FB1, model="fb1-model", api_key_env="FB1_KEY")
FALLBACK_2 = LLMFallback(
    name="fb2", base_url=FB2, model="fb2-model", api_key_env="", supports_thinking=True
)


def make_client(servers: FakeServers, settings: Settings, clock: Clock | None = None):
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(servers.handler))
    cooldowns = CooldownRegistry(clock=clock or Clock())
    return NvidiaLLMClient(
        settings=settings, http_client=http, cooldowns=cooldowns, environ={"FB1_KEY": FB_KEY}
    )


async def call(client, thinking=False):
    return await client.complete(MSGS, thinking=thinking, temperature=0.1, max_tokens=50)


# --- request shape -----------------------------------------------------------------


async def test_primary_success_returns_content_model_and_strips_reasoning_field():
    servers = FakeServers({"primary.test": [(200, completion("pong", reasoning="secret plan"))]})
    client = make_client(servers, make_settings())
    resp = await call(client)
    assert resp.content == "pong"
    assert resp.model == "primary-model"
    assert "secret plan" not in resp.content
    host, body = servers.requests[0]
    assert host == "primary.test"
    assert body["model"] == "primary-model"
    assert body["stream"] is False  # NVIDIA defaults stream to true
    assert body["messages"] == MSGS


async def test_thinking_switch_sent_to_primary_both_ways():
    servers = FakeServers({"primary.test": [(200, completion())]})
    client = make_client(servers, make_settings())
    await call(client, thinking=True)
    await call(client, thinking=False)
    assert servers.requests[0][1]["chat_template_kwargs"] == {"enable_thinking": True}
    # Nemotron reasons by default, so "off" must be sent explicitly.
    assert servers.requests[1][1]["chat_template_kwargs"] == {"enable_thinking": False}


async def test_thinking_switch_only_to_fallbacks_that_support_it():
    servers = FakeServers(
        {
            "primary.test": [(503, {"error": "down"})],
            "fallback-one.test": [(503, {"error": "down"})],
            "fallback-two.test": [(200, completion())],
        }
    )
    client = make_client(servers, make_settings([FALLBACK_1, FALLBACK_2]))
    resp = await call(client, thinking=True)
    assert resp.model == "fb2-model"
    bodies = {h: b for h, b in servers.requests}
    assert "chat_template_kwargs" in bodies["primary.test"]
    assert "chat_template_kwargs" not in bodies["fallback-one.test"]
    assert bodies["fallback-two.test"]["chat_template_kwargs"] == {"enable_thinking": True}


async def test_same_messages_sent_to_every_provider():
    servers = FakeServers({"primary.test": [(500, {})], "fallback-one.test": [(200, completion())]})
    client = make_client(servers, make_settings([FALLBACK_1]))
    await call(client)
    assert servers.requests[0][1]["messages"] == servers.requests[1][1]["messages"] == MSGS


# --- failover ----------------------------------------------------------------------


@pytest.mark.parametrize("status", [402, 429, 500, 502, 503])
async def test_failover_on_quota_rate_limit_and_server_errors(status):
    servers = FakeServers(
        {"primary.test": [(status, {"error": "x"})], "fallback-one.test": [(200, completion())]}
    )
    client = make_client(servers, make_settings([FALLBACK_1]))
    resp = await call(client)
    assert resp.model == "fb1-model"
    assert servers.hosts() == ["primary.test", "fallback-one.test"]


async def test_failover_on_timeout_and_connection_error():
    for exc in (httpx2.ReadTimeout("slow"), httpx2.ConnectError("refused")):
        servers = FakeServers({"primary.test": [exc], "fallback-one.test": [(200, completion())]})
        client = make_client(servers, make_settings([FALLBACK_1]))
        resp = await call(client)
        assert resp.model == "fb1-model"


@pytest.mark.parametrize("content", ["", None], ids=["empty", "null"])
async def test_empty_answer_is_returned_without_failover_or_cooldown(content):
    servers = FakeServers({"primary.test": [(200, completion(content=content))] * 2})
    client = make_client(servers, make_settings([FALLBACK_1]))
    assert (await call(client)).content == ""
    assert (await call(client)).content == ""
    assert servers.hosts() == ["primary.test", "primary.test"]


async def test_failover_on_unusable_response():
    servers = FakeServers(
        {
            "primary.test": [(200, completion(choices=False))],
            "fallback-one.test": [(200, completion())],
        }
    )
    client = make_client(servers, make_settings([FALLBACK_1]))
    resp = await call(client)
    assert resp.model == "fb1-model"


async def test_fallback_key_comes_from_named_env_var_and_primary_key_is_not_reused():
    seen: list[tuple[str, str]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append((request.url.host, request.headers.get("authorization", "")))
        if request.url.host == "primary.test":
            return httpx2.Response(500, json={})
        return httpx2.Response(200, json=completion())

    http = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    client = NvidiaLLMClient(
        settings=make_settings([FALLBACK_1]),
        http_client=http,
        cooldowns=CooldownRegistry(clock=Clock()),
        environ={"FB1_KEY": FB_KEY},
    )
    await call(client)
    assert seen == [
        ("primary.test", f"Bearer {FAKE_KEY}"),
        ("fallback-one.test", f"Bearer {FB_KEY}"),
    ]


async def test_sdk_retries_happen_before_failover():
    servers = FakeServers(
        {
            "primary.test": [(500, {}), (200, completion("second try"))],
            "fallback-one.test": [(200, completion())],
        }
    )
    client = make_client(servers, make_settings([FALLBACK_1], LLM_SDK_MAX_RETRIES=1))
    resp = await call(client)
    assert resp.content == "second try"
    assert servers.hosts() == ["primary.test", "primary.test"]


# --- cooldown ----------------------------------------------------------------------


async def test_failed_provider_is_skipped_during_cooldown_and_retried_after():
    clock = Clock()
    servers = FakeServers(
        {
            "primary.test": [(429, {}), (200, completion("primary back"))],
            "fallback-one.test": [(200, completion("from fb"))],
        }
    )
    client = make_client(servers, make_settings([FALLBACK_1]), clock)
    assert (await call(client)).model == "fb1-model"
    assert (await call(client)).model == "fb1-model"  # primary still cooling
    assert servers.hosts() == ["primary.test", "fallback-one.test", "fallback-one.test"]
    clock.now += 61
    resp = await call(client)
    assert resp.model == "primary-model" and resp.content == "primary back"


async def test_cooldown_is_shared_across_client_instances():
    clock = Clock()
    registry = CooldownRegistry(clock=clock)
    servers = FakeServers({"primary.test": [(503, {})], "fallback-one.test": [(200, completion())]})
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(servers.handler))
    settings = make_settings([FALLBACK_1])

    def new_client():
        return NvidiaLLMClient(
            settings=settings, http_client=http, cooldowns=registry, environ={"FB1_KEY": FB_KEY}
        )

    await call(new_client())
    await call(new_client())
    assert servers.hosts().count("primary.test") == 1


async def test_all_failing_raises_model_unavailable_then_no_retry_storm():
    clock = Clock()
    servers = FakeServers({"primary.test": [(503, {})], "fallback-one.test": [(429, {})]})
    client = make_client(servers, make_settings([FALLBACK_1]), clock)
    with pytest.raises(ModelUnavailable) as info:
        await call(client)
    assert info.value.code == "model_unavailable" and info.value.status_code == 503
    assert info.value.message == "No language model is available right now. Try again later."
    assert len(servers.requests) == 2
    # Everything is cooling: the next request contacts nobody.
    with pytest.raises(ModelUnavailable):
        await call(client)
    assert len(servers.requests) == 2


async def test_primary_without_key_is_not_contacted():
    servers = FakeServers({"fallback-one.test": [(200, completion())]})
    client = make_client(servers, make_settings([FALLBACK_1], NVIDIA_API_KEY=None))
    resp = await call(client)
    assert resp.model == "fb1-model"
    assert servers.hosts() == ["fallback-one.test"]


async def test_no_key_and_no_fallbacks_is_model_unavailable_without_network():
    servers = FakeServers({})
    client = make_client(servers, make_settings(NVIDIA_API_KEY=None))
    with pytest.raises(ModelUnavailable):
        await call(client)
    assert servers.requests == []


# --- no failover -------------------------------------------------------------------


@pytest.mark.parametrize("status", [401, 403])
async def test_auth_errors_are_not_failed_over(status):
    servers = FakeServers(
        {
            "primary.test": [(status, {"error": "bad key"})],
            "fallback-one.test": [(200, completion())],
        }
    )
    client = make_client(servers, make_settings([FALLBACK_1]))
    with pytest.raises(LLMAuthError) as info:
        await call(client)
    assert info.value.code == "llm_auth_error" and info.value.status_code == 401
    assert servers.hosts() == ["primary.test"]


async def test_truncated_output_is_typed_error():
    servers = FakeServers({"primary.test": [(200, completion('{"sql": "SEL', finish="length"))]})
    client = make_client(servers, make_settings())
    with pytest.raises(LLMTruncated) as info:
        await call(client)
    assert info.value.code == "llm_truncated"


async def test_content_filter_is_typed_error():
    servers = FakeServers({"primary.test": [(200, completion("", finish="content_filter"))]})
    client = make_client(servers, make_settings())
    with pytest.raises(LLMContentFiltered) as info:
        await call(client)
    assert info.value.code == "llm_content_filtered"


async def test_only_configured_hosts_are_contacted_even_with_openai_env(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://evil.test/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-openai-env-key")
    servers = FakeServers(
        {
            "primary.test": [(500, {})],
            "fallback-one.test": [(500, {})],
            "fallback-two.test": [(500, {})],
        }
    )
    client = make_client(servers, make_settings([FALLBACK_1, FALLBACK_2]))
    with pytest.raises(ModelUnavailable):
        await call(client)
    assert set(servers.hosts()) == {"primary.test", "fallback-one.test", "fallback-two.test"}


# --- logging and blocking ------------------------------------------------------------


async def test_no_keys_or_prompt_text_in_logs_or_errors(caplog):
    caplog.set_level(logging.DEBUG)
    servers = FakeServers(
        {
            "primary.test": [(500, {"detail": "PROMPT-MARKER-77"})],
            "fallback-one.test": [(401, {"detail": "nope"})],
        }
    )
    client = make_client(servers, make_settings([FALLBACK_1]))
    with pytest.raises(LLMAuthError) as info:
        await call(client)
    for secret in (FAKE_KEY, FB_KEY, "PROMPT-MARKER-77"):
        assert secret not in caplog.text
        assert secret not in info.value.message


async def test_success_logs_usage_and_model_only(caplog):
    caplog.set_level(logging.INFO, logger="app.services.llm")
    servers = FakeServers({"primary.test": [(200, completion("ANSWER-TEXT-55"))]})
    await call(make_client(servers, make_settings()))
    assert "primary-model" in caplog.text
    assert "ANSWER-TEXT-55" not in caplog.text


def test_no_time_sleep_in_llm_or_chat_code():
    services = Path(__file__).resolve().parents[1] / "app" / "services"
    files = [services / "llm.py", *services.glob("chat*.py")]
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "sleep":
                assert not (isinstance(node.value, ast.Name) and node.value.id == "time"), path
            if isinstance(node, ast.ImportFrom) and node.module == "time":
                assert "sleep" not in {a.name for a in node.names}, path


async def test_failover_never_calls_time_sleep(monkeypatch):
    import time

    def forbidden(*_a, **_k):
        raise AssertionError("time.sleep blocks the event loop")

    monkeypatch.setattr(time, "sleep", forbidden)
    servers = FakeServers(
        {"primary.test": [(500, {}), (500, {})], "fallback-one.test": [(200, completion())]}
    )
    client = make_client(servers, make_settings([FALLBACK_1], LLM_SDK_MAX_RETRIES=1))
    assert (await call(client)).model == "fb1-model"
