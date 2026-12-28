"""Phase 2 regression tests: PII in previews, status codes, error shape, CORS."""

from __future__ import annotations

import os

import pytest
from app.main import create_app
from app.services.llm import LLMClient
from fastapi.testclient import TestClient

from .test_profiling import (  # noqa: F401
    _first_table,
    _make_app,
    _profile,
    _upload_csv,
    client,
)

UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"
ID_ROUTES = [
    ("GET", "/api/datasets/{}"),
    ("DELETE", "/api/datasets/{}"),
    ("GET", "/api/datasets/{}/profile"),
    ("POST", "/api/datasets/{}/profile/refresh"),
    ("GET", "/api/datasets/{}/preview?table=t"),
]


def _preview(c, dataset_id, **params):
    params = {"table": _first_table(c, dataset_id), **params}
    return c.get(f"/api/datasets/{dataset_id}/preview", params=params)


def _assert_error(r, status, code):
    assert r.status_code == status, r.text
    body = r.json()
    assert set(body) == {"error"}, body
    assert set(body["error"]) == {"code", "message"}, body
    assert body["error"]["code"] == code


# --- PII never leaves through a preview or a profile -----------------------


def test_preview_masks_pii_before_any_profile_request(client):  # noqa: F811
    c, _, _ = client
    rows = [[i, f"zz{i}@example.com"] for i in range(20)]
    dataset_id = _upload_csv(c, ["id", "email"], rows)
    r = _preview(c, dataset_id)  # no /profile call first
    assert r.status_code == 200, r.text
    assert "@example.com" not in r.text
    assert r.json()["rows"][0] == ["0", "[pii:email]"]


def test_preview_masks_columns_the_profile_did_not_cover(tmp_path):
    app, _ = _make_app(tmp_path, PROFILE_MAX_COLUMNS=1)
    with TestClient(app) as c:
        dataset_id = _upload_csv(c, ["id", "secret"], [[1, "a"], [2, "b"]])
        assert _preview(c, dataset_id).json()["rows"] == [
            ["1", "[pii:unchecked]"],
            ["2", "[pii:unchecked]"],
        ]


@pytest.mark.parametrize(
    "header,values,needle",
    [
        ("email", ["zz1@example.com"] * 3, "zz1@"),  # constant column
        ("e-mail addr!", ["zz1@example.com", "zz2@example.com"], "zz1@"),  # renamed column
        ("mobile", [9876543210, 9876543211, 9876543212], "9876543210"),  # numeric min/max
        ("note", ["call zz1@example.com now", "hello", "world"], "zz1@"),  # inside free text
        ("memo", ["4111 1111 1111 1111", "hello", "world"], "4111"),
    ],
)
def test_no_raw_pii_in_profile_or_preview(client, header, values, needle):  # noqa: F811
    c, _, _ = client
    rows = [[v, i] for i, v in enumerate(values)]
    dataset_id = _upload_csv(c, [header, "n"], rows)
    preview = _preview(c, dataset_id)
    assert preview.status_code == 200, preview.text
    assert needle not in preview.text
    assert needle not in str(_profile(c, dataset_id))


def test_ordinary_values_are_not_masked(client):  # noqa: F811
    c, _, _ = client
    rows = [["2025-01-01", "0.1234567890123456", "North"], ["2025-02-01", "2.5", "South"]]
    dataset_id = _upload_csv(c, ["day", "ratio", "region"], rows)
    assert "[pii:" not in _preview(c, dataset_id).text


# --- Files that upload must also profile and preview -----------------------


@pytest.mark.parametrize(
    "data,expected",
    [
        (b"a!,100% ok,a\n1,2,3\n4,5,6\n", ["1", "2", "3"]),
        (b"a,,a,1col\n1,2,3,4\n5,6,7,8\n", ["1", "2", "3", "4"]),
        ("city,n\nM\u00fcnchen,1\nK\u00f6ln,2\n".encode("latin-1"), ["M\u00fcnchen", "1"]),
        (b"\xef\xbb\xbfcity,n\nPune,1\nDelhi,2\n", ["Pune", "1"]),
        (b"a,b\r1,2\r3,4\r", ["1", "2"]),
        # A text value far below DuckDB's default type-sniffing sample.
        (b"a,b\n" + b"1,2\n" * 30_000 + b"x,3\n", ["1", "2"]),
    ],
)
def test_awkward_csv_profiles_and_previews(client, data, expected):  # noqa: F811
    c, _, _ = client
    r = c.post("/api/datasets", files={"file": ("Q3 sales.report.csv", data, "text/csv")})
    dataset_id = r.json()["id"]
    detail_table = c.get(f"/api/datasets/{dataset_id}").json()["schema"]["tables"][0]
    profile_table = _profile(c, dataset_id)["tables"][0]
    preview = _preview(c, dataset_id)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["rows"][0] == expected
    # Detail, profile and preview agree on table name, column names and order.
    assert detail_table["name"] == profile_table["name"] == body["table"]
    assert [col["name"] for col in detail_table["columns"]] == body["columns"]
    assert len(profile_table["columns"]) == len(body["columns"])


