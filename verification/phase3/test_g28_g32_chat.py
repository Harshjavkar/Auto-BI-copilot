"""G28-G32: sessions, number honesty, result masking, provider allowlist, failover."""

import json
import time
import uuid

import pytest
from fake_llm import answer, http_error, slow
from harness import (
    CATEGORIES,
    FALLBACK_KEY,
    FALLBACK_MODEL,
    PRIMARY_KEY,
    PRIMARY_MODEL,
    RESULT_NEEDLES,
    UNAVAILABLE_MSG,
    UNKNOWN_ID,
    assert_error,
    llm_env,
    orders_csv,
    people_csv,
)

MESSAGE_KEYS = {"id", "question", "sql", "explanation", "explanation_flagged", "chart_spec",
                "status", "error", "model", "created_at"}
SESSION_KEYS = {"id", "dataset_id", "privacy_mode", "sample_rows", "created_at"}


def is_uuid4(value):
    try:
        return uuid.UUID(value).version == 4
    except (TypeError, ValueError):
        return False


# ---------- G28 ----------


def test_g28_history_never_crosses_sessions(main, primary, ds):
    primary.script(answer("SELECT region, SUM(quantity) AS q FROM orders GROUP BY region"))
    s1 = main.session_id(ds["orders"])
    a1 = main.ask(s1, "QISO-1111 total quantity by region")
    a2 = main.ask(s1, "QISO-1112 and only for the North")
    assert a1.answer and a2.answer, (a1.error, a2.error)
    assert "QISO-1111" in primary.calls[1].raw, "prior turn of the same session not sent"

    n = len(primary.calls)
    primary.script(answer("SELECT COUNT(*) AS n FROM people"),
                   answer("SELECT COUNT(*) AS n FROM orders"))
    s2 = main.session_id(ds["people"])
    b1 = main.ask(s2, "QISO-2222 how many people")
    s3 = main.session_id(ds["orders"])  # same dataset, new session: also no carry-over
    c1 = main.ask(s3, "QISO-3333 how many orders")
    assert b1.answer and c1.answer
    for c in primary.calls[n:]:
        assert "QISO-1111" not in c.raw and "QISO-1112" not in c.raw
    assert "unit_price" not in primary.calls[n].raw, "orders schema sent for a people session"
    assert "QISO-2222" not in primary.calls[n + 1].raw

    h1 = main.http.get(f"/api/chat/sessions/{s1}").json()
    assert h1["session"]["id"] == s1 and h1["session"]["dataset_id"] == ds["orders"]
    assert [m["question"] for m in h1["messages"]] == [
        "QISO-1111 total quantity by region", "QISO-1112 and only for the North"]
    assert [m["id"] for m in h1["messages"]] == [a1.answer["message_id"], a2.answer["message_id"]]
    for m in h1["messages"]:
        assert set(m) == MESSAGE_KEYS, set(m) ^ MESSAGE_KEYS
        assert m["status"] == "answered" and m["error"] is None and m["sql"]
        assert m["model"] == PRIMARY_MODEL
    h2 = main.http.get(f"/api/chat/sessions/{s2}").json()
    assert [m["question"] for m in h2["messages"]] == ["QISO-2222 how many people"]


def test_g28_sessions_listed_per_dataset_newest_first(main, ds):
    a = main.new_session(ds["orders"])
    time.sleep(1.1)
    b = main.new_session(ds["orders"])
    other = main.new_session(ds["people"])
    for s in (a, b, other):
        assert set(s) == SESSION_KEYS and is_uuid4(s["id"]), s
    listed = main.http.get(f"/api/datasets/{ds['orders']}/chat/sessions")
    assert listed.status_code == 200
    ids = [s["id"] for s in listed.json()["sessions"]]
    assert ids.index(b["id"]) < ids.index(a["id"]) and other["id"] not in ids
    assert all(s["dataset_id"] == ds["orders"] for s in listed.json()["sessions"])


