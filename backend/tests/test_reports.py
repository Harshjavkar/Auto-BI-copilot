"""Phase 6: reports and exports (G41-G44, docs/contract/phase6.md)."""

from __future__ import annotations

import io
import json
import re
import threading
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from app.schemas.report import ReportItemOut, ReportOut
from app.services import report_export, sql_executor, sql_guard
from app.services.report_export import html_to_pdf, md_escape, to_html, to_markdown
from app.services.svg_charts import render_chart
from pypdf import PdfReader

from tests.chat_harness import Harness, assert_error
from tests.planted import planted_table
from tests.test_chat_engine import answer_json

MISSING = "00000000-0000-4000-8000-000000000000"
EVIL = '<img src=x onerror=alert(1)><a href="http://evil.test">x</a>'


@pytest.fixture
def r(h) -> Harness:
    """The chat harness with the real guard and executor."""
    h.guard, h.executor = sql_guard.guard_sql, sql_executor.execute_query
    return h


def ask(h: Harness, dataset_id: str, sql: str, chart: Any = None, question="Q?", text="Text."):
    h.llm.outputs = [answer_json(sql=sql, explanation=text, chart=chart)]
    _, events = h.ask(h.new_session(dataset_id)["id"], question)
    return next(d for name, d in events if name in ("answer", "error"))


def pin(h: Harness, dataset_id: str, **body):
    return h.c.post(f"/api/datasets/{dataset_id}/report/items", json=body)


def report(h: Harness, dataset_id: str) -> dict:
    res = h.c.get(f"/api/datasets/{dataset_id}/report")
    assert res.status_code == 200, res.text
    return res.json()


BY_CATEGORY = "SELECT category, COUNT(*) AS n FROM orders GROUP BY category ORDER BY category"
BAR = {"type": "bar", "x": "category", "y": "n"}


def pinned(h: Harness, count=1) -> tuple[str, list[str]]:
    dataset_id = h.upload()
    ids = []
    for i in range(count):
        a = ask(h, dataset_id, BY_CATEGORY, BAR, question=f"Question {i}")
        res = pin(h, dataset_id, kind="answer", message_id=a["message_id"])
        assert res.status_code == 201, res.text
        ids.append(res.json()["id"])
    return dataset_id, ids


# --- pinning -----------------------------------------------------------------------


def test_pin_answer_chart_and_insight(r):
    dataset_id = r.upload(planted_table(3)[0].decode(), "orders.csv")
    assert report(r, dataset_id) == {
        "dataset_id": dataset_id,
        "title": "Report on orders.csv",
        "items": [],
    }
    sql = "SELECT shop, COUNT(*) AS n FROM orders GROUP BY shop ORDER BY shop"
    a = ask(r, dataset_id, sql, {"type": "bar", "x": "shop", "y": "n"}, "Rows per shop?")
    item = pin(r, dataset_id, kind="answer", message_id=a["message_id"]).json()
    assert item["title"] == "Rows per shop?" and item["text"] == "Text."
    assert item["rows"] == a["result"]["rows"] and item["sql"] == a["sql"]
    assert item["chart_spec"] == a["chart_spec"] and "fake-model" in item["source"]
    assert pin(r, dataset_id, kind="chart", message_id=a["message_id"]).status_code == 201
    insight = r.c.get(f"/api/datasets/{dataset_id}/insights").json()["insights"][0]
    got = pin(r, dataset_id, kind="insight", insight_id=insight["id"]).json()
    assert got["text"] == insight["text"] and got["rows"] == insight["data"]["rows"]
    assert got["caveats"] == insight["caveats"] and got["sql"] is None
    assert [i["kind"] for i in report(r, dataset_id)["items"]] == ["answer", "chart", "insight"]


def test_notes_title_order_and_removal(r):
    dataset_id, (a, b, c) = pinned(r, 3)

    def order():
        return [i["id"] for i in report(r, dataset_id)["items"]]

    def move(item, direction):
        res = r.c.post(f"/api/report/items/{item}/move", json={"direction": direction})
        assert res.status_code == 200
        return [i["id"] for i in res.json()["items"]]

    assert order() == [a, b, c]
    assert move(c, "up") == [a, c, b]
    assert move(a, "up") == [a, c, b] and move(b, "down") == [a, c, b]
    assert move(a, "down") == [c, a, b] == order()
    assert r.c.patch(f"/api/report/items/{a}", json={"note": " My note "}).json()["note"] == (
        "My note"
    )
    renamed = r.c.patch(f"/api/datasets/{dataset_id}/report", json={"title": "Sales  review"})
    assert renamed.json()["title"] == "Sales review" == report(r, dataset_id)["title"]
    assert r.c.delete(f"/api/report/items/{a}").status_code == 204
    assert order() == [c, b]