@pytest.mark.parametrize(
    "data,code",
    [(b"\x00\x01", "invalid_content"), (b"a,b\n1,2\n", "parse_error")],
)
def test_rejected_csv_leaves_no_folder(client, monkeypatch, data, code):  # noqa: F811
    import duckdb
    from app.services import dataset as dataset_service

    c, settings, _ = client
    if code == "parse_error":  # DuckDB accepts nearly any text, so force the failure

        def fail(*args, **kwargs):
            raise duckdb.InvalidInputException("bad row: secret-value")

        monkeypatch.setattr(dataset_service, "_apply_column_names", fail)
    r = c.post("/api/datasets", files={"file": ("a.csv", data, "text/csv")})
    _assert_error(r, 422, code)
    assert "secret-value" not in r.text
    assert os.listdir(os.path.join(settings.DATA_DIR, "datasets")) == []


def test_deleted_dataset_leaves_the_list(client):  # noqa: F811
    c, _, _ = client
    keep, gone = (_upload_csv(c, ["id"], [[1], [2]]) for _ in range(2))
    assert c.delete(f"/api/datasets/{gone}").status_code == 204
    assert [d["id"] for d in c.get("/api/datasets").json()["datasets"]] == [keep]


# --- Status codes and error shape ------------------------------------------


@pytest.mark.parametrize("method,path", ID_ROUTES)
def test_malformed_id_is_422_and_unknown_id_is_404(client, method, path):  # noqa: F811
    c, _, _ = client
    _assert_error(c.request(method, path.format("not-a-uuid")), 422, "validation_error")
    _assert_error(c.request(method, path.format(UNKNOWN_ID)), 404, "not_found")


def test_framework_errors_use_the_standard_shape(client):  # noqa: F811
    c, _, _ = client
    dataset_id = _upload_csv(c, ["id"], [[1], [2]])
    preview = f"/api/datasets/{dataset_id}/preview"
    _assert_error(c.get(preview), 422, "validation_error")
    _assert_error(c.post("/api/datasets"), 422, "validation_error")
    _assert_error(c.get("/api/nope"), 404, "not_found")
    _assert_error(c.put("/api/datasets"), 405, "method_not_allowed")
    r = c.get(preview, params={"table": "data", "limit": "zz-secret"})
    _assert_error(r, 422, "validation_error")
    assert "zz-secret" not in r.text  # rejected input is not echoed


def test_llm_ping_failure_uses_the_standard_shape(client):  # noqa: F811
    from app.core.errors import LLMError
    from app.routers.llm import get_llm_client

    class Failing(LLMClient):
        async def complete(self, messages, *, thinking, temperature, max_tokens):
            raise LLMError("LLM request failed after retries")

    c, _, _ = client
    c.app.dependency_overrides[get_llm_client] = Failing
    _assert_error(c.post("/api/llm/ping"), 502, "llm_error")


# --- CORS ------------------------------------------------------------------


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_cors_allows_only_the_local_frontend(tmp_path, method):
    _, settings = _make_app(tmp_path)
    with TestClient(create_app(settings)) as c:
        for origin, allowed in [
            ("http://localhost:3000", True),
            ("http://evil.example", False),
            ("http://localhost:3000.evil.example", False),
            ("null", False),
        ]:
            preflight = c.options(
                "/api/datasets",
                headers={"Origin": origin, "Access-Control-Request-Method": method},
            )
            simple = c.get("/health", headers={"Origin": origin})
            for r in (preflight, simple):
                header = r.headers.get("access-control-allow-origin")
                assert header == (origin if allowed else None), (origin, header)


# --- Identifier threshold (95% unique) -------------------------------------


@pytest.mark.parametrize("unique,is_identifier", [(89, 0), (90, 0), (94, 0), (95, 1), (96, 1)])
def test_identifier_uniqueness_boundary(client, unique, is_identifier):  # noqa: F811
    c, _, _ = client
    rows = [[min(i, unique), i % 7] for i in range(1, 101)]  # exactly `unique` distinct ids
    profile = _profile(c, _upload_csv(c, ["order_id", "n"], rows))
    col = profile["tables"][0]["columns"][0]
    assert col["distinct_count"] == unique
    assert (col["semantic_type"] == "identifier") == bool(is_identifier)