def test_g28_session_defaults_and_validation(main, ds):
    d = main.new_session(ds["orders"])
    assert d["privacy_mode"] == "schema_only" and d["sample_rows"] == 0
    assert d["dataset_id"] == ds["orders"]
    s = main.new_session(ds["orders"], privacy_mode="schema_plus_samples")
    assert 1 <= s["sample_rows"] <= 10
    assert main.new_session(ds["orders"], privacy_mode="schema_plus_samples",
                            sample_rows=3)["sample_rows"] == 3
    url = f"/api/datasets/{ds['orders']}/chat/sessions"
    for bad in ({"privacy_mode": "everything"}, {"sample_rows": 11},
                {"privacy_mode": "schema_plus_samples", "sample_rows": 11},
                {"sample_rows": "many"}):
        assert_error(main.http.post(url, json=bad), 422, "validation_error")
    assert_error(main.http.post(url, content=b"not json",
                                headers={"content-type": "application/json"}), 422)


def test_g28_deleted_dataset_and_deleted_session(main, primary):
    dataset_id = main.upload("orders.csv", orders_csv())
    sid = main.session_id(dataset_id)
    keep = main.session_id(dataset_id)
    r = main.http.delete(f"/api/chat/sessions/{sid}")
    assert r.status_code == 204, r.text
    assert_error(main.http.get(f"/api/chat/sessions/{sid}"), 404, "not_found")
    assert_error(main.http.delete(f"/api/chat/sessions/{sid}"), 404, "not_found")
    assert_error(main.post_message(sid, "hello there"), 404, "not_found")

    assert main.http.delete(f"/api/datasets/{dataset_id}").status_code == 204
    assert_error(main.post_message(keep, "hello there"), 404, "not_found")
    assert_error(main.http.get(f"/api/datasets/{dataset_id}/chat/sessions"), 404, "not_found")
    assert_error(main.http.post(f"/api/datasets/{dataset_id}/chat/sessions", json={}), 404)
    assert primary.calls == []


def test_g28_failed_question_is_stored_as_failed(main, primary, fallback, ds):
    primary.script(answer("DROP TABLE orders"))
    fallback.script(answer("DROP TABLE orders"))
    sid = main.session_id(ds["orders"])
    s = main.ask(sid, "Please drop it")
    assert s.error["code"] == "sql_rejected"
    msgs = main.http.get(f"/api/chat/sessions/{sid}").json()["messages"]
    assert len(msgs) == 1 and msgs[0]["status"] == "failed"
    assert msgs[0]["error"]["code"] == "sql_rejected" and set(msgs[0]["error"]) == {"code",
                                                                                      "message"}
    assert msgs[0]["id"] == s.of("done")[0]["message_id"]


# ---------- G29 ----------


def test_g29_invented_number_is_flagged(main, primary, ds):
    primary.script(answer("SELECT COUNT(*) AS n FROM orders", "There are 987654 orders in total."))
    sid = main.session_id(ds["orders"])
    s = main.ask(sid, "How many orders?")
    assert s.answer, s.error
    assert s.answer["explanation"] is None and s.answer["explanation_flagged"] is True
    assert "987654" not in s.text
    assert s.answer["result"]["rows"] == [[120]]
    stored = main.http.get(f"/api/chat/sessions/{sid}").json()["messages"][0]
    assert stored["explanation"] is None and stored["explanation_flagged"] is True


@pytest.mark.parametrize("sql,explanation,question", [
    ("SELECT COUNT(*) AS n FROM orders", "Counts all 120 orders.", "How many orders?"),
    ("SELECT COUNT(*) AS n FROM orders", "Counts every order in the table.", "How many orders?"),
    ("SELECT region, COUNT(*) AS n FROM orders GROUP BY region ORDER BY n DESC LIMIT 3",
     "Shows the top 3 regions by order count.", "Top 3 regions"),
    ("SELECT COUNT(*) AS n FROM orders WHERE quantity > 5",
     "Counts orders with a quantity above 5.", "Orders with more than five items"),
])
def test_g29_honest_explanation_passes(sql, explanation, question, main, primary, ds):
    primary.script(answer(sql, explanation))
    s = main.ask(main.session_id(ds["orders"]), question)
    assert s.answer, s.error
    assert s.answer["explanation"] == explanation and s.answer["explanation_flagged"] is False


# ---------- G30 ----------