def test_errors(r):
    dataset_id = r.upload()
    base = f"/api/datasets/{dataset_id}/report"
    for bad in (
        {},
        {"kind": "answer"},
        {"kind": "answer", "message_id": "x"},
        {"kind": "insight"},
        {"kind": "other"},
        {"kind": "answer", "message_id": MISSING, "rows": [[1]]},
    ):
        assert_error(r.c.post(f"{base}/items", json=bad), 422, "validation_error")
    assert_error(pin(r, dataset_id, kind="answer", message_id=MISSING), 404, "not_found")
    assert_error(pin(r, dataset_id, kind="insight", insight_id="nope"), 404, "not_found")
    assert_error(r.c.patch(base, json={"title": "  "}), 422, "validation_error")
    for export in ("export.md", "export.pdf"):
        assert_error(r.c.get(f"{base}/{export}"), 422, "report_empty")
    for call, path, body in (
        (r.c.patch, "", {"note": "n"}),
        (r.c.post, "/move", {"direction": "up"}),
    ):
        assert_error(call(f"/api/report/items/x{path}", json=body), 422, "validation_error")
        assert_error(call(f"/api/report/items/{MISSING}{path}", json=body), 404, "not_found")
    assert_error(r.c.get(f"/api/datasets/{MISSING}/report"), 404, "not_found")
    assert_error(r.c.get("/api/datasets/x/report"), 422, "validation_error")


def test_a_failed_question_or_missing_chart_cannot_be_pinned(r):
    dataset_id = r.upload()
    a = ask(r, dataset_id, BY_CATEGORY, None)
    assert_error(pin(r, dataset_id, kind="chart", message_id=a["message_id"]), 422, "cannot_pin")
    session = r.new_session(dataset_id)["id"]
    r.llm.outputs = ["nonsense"]
    r.ask(session)
    failed = r.c.get(f"/api/chat/sessions/{session}").json()["messages"][0]["id"]
    assert_error(pin(r, dataset_id, kind="answer", message_id=failed), 422, "cannot_pin")


def test_a_full_report_refuses_more(r, monkeypatch):
    dataset_id, _ = pinned(r, 1)
    monkeypatch.setattr("app.services.reports.MAX_ITEMS", 1)
    a = ask(r, dataset_id, BY_CATEGORY)
    assert_error(pin(r, dataset_id, kind="answer", message_id=a["message_id"]), 409, "report_full")


# --- G41 only pinned items, made by the server ---------------------------------------


def test_g41_only_pinned_items_are_exported(r):
    dataset_id, _ = pinned(r, 1)
    ask(r, dataset_id, "SELECT 4242 AS secret_total", question="Never pinned")
    text = r.c.get(f"/api/datasets/{dataset_id}/report/export.md").text
    assert "Question 0" in text and "Never pinned" not in text and "4242" not in text


def test_g41_reports_do_not_cross_datasets_and_are_deleted_with_them(r):
    dataset_id, (item,) = pinned(r, 1)
    other = r.upload()
    a = ask(r, dataset_id, BY_CATEGORY)
    assert_error(pin(r, other, kind="answer", message_id=a["message_id"]), 404, "not_found")
    assert report(r, other)["items"] == []
    assert r.c.delete(f"/api/datasets/{dataset_id}").status_code == 204
    assert_error(r.c.patch(f"/api/report/items/{item}", json={"note": "x"}), 404, "not_found")


# --- G42 PII -------------------------------------------------------------------------


def test_g42_pii_is_masked_everywhere(r, monkeypatch):
    dataset_id = r.upload()
    mail = "zq.planted1@zqmail.test"
    a = ask(
        r,
        dataset_id,
        f"SELECT email, category FROM orders WHERE email <> '{mail}'",
        question=f"Who is not {mail}?",
        text=f"Skips {mail}.",
    )
    item = pin(r, dataset_id, kind="answer", message_id=a["message_id"]).json()
    assert item["rows"][0][0] == "[pii:email]"
    assert "Personal data is masked in: email." in item["caveats"]
    r.c.patch(f"/api/report/items/{item['id']}", json={"note": f"Call {mail} or (415) 555-0132"})
    r.c.patch(f"/api/datasets/{dataset_id}/report", json={"title": f"For {mail}"})
    seen: list[str] = []
    monkeypatch.setattr("app.routers.reports.html_to_pdf", lambda html: seen.append(html) or b"x")
    markdown = r.c.get(f"/api/datasets/{dataset_id}/report/export.md").text
    r.c.get(f"/api/datasets/{dataset_id}/report/export.pdf")
    for text in (json.dumps(report(r, dataset_id)), markdown, seen[0]):
        assert "zqmail" not in text and "555-0132" not in text, text


