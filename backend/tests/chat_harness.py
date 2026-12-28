"""Shared test harness: the real app with a fake model, guard and executor."""

from __future__ import annotations

import json
from typing import Any

import pytest
from app.core import config as config_module
from app.core import db as db_module
from app.core.config import Settings
from app.main import create_app
from app.routers.chat import get_engine_factory
from app.services.chat import ChatEngine
from fastapi.testclient import TestClient

from tests.test_chat_engine import FakeExecutor, FakeGuard, ScriptedLLM, answer_json

_ORIGINAL_GET_SETTINGS = config_module.get_settings

CSV = (
    "order_id,Unit Price!,category,email\n"
    "1,10.5,Books,zq.planted1@zqmail.test\n"
    "2,7.25,Toys,zq.planted2@zqmail.test\n"
    "3,3.0,Books,zq.planted3@zqmail.test\n"
)


class Harness:
    def __init__(self, client: TestClient, settings: Settings):
        self.c = client
        self.settings = settings
        self.llm = ScriptedLLM([answer_json()])
        self.guard = FakeGuard()
        self.executor = FakeExecutor()

    def upload(self, text: str = CSV, name: str = "orders.csv") -> str:
        r = self.c.post("/api/datasets", files={"file": (name, text.encode(), "text/csv")})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def new_session(self, dataset_id: str, **body) -> dict:
        r = self.c.post(f"/api/datasets/{dataset_id}/chat/sessions", json=body)
        assert r.status_code == 201, r.text
        return r.json()

    def ask(self, session_id: str, question: Any = "Total revenue by category"):
        r = self.c.post(f"/api/chat/sessions/{session_id}/messages", json={"question": question})
        return r, (parse_sse(r.text) if r.status_code == 200 else [])


def parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = block.split("\n")
        assert lines[0].startswith("event: ") and lines[1].startswith("data: "), block
        assert len(lines) == 2, block
        events.append((lines[0][7:], json.loads(lines[1][6:])))
    return events


@pytest.fixture
def make_harness(tmp_path):
    def build(**overrides) -> Harness:
        _ORIGINAL_GET_SETTINGS.cache_clear()
        settings = Settings(DATA_DIR=str(tmp_path / "data"), **overrides)
        config_module.settings = settings  # type: ignore[assignment]
        config_module.get_settings = lambda: settings  # type: ignore[assignment]
        db_module.reset_session_factory(settings)
        app = create_app(settings)
        app.dependency_overrides[_ORIGINAL_GET_SETTINGS] = lambda: settings
        client = TestClient(app)
        h = Harness(client, settings)

        def factory(s):
            return ChatEngine(s, h.llm, guard=h.guard, executor=h.executor)

        app.dependency_overrides[get_engine_factory] = lambda: factory
        return h

    yield build
    config_module.get_settings = _ORIGINAL_GET_SETTINGS  # type: ignore[assignment]


@pytest.fixture
def h(make_harness) -> Harness:
    return make_harness()


def assert_error(r, status: int, code: str):
    assert r.status_code == status, r.text
    body = r.json()
    assert set(body) == {"error"} and body["error"]["code"] == code, body