G30_CSV = [
    ("SELECT email AS contact FROM people", ["contact"]),
    ("SELECT lower(email) AS e FROM people", ["e"]),
    ("SELECT upper(email) || '' AS e2 FROM people", ["e2"]),
    ("SELECT substr(email, 1, 40) AS part FROM people", ["part"]),
    ("SELECT max(email) AS top FROM people", ["top"]),
    ("WITH x AS (SELECT email AS m FROM people) SELECT m FROM x", ["m"]),
    ("SELECT s.e FROM (SELECT email AS e FROM people) AS s", ["e"]),
    ("SELECT category AS v FROM people UNION ALL SELECT email FROM people", ["v"]),
    ("SELECT phone AS p, card AS c FROM people", ["p", "c"]),
    ("SELECT concat(category, ' ', email) AS mixed FROM people", ["mixed"]),
    ("SELECT CASE WHEN person_id > 0 THEN email END AS w FROM people", ["w"]),
    ("SELECT string_agg(email, ',') AS everyone FROM people", ["everyone"]),
]


@pytest.mark.parametrize("sql,masked", G30_CSV, ids=[f"q{i}" for i in range(len(G30_CSV))])
def test_g30_pii_masked_through_expressions(sql, masked, main, primary, ds):
    primary.script(answer(sql))
    s = main.ask(main.session_id(ds["people"]), "Show contacts")
    assert s.answer, s.error
    result = s.answer["result"]
    names = [c["name"] for c in result["columns"]]
    for col in masked:
        assert col in result["masked_columns"], (col, result["masked_columns"])
        i = names.index(col)
        for row in result["rows"]:
            assert row[i] is None or (isinstance(row[i], str) and row[i].startswith("[pii:")), row
    for needle in RESULT_NEEDLES:
        assert needle not in s.text, needle


def test_g30_select_star_masks_pii_keeps_other_columns(main, primary, ds):
    primary.script(answer("SELECT * FROM people ORDER BY person_id"))
    s = main.ask(main.session_id(ds["people"]), "Show everyone")
    assert s.answer, s.error
    result = s.answer["result"]
    names = [c["name"] for c in result["columns"]]
    assert {"email", "phone", "card"} <= set(result["masked_columns"]), result["masked_columns"]
    assert "category" not in result["masked_columns"]
    assert "person_id" not in result["masked_columns"]
    rows = result["rows"]
    assert [r[names.index("person_id")] for r in rows][:3] == [1, 2, 3]
    assert {r[names.index("category")] for r in rows} == set(CATEGORIES)
    for needle in RESULT_NEEDLES:
        assert needle not in s.text, needle


def test_g30_inline_email_and_card_scrubbed_in_results(main, primary, ds):
    """DECISIONS.md: emails and card numbers inside any emitted cell are replaced."""
    primary.script(answer("SELECT note FROM people"))
    s = main.ask(main.session_id(ds["people"]), "Show notes")
    assert s.answer, s.error
    for needle in ("inline.leak", "zqmail.test", "4111 1111", "4111111111111111"):
        assert needle not in s.text, needle
    assert any("Quillstone plain note" == r[0] for r in s.answer["result"]["rows"])


@pytest.mark.parametrize("sql,masked", [
    ("SELECT email AS x FROM customers", "x"),
    ("SELECT c.email FROM customers c JOIN sales s ON s.id = c.id", "email"),
    ("SELECT t.m FROM (SELECT lower(email) AS m FROM customers) t", "m"),
])
def test_g30_sqlite_pii_masked(sql, masked, main, primary, ds):
    primary.script(answer(sql))
    s = main.ask(main.session_id(ds["shop"]), "Customer emails")
    assert s.answer, s.error
    assert masked in s.answer["result"]["masked_columns"]
    assert "zq.planted" not in s.text and "zqmail" not in s.text


def test_g30_unprofiled_dataset_still_masked(main, primary):
    dataset_id = main.upload("people.csv", people_csv(), profile=False)
    primary.script(answer("SELECT email AS e, category FROM people"))
    s = main.ask(main.session_id(dataset_id), "Emails")
    assert s.answer, s.error
    assert "e" in s.answer["result"]["masked_columns"]
    for needle in RESULT_NEEDLES:
        assert needle not in s.text