# --- G43 escaping --------------------------------------------------------------------


def item(**changes) -> ReportItemOut:
    base: dict[str, Any] = {
        "id": "i",
        "kind": "answer",
        "title": "T",
        "source": "S",
        "columns": [{"name": "a", "type": "X"}, {"name": "b", "type": "X"}],
        "rows": [["x", 1], ["y", 2]],
        "row_count": 2,
        "chart_spec": {"type": "bar", "x": "a", "y": "b"},
        "created_at": "2026-12-28T10:00:00",
    }
    return ReportItemOut.model_validate({**base, **changes})


def evil_report() -> ReportOut:
    items = [
        item(
            title=EVIL,
            text=EVIL,
            note=EVIL,
            sql=EVIL,
            source=EVIL,
            caveats=[EVIL],
            columns=[{"name": EVIL, "type": EVIL}, {"name": f"b{EVIL}", "type": "X"}],
            rows=[[EVIL, 1], [f"2{EVIL}", 2]],
            chart_spec={"type": kind, "x": EVIL, "y": f"b{EVIL}", "series": EVIL},
        )
        for kind in ("bar", "line", "scatter", "pie")
    ]
    return ReportOut(dataset_id="d", title=EVIL, items=items)


def test_g43_html_and_svg_hold_no_tags_or_links_from_data():
    tags, attributes = set(), set()

    class Seen(HTMLParser):
        def handle_starttag(self, tag, attrs):
            tags.add(tag)
            attributes.update(k for k, _ in attrs)

    html = to_html(evil_report())
    Seen().feed(html)
    assert not tags & {"img", "a", "script", "iframe", "link", "object"}, tags
    assert not {a for a in attributes if a.startswith("on") or a in ("href", "src")}
    assert "svg" in tags and html.count("&lt;img src=x") >= 20


@pytest.mark.parametrize(
    "text",
    ["[x](http://e.test)", "http://e.test", "www.e.test", "<b>x</b>", "a|b", "# h", "`c`", "- x"],
)
def test_g43_markdown_text_is_literal(text):
    out = md_escape(text)
    plain = re.sub(r"\\(.)", "", out)  # what is left without the escaped characters
    assert not re.search(r"[\[\]()`|#<>*_]|://|www\.|^- ", plain), out
    assert "\n" not in md_escape("a\n# b")


def test_g43_markdown_tables_and_code_cannot_be_broken_out_of():
    sql = "SELECT 1 -- ```\n# not a heading"
    text = to_markdown(ReportOut(dataset_id="d", title="T", items=[item(sql=sql, rows=[["|", 1]])]))
    assert "````sql\n" in text and "\n````\n" in text and "| \\| | 1 |" in text
    assert "<img" not in to_markdown(evil_report()).replace("```sql\n" + EVIL, "")


# --- charts --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "rows"),
    [
        ({"type": "bar", "x": "a", "y": "b"}, [["x", -5], [None, 0], ["z", None]]),
        ({"type": "bar", "x": "a", "y": "b"}, [[f"c{i}", i] for i in range(80)]),
        ({"type": "bar", "x": "a", "y": "b", "series": "s"}, [["x", 1, "p"], ["x", 2, "q"]]),
        ({"type": "line", "x": "a", "y": "b"}, [["2025-02", 2], ["2025-01", 1]]),
        ({"type": "line", "x": "a", "y": "b"}, [["2025-Q1", 2], ["2025-Q2", 2]]),
        ({"type": "line", "x": "a", "y": "b"}, [["2025-01-01T10:00:00", 1e9], [None, 5]]),
        ({"type": "scatter", "x": "a", "y": "b"}, [[1, 1], [1, 1]]),
        ({"type": "scatter", "x": "a", "y": "b"}, [[1e-9, 1e12], [2, None]]),
        ({"type": "histogram", "x": "a"}, [[1], [1], [None]]),
        ({"type": "histogram", "x": "a"}, [[i / 7] for i in range(100)]),
        ({"type": "pie", "x": "a", "y": "b"}, [["x", 1], ["y", 3], ["z", 0]]),
    ],
)
def test_charts_draw_finite_shapes_inside_the_picture(spec, rows):
    svg = render_chart(spec, ["a", "b", "s"], rows)
    assert svg and "nan" not in svg and "inf" not in svg
    height = float(re.search(r'viewBox="0 0 660 (\d+)"', svg)[1])  # type: ignore[index]
    for name, limit in (("x", 660), ("cx", 660), ("y", height), ("cy", height)):
        for value in re.findall(rf' {name}="([-\d.]+)"', svg):
            assert 0 <= float(value) <= limit + 1, (name, value)


