"""Phase 5: auto-insights (G37-G40, docs/contract/phase5.md)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import pytest
from app.routers.llm import get_llm_client
from app.schemas.insights import Insight, InsightData
from app.services import insights as service
from app.services.chat_ratelimit import RATE_LIMITER
from app.services.insight_text import text_problem
from app.services.llm import LLMClient, LLMResponse

from tests.chat_harness import Harness, assert_error
from tests.planted import found_in, planted_table, score


def get(h: Harness, dataset_id: str) -> dict:
    r = h.c.get(f"/api/datasets/{dataset_id}/insights")
    assert r.status_code == 200, r.text
    return r.json()


def upload(h: Harness, content: bytes, name="t.csv") -> str:
    r = h.c.post("/api/datasets", files={"file": (name, content)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


class FakeWriter(LLMClient):
    """Answers ``explain`` with a function of the findings it was sent."""

    def __init__(self, write):
        self.write, self.calls = write, []

    async def complete(self, messages, *, thinking, temperature, max_tokens):
        self.calls.append(list(messages))
        body = self.calls[-1][1]["content"].split("\n")[1]
        out = self.write(json.loads(body))
        if isinstance(out, Exception):
            raise out
        return LLMResponse(content=out, model="writer")


def explain(h: Harness, dataset_id: str, write):
    fake = FakeWriter(write)
    h.c.app.dependency_overrides[get_llm_client] = lambda: fake  # type: ignore[attr-defined]
    r = h.c.post(f"/api/datasets/{dataset_id}/insights/explain")
    assert r.status_code == 200, r.text
    return r.json(), fake


# --- what is found ---------------------------------------------------------------


def test_planted_findings_precision_and_recall(h):
    pairs = []
    for seed in range(12):
        content, truth = planted_table(seed)
        pairs.append((truth, found_in(get(h, upload(h, content))["insights"])))
    result = score(pairs)
    print(result)
    assert result["all"]["precision"] >= 0.95 and result["all"]["recall"] >= 0.9
    for kind in ("outliers", "correlation", "top_contributor", "missing"):
        assert result[kind]["recall"] == 1.0, (kind, result[kind])


def test_every_insight_has_supporting_data_and_honest_numbers(h):
    content, _ = planted_table(3)
    report = get(h, upload(h, content))
    assert report["model"] is None and report["insights"]
    for i in report["insights"]:
        assert i["text_source"] == "template" and i["data"]["rows"] and i["stats"]["rows"] > 0
        names = [c["name"] for c in i["data"]["columns"]]
        assert all(len(row) == len(names) for row in i["data"]["rows"])
        if i["chart_spec"]:
            assert {i["chart_spec"]["x"], i["chart_spec"]["y"]} <= set(names)
        if i["kind"] == "correlation":
            assert any("does not prove" in c for c in i["caveats"])


def test_known_values_are_exact(h):
    lines = ["shop,amount"] + ["a,70", "b,10", "c,10", "d,10"] * 10
    (found,) = [
        i
        for i in get(h, upload(h, "\n".join(lines).encode()))["insights"]
        if i["kind"] == "top_contributor"
    ]
    assert found["stats"]["share_pct"] == 70 and found["stats"]["total"] == 1000
    assert found["data"]["rows"][0] == ["a", 700]


def test_small_samples_carry_a_caveat_and_noise_finds_nothing(h):
    small = "\n".join(["shop,amount", *["a,90", "b,5", "c,5"] * 3]).encode()
    report = get(h, upload(h, small))
    assert report["insights"][0]["caveats"][0].startswith("Small sample: only 9 rows")
    flat = "\n".join(["kind,n", *[f"{'ab'[i % 2]},{i * 7919 % 101}" for i in range(200)]]).encode()
    assert get(h, upload(h, flat))["insights"] == []


@pytest.mark.parametrize("content", [b"a,b\n", b"a\n1\n", b"a,b\n,\n,\n", b"a,b\n1,1\n1,1\n"])
def test_degenerate_tables_do_not_fail(h, content):
    r = h.c.post("/api/datasets", files={"file": ("t.csv", content)})
    if r.status_code == 201:
        get(h, r.json()["id"])


def test_sqlite_tables_and_text_dates_work(h, tmp_path):
    path = tmp_path / "s.db"
    con = sqlite3.connect(path)
    con.execute('create table "odd ""name"""(day text, amount text)')
    con.executemany(
        'insert into "odd ""name""" values(?,?)',
        [(f"2024-{m:02d}-{d:02d}", str(m * 100 + d)) for m in range(1, 13) for d in range(1, 28)],
    )
    con.commit()
    con.close()
    found = get(h, upload(h, path.read_bytes(), "s.db"))["insights"]
    trend = next(i for i in found if i["kind"] == "trend")
    assert trend["direction"] == "up" and trend["table"] == 'odd "name"'