# ---------- G31 ----------


def test_g31_fallback_gets_identical_messages_and_own_key(main, primary, fallback, ds):
    primary.script(http_error(500))
    fallback.script(answer("SELECT category, COUNT(*) AS n FROM people GROUP BY category"))
    sid = main.session_id(ds["people"], privacy_mode="schema_plus_samples", sample_rows=5)
    s = main.ask(sid, "People per category")
    assert s.answer, s.error
    assert s.answer["model"] == FALLBACK_MODEL
    assert primary.calls and fallback.calls
    p, f = primary.calls[0], fallback.calls[0]
    assert p.body["messages"] == f.body["messages"], "fallback got different messages"
    assert p.body.get("model") == PRIMARY_MODEL and f.body.get("model") == FALLBACK_MODEL
    for c in primary.calls:
        assert c.headers.get("authorization") == f"Bearer {PRIMARY_KEY}"
        assert FALLBACK_KEY not in c.raw + json.dumps(c.headers)
    for c in fallback.calls:
        assert c.headers.get("authorization") == f"Bearer {FALLBACK_KEY}"
        assert PRIMARY_KEY not in c.raw + json.dumps(c.headers)
    # LLM_THINKING=true on main: primary gets the switch, a fallback without
    # supports_thinking never does.
    assert "chat_template_kwargs" in p.body, sorted(p.body)
    assert all("chat_template_kwargs" not in c.body for c in fallback.calls)


def test_g31_thinking_switch_follows_config(fresh, primary, fallback):
    off = fresh(LLM_THINKING="false")
    dataset_id = off.upload("orders.csv", orders_csv())
    primary.script(answer("SELECT COUNT(*) AS n FROM orders"))
    assert off.ask(off.session_id(dataset_id), "How many orders?").answer
    assert primary.calls and all(
        c.body["chat_template_kwargs"] == {"enable_thinking": False} for c in primary.calls)

    env = llm_env(primary, fallback)
    fb = json.loads(env["LLM_FALLBACKS"])
    fb[0]["supports_thinking"] = True
    on = fresh(LLM_THINKING="true", LLM_FALLBACKS=json.dumps(fb), LLM_COOLDOWN_SECONDS=60)
    dataset_id = on.upload("orders.csv", orders_csv())
    primary.reset()
    primary.script(http_error(503))
    fallback.script(answer("SELECT COUNT(*) AS n FROM orders"))
    s = on.ask(on.session_id(dataset_id), "How many orders?")
    assert s.answer and s.answer["model"] == FALLBACK_MODEL, s.error
    assert all("chat_template_kwargs" in c.body for c in fallback.calls)


