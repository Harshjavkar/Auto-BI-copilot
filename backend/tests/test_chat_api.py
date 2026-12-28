"""Chat sessions, history and the SSE endpoint (M3, docs/contract/phase3.md).

Real app + TestClient + real uploads; the model, guard and executor are fakes injected
through the ``get_engine_factory`` dependency.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any

import pytest
from app.core import config as config_module
from app.core import db as db_module
from app.core.config import Settings
from app.main import create_app
from app.routers.chat import get_engine_factory
from app.services.chat import ChatEngine
from app.services.sql_types import SqlRejected
from fastapi.testclient import TestClient

from tests.test_chat_engine import FakeExecutor, FakeGuard, ScriptedLLM, answer_json

_ORIGINAL_GET_SETTINGS = config_module.get_settings

MESSAGE_KEYS = {
    "id",
    "question",
    "sql",
    "explanation",
    "explanation_flagged",
    "chart_spec",
    "status",
    "error",
    "model",
    "created_at",
}
SESSION_KEYS = {"id", "dataset_id", "privacy_mode", "sample_rows", "created_at"}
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


# --- sessions --------------------------------------------------------------------


def test_create_session_defaults(h):
    ds = h.upload()
    s = h.new_session(ds)
    assert set(s) == SESSION_KEYS
    assert uuid.UUID(s["id"]).version == 4
    assert s["dataset_id"] == ds and s["privacy_mode"] == "schema_only" and s["sample_rows"] == 0
    assert s["created_at"].endswith("Z")
    # no body at all is fine too
    r = h.c.post(f"/api/datasets/{ds}/chat/sessions")
    assert r.status_code == 201 and r.json()["privacy_mode"] == "schema_only"


def test_create_session_with_samples(h):
    ds = h.upload()
    assert h.new_session(ds, privacy_mode="schema_plus_samples")["sample_rows"] == 5
    assert h.new_session(ds, privacy_mode="schema_plus_samples", sample_rows=3)["sample_rows"] == 3
    assert (
        h.new_session(ds, privacy_mode="schema_plus_samples", sample_rows=10)["sample_rows"] == 10
    )


def test_privacy_mode_default_comes_from_settings(make_harness):
    h = make_harness(PRIVACY_MODE="schema_plus_samples", SAMPLE_ROWS_MAX=3)
    s = h.new_session(h.upload())
    assert s["privacy_mode"] == "schema_plus_samples" and s["sample_rows"] == 3


@pytest.mark.parametrize(
    "body",
    [
        {"privacy_mode": "everything"},
        {"sample_rows": 11},
        {"privacy_mode": "schema_plus_samples", "sample_rows": 11},
        {"privacy_mode": "schema_plus_samples", "sample_rows": 0},
        {"privacy_mode": "schema_only", "sample_rows": 3},
        {"sample_rows": "many"},
        {"sample_rows": -1},
        {"unexpected": 1},
    ],
)
def test_create_session_rejects_bad_bodies(h, body):
    ds = h.upload()
    r = h.c.post(f"/api/datasets/{ds}/chat/sessions", json=body)
    assert_error(r, 422, "validation_error")
    assert "everything" not in r.text and "many" not in r.text


def test_session_routes_malformed_and_unknown_ids(h):
    unknown = str(uuid.uuid4())
    for method, path in [
        ("post", "/api/datasets/{}/chat/sessions"),
        ("get", "/api/datasets/{}/chat/sessions"),
        ("get", "/api/chat/sessions/{}"),
        ("delete", "/api/chat/sessions/{}"),
    ]:
        assert_error(getattr(h.c, method)(path.format("not-a-uuid")), 422, "validation_error")
        assert_error(getattr(h.c, method)(path.format(unknown)), 404, "not_found")
    r = h.c.post("/api/chat/sessions/not-a-uuid/messages", json={"question": "q"})
    assert_error(r, 422, "validation_error")
    r = h.c.post(f"/api/chat/sessions/{unknown}/messages", json={"question": "q"})
    assert_error(r, 404, "not_found")
    assert h.llm.calls == []


def test_sessions_listed_per_dataset_newest_first(h):
    ds, other = h.upload(), h.upload(name="other.csv")
    a, b = h.new_session(ds), h.new_session(ds)
    h.new_session(other)
    r = h.c.get(f"/api/datasets/{ds}/chat/sessions")
    assert r.status_code == 200
    ids = [s["id"] for s in r.json()["sessions"]]
    assert ids == [b["id"], a["id"]]


def test_delete_session(h):
    sid = h.new_session(h.upload())["id"]
    h.ask(sid)
    assert h.c.delete(f"/api/chat/sessions/{sid}").status_code == 204
    assert_error(h.c.get(f"/api/chat/sessions/{sid}"), 404, "not_found")
    assert_error(h.c.delete(f"/api/chat/sessions/{sid}"), 404, "not_found")
    assert_error(h.ask(sid)[0], 404, "not_found")


def test_deleted_dataset_makes_its_sessions_404(h):
    ds = h.upload()
    sid = h.new_session(ds)["id"]
    assert h.c.delete(f"/api/datasets/{ds}").status_code == 204
    assert_error(h.ask(sid)[0], 404, "not_found")
    assert_error(h.c.get(f"/api/chat/sessions/{sid}"), 404, "not_found")
    assert_error(h.c.get(f"/api/datasets/{ds}/chat/sessions"), 404, "not_found")
    assert_error(h.c.post(f"/api/datasets/{ds}/chat/sessions", json={}), 404, "not_found")
    assert h.llm.calls == []


# --- the SSE stream ----------------------------------------------------------------


def test_answer_stream_shape_and_order(h):
    sid = h.new_session(h.upload())["id"]
    r, events = h.ask(sid)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    names = [n for n, _ in events]
    assert names[0] == "status" and names[-2:] == ["answer", "done"]
    assert set(names[:-2]) == {"status"}
    stages = [(d["stage"], d["attempt"]) for n, d in events if n == "status"]
    assert stages == [("received", 0), ("generating", 1), ("validating", 1), ("executing", 1)]
    generating = events[1][1]
    assert generating == {"stage": "generating", "attempt": 1, "model": "model-0"}
    answer, done = events[-2][1], events[-1][1]
    assert set(answer) == {
        "message_id",
        "sql",
        "explanation",
        "explanation_flagged",
        "chart_spec",
        "result",
        "model",
        "attempts",
    }
    assert answer["sql"].endswith("LIMIT 1000") and answer["attempts"] == 1
    assert answer["model"] == "fake-model"
    assert answer["chart_spec"] == {"type": "bar", "x": "category", "y": "revenue"}
    assert answer["result"] == {
        "columns": [{"name": "category", "type": "VARCHAR"}, {"name": "revenue", "type": "DOUBLE"}],
        "rows": [["Books", 1234.567], ["Toys", 980.0]],
        "row_count": 2,
        "truncated": False,
        "elapsed_ms": 1.5,
        "masked_columns": [],
    }
    assert done == {"message_id": answer["message_id"]}
    assert uuid.UUID(answer["message_id"]).version == 4


def test_answer_is_stored_without_result_rows(h):
    sid = h.new_session(h.upload())["id"]
    _, events = h.ask(sid)
    detail = h.c.get(f"/api/chat/sessions/{sid}").json()
    assert detail["session"]["id"] == sid
    (m,) = detail["messages"]
    assert set(m) == MESSAGE_KEYS
    assert m["id"] == events[-1][1]["message_id"]
    assert m["status"] == "answered" and m["error"] is None and m["model"] == "fake-model"
    assert m["sql"].endswith("LIMIT 1000") and m["question"] == "Total revenue by category"
    assert "1234.567" not in json.dumps(detail)


def test_failed_question_is_streamed_and_stored_as_failed(h):
    h.guard.failures = [SqlRejected("not_select", "Only SELECT is allowed.")] * 3
    sid = h.new_session(h.upload())["id"]
    r, events = h.ask(sid)
    assert r.status_code == 200
    assert [n for n, _ in events][-2:] == ["error", "done"]
    error = events[-2][1]
    assert error == {"code": "sql_rejected", "message": "Only SELECT is allowed."}
    assert ("retrying", 2) in [(d["stage"], d["attempt"]) for n, d in events if n == "status"]
    (m,) = h.c.get(f"/api/chat/sessions/{sid}").json()["messages"]
    assert m["status"] == "failed" and m["sql"] is None
    assert m["error"] == error and m["id"] == events[-1][1]["message_id"]


def test_unexpected_error_is_a_clean_internal_error(h):
    def broken_guard(*_a, **_k):
        raise RuntimeError("boom SECRET-INTERNAL /home/x")

    h.guard = broken_guard  # type: ignore[assignment]
    sid = h.new_session(h.upload())["id"]
    _, events = h.ask(sid)
    assert events[-2] == (
        "error",
        {"code": "internal_error", "message": "An unexpected error occurred"},
    )
    assert "SECRET-INTERNAL" not in json.dumps(events)


def test_history_is_sent_within_the_session_only(h):
    ds = h.upload()
    s1, s2 = h.new_session(ds)["id"], h.new_session(ds)["id"]
    h.ask(s1, "QISO-1111 first question")
    h.ask(s1, "QISO-1112 follow up")
    h.ask(s2, "QISO-2222 other session")
    second, third = h.llm.calls[1]["messages"], h.llm.calls[2]["messages"]
    assert "QISO-1111" in json.dumps(second)
    assert any(m["role"] == "assistant" and "LIMIT 1000" in m["content"] for m in second)
    assert "QISO-1111" not in json.dumps(third) and "QISO-1112" not in json.dumps(third)


def test_failed_turns_are_not_used_as_history(h):
    h.guard.failures = [SqlRejected("not_select", "Only SELECT is allowed.")] * 3
    sid = h.new_session(h.upload())["id"]
    h.ask(sid, "QFAIL-1 broken")
    h.ask(sid, "second")
    assert "QFAIL-1" not in json.dumps(h.llm.calls[-1]["messages"])


def test_schema_block_uses_cleaned_names_and_no_cell_values(h):
    sid = h.new_session(h.upload())["id"]
    h.ask(sid)
    schema = h.llm.calls[0]["messages"][1]["content"]
    assert "Unit_Price" in schema and "Unit Price!" not in schema
    assert "orders" in schema
    for cell in ("Books", "Toys", "10.5", "zqmail"):
        assert cell not in schema
    assert "pii: email" in schema


def test_samples_are_masked(h):
    sid = h.new_session(h.upload(), privacy_mode="schema_plus_samples", sample_rows=2)["id"]
    h.ask(sid)
    schema = h.llm.calls[0]["messages"][1]["content"]
    assert "Books" in schema and "[pii:email]" in schema
    assert "zqmail" not in json.dumps(h.llm.calls)


def test_dialect_and_allowed_tables_come_from_the_dataset(h):
    sid = h.new_session(h.upload())["id"]
    h.ask(sid)
    call = h.guard.calls[0]
    assert call["dialect"] == "duckdb" and call["allowed_tables"] == {"orders"}
    assert call["max_rows"] == h.settings.CHAT_MAX_ROWS


# --- validation and rate limit before the stream -------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"question": ""},
        {"question": "   "},
        {"question": "x" * 51},
        {},
        {"question": 5},
        {"question": ["a"]},
        {"question": "ok", "extra": 1},
    ],
)
def test_question_validation(make_harness, body):
    h = make_harness(CHAT_QUESTION_MAX_CHARS=50)
    sid = h.new_session(h.upload())["id"]
    r = h.c.post(f"/api/chat/sessions/{sid}/messages", json=body)
    assert_error(r, 422, "validation_error")
    assert "xxxxxxxxxx" not in r.text
    assert h.llm.calls == []


def test_question_at_the_limit_is_accepted(make_harness):
    h = make_harness(CHAT_QUESTION_MAX_CHARS=50)
    sid = h.new_session(h.upload())["id"]
    r, events = h.ask(sid, "x" * 50)
    assert r.status_code == 200 and events[-2][0] == "answer"


def test_broken_json_body_is_422(h):
    sid = h.new_session(h.upload())["id"]
    r = h.c.post(
        f"/api/chat/sessions/{sid}/messages",
        content=b'{"question": "SECRET-BODY',
        headers={"content-type": "application/json"},
    )
    assert_error(r, 422, "validation_error")
    assert "SECRET-BODY" not in r.text


def test_rate_limit_is_per_session_and_before_the_stream(make_harness):
    h = make_harness(CHAT_RATE_LIMIT_PER_MINUTE=2)
    ds = h.upload()
    s1, s2 = h.new_session(ds)["id"], h.new_session(ds)["id"]
    assert h.ask(s1)[0].status_code == 200
    assert h.ask(s1)[0].status_code == 200
    calls = len(h.llm.calls)
    r, _ = h.ask(s1)
    assert_error(r, 429, "rate_limited")
    assert r.headers["content-type"].startswith("application/json")
    assert len(h.llm.calls) == calls
    assert h.ask(s2)[0].status_code == 200


def test_rate_limiter_window():
    from app.services.chat_ratelimit import SessionRateLimiter

    now = [100.0]
    rl = SessionRateLimiter(clock=lambda: now[0])
    assert rl.allow("s", 2) and rl.allow("s", 2) and not rl.allow("s", 2)
    assert rl.allow("other", 2)
    now[0] += 60.1
    assert rl.allow("s", 2)


# --- disconnects and logs ---------------------------------------------------------------


async def test_client_disconnect_cancels_work_and_leaks_no_task(tmp_path):
    from app.services import chat_sessions

    settings = Settings(DATA_DIR=str(tmp_path / "data"))
    started, cancelled = asyncio.Event(), asyncio.Event()

    class Slow(ScriptedLLM):
        async def complete_observed(self, messages, **kwargs):
            await kwargs["on_model"]("slow-model")
            started.set()
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled.set()
                raise
            raise AssertionError("not cancelled")

    stored: list = []
    engine = ChatEngine(settings, Slow(["x"]), guard=FakeGuard(), executor=FakeExecutor())
    from tests.test_chat_engine import make_ctx

    async def load_context():
        return make_ctx()

    before = set(asyncio.all_tasks())
    gen = chat_sessions.stream_events(
        engine,
        question="q",
        history=[],
        load_context=load_context,
        store=lambda **kw: stored.append(kw),
        settings=settings,
    )
    first = await gen.__anext__()
    assert first.startswith("event: status") and '"received"' in first
    await gen.__anext__()  # generating
    await asyncio.wait_for(started.wait(), 2)
    await gen.aclose()  # what Starlette does when the client goes away
    assert cancelled.is_set()
    await asyncio.sleep(0)
    assert set(asyncio.all_tasks()) - before == set()
    assert stored == []


def test_logs_hold_no_question_or_cells(h, caplog):
    caplog.set_level(logging.DEBUG)
    sid = h.new_session(h.upload(), privacy_mode="schema_plus_samples")["id"]
    h.ask(sid, "QLOG-7777 secret question text")
    assert "QLOG-7777" not in caplog.text
    assert "zqmail" not in caplog.text and "Books" not in caplog.text


def test_deleting_a_dataset_removes_its_stored_questions(h):
    from app.models.chat import ChatMessage, ChatSession

    ds, other = h.upload(), h.upload()
    kept = h.new_session(other)["id"]
    h.ask(h.new_session(ds)["id"])
    h.ask(kept)
    assert h.c.delete(f"/api/datasets/{ds}").status_code == 204
    db = db_module.get_session_factory()()
    try:
        assert [s.id for s in db.query(ChatSession)] == [kept]
        assert [m.session_id for m in db.query(ChatMessage)] == [kept]
    finally:
        db.close()


def test_dataset_deleted_while_it_is_profiled_is_a_clean_404(h, monkeypatch):
    from pathlib import Path

    from app.services.profiler import Profiler

    ds = h.upload()
    compute = Profiler._compute

    def compute_then_delete(self):
        profile = compute(self)
        assert h.c.delete(f"/api/datasets/{ds}").status_code == 204
        return profile

    monkeypatch.setattr(Profiler, "_compute", compute_then_delete)
    assert_error(h.c.get(f"/api/datasets/{ds}/profile"), 404, "not_found")
    assert not (Path(h.settings.DATA_DIR) / "datasets" / ds).exists()