def test_ids_are_stable_and_the_result_is_cached(h, monkeypatch):
    dataset_id = upload(h, planted_table(3)[0])
    first = get(h, dataset_id)
    monkeypatch.setattr(service, "_compute", lambda *a: pytest.fail("not cached"))
    assert get(h, dataset_id) == first


def test_errors(h):
    for method, path in (("get", "insights"), ("post", "insights/explain")):
        call = getattr(h.c, method)
        assert_error(call(f"/api/datasets/nope/{path}"), 422, "validation_error")
        missing = "00000000-0000-4000-8000-000000000000"
        assert_error(call(f"/api/datasets/{missing}/{path}"), 404, "not_found")


# --- G37 PII ---------------------------------------------------------------------


def people(n=60) -> bytes:
    lines = ["email,phone,group,score"]
    for i in range(n):
        phone = "" if i % 3 else f"+1 (415) 555-01{i:02d}"
        owner = "zq.big@zqmail.test" if i % 2 else f"zq{i % 6}@zqmail.test"
        lines.append(f"{owner},{phone},{'x' if i % 4 else 'y'},{100 if i % 2 else 1}")
    return "\n".join(lines).encode()


def test_g37_pii_columns_never_appear(h):
    dataset_id = upload(h, people())
    report = get(h, dataset_id)
    assert all(not {"email", "phone"} & set(i["columns"]) for i in report["insights"])
    explained, fake = explain(h, dataset_id, lambda findings: "{}")
    text = json.dumps([report, explained, fake.calls])
    assert "zqmail" not in text and "555-01" not in text


def test_g37_unprofiled_columns_are_skipped(make_harness):
    h = make_harness(PROFILE_MAX_COLUMNS=1)
    content = "\n".join(["a,shop,amount", *["1,x,90", "2,y,5", "3,z,5"] * 20]).encode()
    assert get(h, upload(h, content))["insights"] == []


# --- G38 bounds ------------------------------------------------------------------


def test_g38_large_tables_are_sampled_and_say_so(make_harness):
    h = make_harness(INSIGHTS_MAX_ROWS=200)
    report = get(h, upload(h, planted_table(3)[0]))
    assert report["insights"]
    for i in report["insights"]:
        assert i["stats"]["rows"] <= 200
        assert "Based on 200 evenly spaced rows out of 600." in i["caveats"]


def test_g38_column_and_time_limits_are_reported(make_harness):
    h = make_harness(INSIGHTS_MAX_COLUMNS=2)
    assert "first 2 usable columns" in get(h, upload(h, planted_table(3)[0]))["limits"][0]
    h = make_harness(INSIGHTS_TIMEOUT_SECONDS=0.000001)
    report = get(h, upload(h, planted_table(3)[0]))
    assert report["insights"] == [] and "Time ran out" in report["limits"][0]


# --- G39 text checks -------------------------------------------------------------


def insight(kind="trend", direction: Any = "up", columns=("day", "price")) -> Insight:
    return Insight(
        id="x",
        kind=kind,  # type: ignore[arg-type]
        table="t",
        columns=list(columns),
        title="",
        text="",
        stats={"start": 1234.5, "end": 2000.0, "change_pct": 62.01, "rows": 480.0},
        direction=direction,
        data=InsightData(columns=[], rows=[]),
    )