def test_g31_ping_uses_configured_primary_and_ignores_body(main, primary):
    primary.script(answer("SELECT 1 AS one"))
    r = main.http.post("/api/llm/ping", json={"prompt": "QPING-SECRET say hi",
                                              "base_url": "http://127.0.0.1:9/v1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["model"] == PRIMARY_MODEL
    assert isinstance(body["latency_ms"], (int, float))
    assert len(primary.calls) >= 1 and "QPING-SECRET" not in primary.bodies_text()


# ---------- G32 ----------


def generating_models(stream):
    return [d.get("model") for d in stream.of("status") if d.get("stage") == "generating"]


def test_g32_quota_fails_over_then_cools_down_then_recovers(fresh, primary, fallback):
    b = fresh(LLM_COOLDOWN_SECONDS=3)
    dataset_id = b.upload("orders.csv", orders_csv())
    primary.script(http_error(402, "quota exhausted"))
    fallback.script(answer("SELECT COUNT(*) AS n FROM orders"))
    s = b.ask(b.session_id(dataset_id), "How many orders?")
    assert s.answer, s.error
    assert s.answer["model"] == FALLBACK_MODEL
    assert FALLBACK_MODEL in generating_models(s), s.of("status")
    assert all(m for m in generating_models(s)), "generating status without model"
    first = len(primary.calls)
    assert 1 <= first <= 3

    s2 = b.ask(b.session_id(dataset_id), "How many orders now?")
    assert s2.answer and s2.answer["model"] == FALLBACK_MODEL, s2.error
    assert len(primary.calls) == first, "primary contacted during its cooldown"
    assert PRIMARY_MODEL not in generating_models(s2)

    time.sleep(3.5)
    primary.script(answer("SELECT COUNT(*) AS n FROM orders"))
    s3 = b.ask(b.session_id(dataset_id), "And after the cooldown?")
    assert s3.answer and s3.answer["model"] == PRIMARY_MODEL, (s3.answer, s3.error)


@pytest.mark.parametrize("failure", ["429", "500", "503", "timeout"])
def test_g32_primary_failure_fails_over_and_cools_down(failure, fresh, primary, fallback):
    b = fresh(LLM_COOLDOWN_SECONDS=60, LLM_TIMEOUT_SECONDS=2)
    dataset_id = b.upload("orders.csv", orders_csv())
    primary.script(slow(8) if failure == "timeout" else http_error(int(failure)))
    fallback.script(answer("SELECT COUNT(*) AS n FROM orders"))
    s = b.ask(b.session_id(dataset_id), "How many orders?")
    assert s.answer, s.error
    assert s.answer["model"] == FALLBACK_MODEL
    first = len(primary.calls)
    assert 1 <= first <= 3
    s2 = b.ask(b.session_id(dataset_id), "How many orders again?")
    assert s2.answer and s2.answer["model"] == FALLBACK_MODEL
    assert len(primary.calls) == first
    assert len(primary.calls) + len(fallback.calls) <= 6 + 6


def test_g32_all_providers_down_is_a_clean_error(fresh, primary, fallback, tmp_path):
    b = fresh(LLM_COOLDOWN_SECONDS=60)
    dataset_id = b.upload("orders.csv", orders_csv())
    primary.script(http_error(500))
    fallback.script(http_error(503))
    s = b.ask(b.session_id(dataset_id), "How many orders?")
    assert s.answer is None
    assert s.error == {"code": "model_unavailable", "message": UNAVAILABLE_MSG}, s.error
    total = len(primary.calls) + len(fallback.calls)
    assert 2 <= total <= 6, total

    s2 = b.ask(b.session_id(dataset_id), "Again?")
    assert s2.error["code"] == "model_unavailable"
    assert len(primary.calls) + len(fallback.calls) == total, "providers retried in cooldown"

    # Non-LLM features keep working.
    other = b.upload("people.csv", people_csv())
    assert b.http.get(f"/api/datasets/{other}/profile").status_code == 200
    assert b.http.get(f"/api/datasets/{other}/preview", params={"table": "people"}
                      ).status_code == 200
    assert b.http.get(f"/api/datasets/{dataset_id}").status_code == 200
    assert b.http.get("/health").status_code == 200
    assert_error(b.http.post("/api/llm/ping"), 503, "model_unavailable")


@pytest.mark.parametrize("status", [401, 403])
def test_g32_auth_error_is_not_failed_over(status, fresh, primary, fallback):
    b = fresh(LLM_COOLDOWN_SECONDS=60)
    dataset_id = b.upload("orders.csv", orders_csv())
    primary.script(http_error(status, "bad key"))
    fallback.script(answer("SELECT COUNT(*) AS n FROM orders"))
    s = b.ask(b.session_id(dataset_id), "How many orders?")
    assert s.answer is None
    assert s.error["code"] == "llm_auth_error", s.error
    assert fallback.calls == [], "auth failure silently failed over"
    assert 1 <= len(primary.calls) <= 3
    assert PRIMARY_KEY not in s.text
    r = b.http.post("/api/llm/ping")
    assert_error(r, 401, "llm_auth_error")
    assert PRIMARY_KEY not in r.text


def test_g32_fallback_auth_error_is_reported(fresh, primary, fallback):
    b = fresh(LLM_COOLDOWN_SECONDS=60)
    dataset_id = b.upload("orders.csv", orders_csv())
    primary.script(http_error(500))
    fallback.script(http_error(401, "bad key"))
    s = b.ask(b.session_id(dataset_id), "How many orders?")
    assert s.error and s.error["code"] == "llm_auth_error", s.error
    assert len(primary.calls) + len(fallback.calls) <= 6


# ---------- contract: SSE, ids, bodies, rate limit ----------


def test_contract_answer_and_stream_shape(main, primary, ds):
    primary.script(answer("SELECT region, COUNT(*) AS n FROM orders GROUP BY region",
                          "Counts orders per region.", {"type": "bar", "x": "region", "y": "n"}))
    s = main.ask(main.session_id(ds["orders"]), "Orders per region")
    assert s.answer, s.error
    assert s.stages[0] == "received" and "generating" in s.stages and "executing" in s.stages
    assert generating_models(s) == [PRIMARY_MODEL]
    a = s.answer
    assert set(a) == {"message_id", "sql", "explanation", "explanation_flagged", "chart_spec",
                      "result", "model", "attempts"}, set(a)
    assert is_uuid4(a["message_id"]) and a["model"] == PRIMARY_MODEL and a["attempts"] == 1
    r = a["result"]
    assert set(r) == {"columns", "rows", "row_count", "truncated", "elapsed_ms",
                      "masked_columns"}, set(r)
    assert [c["name"] for c in r["columns"]] == ["region", "n"]
    assert all(set(c) == {"name", "type"} for c in r["columns"])
    assert r["row_count"] == 4 and r["masked_columns"] == []
    assert isinstance(r["elapsed_ms"], (int, float))
    # The stream never carries prompt text or the raw model output.
    assert "<<<DATASET_SCHEMA" not in s.text and "usage" not in s.text
    system = primary.calls[0].texts()[0][1]
    assert len(system) < 20 or system[:80] not in s.text


def _session_routes(sid, did):
    return [("POST", f"/api/datasets/{did}/chat/sessions", {}),
            ("GET", f"/api/datasets/{did}/chat/sessions", None),
            ("GET", f"/api/chat/sessions/{sid}", None),
            ("DELETE", f"/api/chat/sessions/{sid}", None),
            ("POST", f"/api/chat/sessions/{sid}/messages", {"question": "hello there"})]


def test_contract_malformed_ids_422_unknown_ids_404(main, primary):
    for bad in ("not-a-uuid", "1' OR '1'='1", "%2e%2e"):
        for method, path, body in _session_routes(bad, bad):
            r = main.http.request(method, path, json=body)
            assert r.status_code in (404, 405, 422), (method, path, r.status_code)
    for method, path, body in _session_routes("not-a-uuid", "not-a-uuid"):
        assert_error(main.http.request(method, path, json=body), 422, "validation_error")
    for method, path, body in _session_routes(UNKNOWN_ID, UNKNOWN_ID):
        assert_error(main.http.request(method, path, json=body), 404, "not_found")
    assert primary.calls == []


def test_contract_question_validation(main, primary, ds):
    sid = main.session_id(ds["orders"])
    url = f"/api/chat/sessions/{sid}/messages"
    secret = "QLONG-9182"
    for body in ({"question": ""}, {"question": secret + "x" * 1001}, {}, {"question": 5},
                 {"question": None}, {"question": ["a"]}):
        r = main.http.post(url, json=body)
        assert_error(r, 422, "validation_error")
        assert secret not in r.text, "rejected input echoed back"
    assert_error(main.http.post(url, content=b"{", headers={"content-type": "application/json"}),
                 422)
    assert primary.calls == []
    primary.script(answer("SELECT COUNT(*) AS n FROM orders"))
    assert main.ask(sid, "q" * 1000).answer  # exactly the max length is fine


def test_contract_rate_limit_before_the_stream(strict, primary):
    dataset_id = strict.upload("orders.csv", orders_csv())
    primary.script(answer("SELECT COUNT(*) AS n FROM orders"))
    sid = strict.session_id(dataset_id)
    assert strict.ask(sid, "How many orders one?").answer
    assert strict.ask(sid, "How many orders two?").answer
    calls = len(primary.calls)
    r = strict.post_message(sid, "How many orders three?")
    assert_error(r, 429, "rate_limited")
    assert not r.headers.get("content-type", "").startswith("text/event-stream")
    assert len(primary.calls) == calls, "model called despite the rate limit"
    other = strict.session_id(dataset_id)  # the limit is per session
    assert strict.ask(other, "How many orders four?").answer