def test_no_chart_when_there_is_nothing_to_draw():
    for spec in (None, {"type": "table"}, {"type": "bar", "x": "nope", "y": "b"}):
        assert render_chart(spec, ["a", "b"], [["x", 1]]) is None
    assert not render_chart({"type": "bar", "x": "a", "y": "b"}, ["a", "b"], [["x", None]])


# --- PDF -----------------------------------------------------------------------------


def pdf_text(pdf: bytes) -> str:
    return " ".join(" ".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages).split())


def test_pdf_with_several_charts(r):
    dataset_id = r.upload(planted_table(3)[0].decode(), "orders.csv")
    month = "SELECT strftime(sold_on, '%Y-%m') AS month, AVG(pace) AS pace FROM orders GROUP BY 1"
    for question, sql, chart in (
        ("Rows per shop?", "SELECT shop, COUNT(*) AS n FROM orders GROUP BY shop", "bar"),
        ("Pace per month?", month, "line"),
        ("Every row?", "SELECT plain, skewed FROM orders", "scatter"),
    ):
        columns = re.findall(r"AS (\w+)", sql)
        x, y = {"bar": ("shop", "n"), "scatter": ("plain", "skewed")}.get(chart, columns)
        a = ask(r, dataset_id, sql, {"type": chart, "x": x, "y": y}, question)
        assert a["chart_spec"]["type"] == chart
        assert pin(r, dataset_id, kind="answer", message_id=a["message_id"]).status_code == 201
    first = report(r, dataset_id)["items"][0]
    r.c.patch(f"/api/report/items/{first['id']}", json={"note": "Größe ≥ 5 – ok"})
    res = r.c.get(f"/api/datasets/{dataset_id}/report/export.pdf")
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "application/pdf"
    assert res.headers["content-disposition"] == 'attachment; filename="report.pdf"'
    text = pdf_text(res.content)
    for part in ("Report on orders.csv", "Rows per shop?", "Pace per month?", "Größe ≥ 5 – ok"):
        assert part in text, part
    assert "first 50 of 600 rows" in text and f"{first['rows'][0][1]}" in text
    assert text.index("Rows per shop?") < text.index("Pace per month?") < text.index("Every row?")


def test_g44_pdf_has_no_scripts_network_or_files(tmp_path):
    hits: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    secret = tmp_path / "secret.html"
    secret.write_text("TOP-SECRET-7731", encoding="utf-8")
    base = f"http://127.0.0.1:{server.server_port}"
    # Raw HTML straight to the renderer, as if escaping had failed.
    pdf = html_to_pdf(
        f'<p id="p">plain</p><img src="{base}/img"><iframe src="{base}/frame"></iframe>'
        f'<link rel="stylesheet" href="{base}/css"><iframe src="{secret.as_uri()}"></iframe>'
        f'<object data="{secret.as_uri()}"></object><meta http-equiv="refresh" content="0;{base}/r">'
        f"<script>document.getElementById('p').textContent='SCRIPT-RAN';fetch('{base}/js')</script>"
    )
    server.shutdown()
    text = pdf_text(pdf)
    assert "plain" in text and "SCRIPT-RAN" not in text and "TOP-SECRET" not in text
    assert hits == []


def test_pdf_failure_is_a_clean_503(r, monkeypatch):
    dataset_id, _ = pinned(r, 1)

    def broken():
        raise RuntimeError("C:\\secret\\path")

    monkeypatch.setattr("playwright.sync_api.sync_playwright", broken)
    res = r.c.get(f"/api/datasets/{dataset_id}/report/export.pdf")
    assert_error(res, 503, "pdf_unavailable")
    assert "secret" not in res.text and report_export.PDF_TIMEOUT_MS > 0