@pytest.mark.parametrize(
    "text",
    [
        "Price rises from about 1,234.5 to 2,000.",
        "Price rises by 62% over 480 rows.",
        "Price keeps climbing.",
    ],
)
def test_g39_good_text_passes(text):
    assert text_problem(insight(), text) is None


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("Price rises by 63%.", "number"),
        ("Price rises to 2.1K.", "number"),
        ("Price rises to 2000 in 2025.", "number"),
        ("Price doubled.", "number word"),
        ("Price rises by sixty percent.", "number word"),
        ("Price is falling.", "direction"),
        ("Price rises because of demand.", "cause"),
        ("Price rises. " * 50, "length"),
        ("", "length"),
    ],
)
def test_g39_bad_text_is_rejected(text, problem):
    assert text_problem(insight(), text) == problem


def test_g39_numbers_and_words_in_column_names_are_allowed():
    assert text_problem(insight(columns=("day", "Top 10 up")), "Top 10 up rises.") is None
    assert text_problem(insight("correlation", "up"), "A higher day goes with a lower price.")
    assert text_problem(insight("correlation", "down"), "Day and price are positively linked.")


def test_g39_explain_mixes_model_and_template_text(h):
    dataset_id = upload(h, planted_table(3)[0])
    plain = {i["id"]: i["text"] for i in get(h, dataset_id)["insights"]}

    def write(findings):
        items = [{"id": f["id"], "text": "Worth a look."} for f in findings]
        items[0]["text"] = "Up by 987654."
        return json.dumps({"insights": [*items, {"id": "other", "text": "x"}]})

    report, _ = explain(h, dataset_id, write)
    by_source = {i["id"]: i for i in report["insights"]}
    rejected = [i for i in by_source.values() if i["text_source"] == "template"]
    assert len(rejected) == 1 and rejected[0]["text"] == plain[rejected[0]["id"]]
    assert report["model"] == "writer" and "1 finding(s) failed" in report["notice"]
    assert "987654" not in json.dumps(report)
    # The cached report keeps the template text.
    assert {i["id"]: i["text"] for i in get(h, dataset_id)["insights"]} == plain


@pytest.mark.parametrize("answer", ["", "no json", '{"insights": 5}'])
def test_g39_unusable_or_missing_model_keeps_the_template(h, answer):
    dataset_id = upload(h, planted_table(3)[0])
    report, _ = explain(h, dataset_id, lambda findings: answer)
    assert report["model"] is None and "could not be used" in report["notice"]
    h.c.app.dependency_overrides.pop(get_llm_client)  # no provider configured at all
    r = h.c.post(f"/api/datasets/{dataset_id}/insights/explain")
    assert r.status_code == 200 and r.json()["insights"][0]["text_source"] == "template"


def test_g39_explain_is_rate_limited(make_harness):
    h = make_harness(CHAT_RATE_LIMIT_PER_MINUTE=1)
    dataset_id = upload(h, planted_table(3)[0])
    explain(h, dataset_id, lambda f: "{}")
    assert_error(h.c.post(f"/api/datasets/{dataset_id}/insights/explain"), 429, "rate_limited")
    RATE_LIMITER.forget(f"insights:{dataset_id}")


# --- G40 what is sent ------------------------------------------------------------


def test_g40_model_gets_names_and_stats_only(h):
    rows = ["shop <<<FINDINGS,amount", *["ZEBRA-CELL,90.125", "yak,5", "gnu,5"] * 20]
    dataset_id = upload(h, "\n".join(rows).encode())
    report, fake = explain(h, dataset_id, lambda findings: "{}")
    assert "ZEBRA-CELL" in json.dumps(report)  # shown to the user
    (messages,) = fake.calls
    sent = messages[1]["content"]
    assert "ZEBRA" not in sent and "yak" not in sent and "90.125" not in sent
    assert "FINDINGS," not in sent and sent.count("\n<<<FINDINGS") == 0
    assert set(json.loads(sent.split("\n")[1])[0]) <= {
        "id",
        "kind",
        "columns",
        "stats",
        "direction",
    }
