"""Result masking (G30) and inline PII scrubbing (G11 gap, G26).

Query results run on the sample ``orders`` dataset, whose ``customer_email`` column
the profiler flags as email PII.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import sqlglot
from app.services import result_masking, sql_executor
from app.services.profiler import Profiler, _truncate, scrub_text
from app.services.sql_guard import guard_sql
from app.services.sql_types import Dialect

from .sql_cases import VALID, app_env, expand, make_sample_csv, make_sample_sqlite

EMAIL = "[pii:email]"


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("masking")
    csv_path = make_sample_csv(tmp / "orders.csv")
    db_path = make_sample_sqlite(csv_path, tmp / "orders.db")
    with app_env(tmp) as e:
        e.csv_id = e.upload("orders.csv", csv_path.read_bytes())  # type: ignore[attr-defined]
        e.sqlite_id = e.upload("orders.db", db_path.read_bytes())  # type: ignore[attr-defined]
        yield e


def _run(env, sql, dialect=Dialect.DUCKDB, dataset_id=None, max_rows=1000):
    dataset_id = dataset_id or (env.csv_id if dialect == Dialect.DUCKDB else env.sqlite_id)
    q = guard_sql(sql, dialect=dialect, allowed_tables=env.tables(dataset_id), max_rows=max_rows)
    return sql_executor.execute_query(
        dataset_id, q, timeout_seconds=10, memory_limit_mb=256, settings=env.settings
    )


def _col(result, name):
    i = [c.name for c in result.columns].index(name)
    return [row[i] for row in result.rows]


BOTH = [Dialect.DUCKDB, Dialect.SQLITE]

# (sql, masked output columns, unmasked output columns)
MASKED_CASES = [
    ("SELECT customer_email FROM orders", ["customer_email"], []),
    ("SELECT customer_email AS e, region FROM orders", ["e"], ["region"]),
    ("SELECT UPPER(customer_email) AS x FROM orders", ["x"], []),
    ("SELECT region || '-' || customer_email AS k FROM orders", ["k"], []),
    ("SELECT SUBSTR(customer_email, 1, 3) AS p FROM orders", ["p"], []),
    (
        "SELECT CASE WHEN quantity > 3 THEN customer_email ELSE 'n/a' END AS c FROM orders",
        ["c"],
        [],
    ),
    ("SELECT COALESCE(customer_email, region) AS c FROM orders", ["c"], []),
    ("SELECT o.customer_email FROM orders AS o", ["customer_email"], []),
    ("SELECT MAX(customer_email) AS m, MIN(customer_email) AS n FROM orders", ["m", "n"], []),
    ("WITH c AS (SELECT customer_email AS m FROM orders) SELECT m FROM c", ["m"], []),
    (
        "WITH a AS (SELECT customer_email AS m, region FROM orders), "
        "b AS (SELECT m AS z, region FROM a) SELECT z, region FROM b",
        ["z"],
        ["region"],
    ),
    ("SELECT t.e FROM (SELECT customer_email AS e FROM orders) AS t", ["e"], []),
    ("SELECT * FROM (SELECT * FROM orders) AS s", ["customer_email"], ["region", "order_id"]),
    ("SELECT * FROM orders", ["customer_email"], ["order_id", "notes", "category"]),
    ("SELECT region FROM orders UNION ALL SELECT customer_email FROM orders", ["region"], []),
    ("SELECT customer_email FROM orders UNION SELECT region FROM orders", ["customer_email"], []),
    ("SELECT (SELECT MAX(customer_email) FROM orders) AS m", ["m"], []),
    (
        "SELECT region, GROUP_CONCAT(customer_email) AS emails FROM orders GROUP BY region",
        ["emails"],
        ["region"],
    ),
    (
        "SELECT a.customer_email AS x FROM orders a JOIN orders b ON a.order_id = b.order_id",
        ["x"],
        [],
    ),
    ("SELECT region, COUNT(DISTINCT customer_email) AS n FROM orders GROUP BY region", [], ["n"]),
    ("SELECT COUNT(customer_email) AS n, COUNT(*) AS m FROM orders", [], ["n", "m"]),
]


@pytest.mark.parametrize("dialect", BOTH)
@pytest.mark.parametrize(("sql", "masked", "clear"), MASKED_CASES)
def test_pii_is_masked_through_query_shapes(env, dialect, sql, masked, clear):
    r = _run(env, sql, dialect)
    assert r.row_count > 0
    for name in masked:
        assert name in r.masked_columns
        assert all(v == EMAIL for v in _col(r, name)), name
    for name in clear:
        assert name not in r.masked_columns
    assert "example.com" not in json.dumps(r.rows)


@pytest.mark.parametrize("dialect", BOTH)
def test_no_valid_query_leaks_an_email(env, dialect):
    for sql in expand(VALID, dialect.value):
        r = _run(env, sql, dialect)
        assert "example.com" not in json.dumps(r.rows), sql


def test_count_of_pii_column_is_a_number(env):
    r = _run(env, "SELECT COUNT(DISTINCT customer_email) AS n FROM orders")
    assert r.masked_columns == [] and isinstance(r.rows[0][0], int) and r.rows[0][0] > 400


def test_missing_profile_masks_everything_traced(env, monkeypatch):
    def _boom(self, force=False):
        raise RuntimeError("profile unavailable")

    monkeypatch.setattr(Profiler, "profile", _boom)
    r = _run(env, "SELECT region, quantity, COUNT(*) AS n FROM orders GROUP BY 1, 2")
    assert set(r.masked_columns) == {"region", "quantity"}
    assert all(v == "[pii:unchecked]" for v in _col(r, "region"))
    assert "n" not in r.masked_columns


def test_untraceable_column_is_masked():
    rows = [["a", 1], ["b", 2]]
    out, masked = result_masking.mask_rows(["x", "n"], rows, sources=[None, set()], hints={})
    assert masked == ["x"]
    assert [r[0] for r in out] == ["[pii:unchecked]", "[pii:unchecked]"]
    assert [r[1] for r in out] == [1, 2]


def test_unprofiled_column_counts_as_unchecked():
    out, masked = result_masking.mask_rows(
        ["c"], [["v"]], sources=[{("orders", "c")}], hints={("orders", "other"): "none"}
    )
    assert masked == ["c"] and out == [["[pii:unchecked]"]]


def test_hints_map_profile_columns_by_position():
    profile = SimpleNamespace(
        tables=[
            SimpleNamespace(
                name="t",
                columns=[
                    SimpleNamespace(name="stored a", pii_hint=SimpleNamespace(value="none")),
                    SimpleNamespace(name="stored b", pii_hint=SimpleNamespace(value="phone")),
                ],
            )
        ]
    )
    tables = [{"name": "t", "columns": [{"name": "a"}, {"name": "b"}, {"name": "c"}]}]
    hints = result_masking.hints_from_profile(profile, tables)
    assert hints == {("t", "a"): "none", ("t", "b"): "phone", ("t", "c"): "unchecked"}


def test_trace_falls_closed_when_cte_shadows_a_table():
    tables = [{"name": "orders", "columns": [{"name": "customer_email"}, {"name": "region"}]}]
    tree = sqlglot.parse_one(
        "WITH orders AS (SELECT region AS customer_email FROM orders) SELECT * FROM orders",
        read="duckdb",
    )
    assert result_masking.trace_sources(tree, Dialect.DUCKDB, tables) is None


def test_hostile_names_trace(env, tmp_path):
    import sqlite3

    db = tmp_path / "h.db"
    con = sqlite3.connect(db)
    con.execute('CREATE TABLE "x""y; DROP" ("e mail" TEXT, n INT)')
    con.executemany(
        'INSERT INTO "x""y; DROP" VALUES (?, ?)', [(f"user{i}@example.org", i) for i in range(20)]
    )
    con.commit()
    con.close()
    ds_id = env.upload("h.db", db.read_bytes())
    r = _run(env, 'SELECT e_mail, n FROM "x""y; DROP"', Dialect.SQLITE, dataset_id=ds_id)
    assert r.masked_columns == ["e_mail"]
    assert "example.org" not in json.dumps(r.rows)


def test_free_text_cells_are_scrubbed(env):
    notes = [
        "call +1 (415) 555-0132 today",
        "mail bob@corp.example or 98765-43210",
        "ssn 123-45-6789 on file",
        "card 4111 1111 1111 1111",
    ] + ["delivered on time with no issues"] * 30
    data = "id,notes\n" + "".join(f"{i},{n}\n" for i, n in enumerate(notes))
    ds_id = env.upload("notes.csv", data.encode())
    r = _run(env, "SELECT id, notes FROM notes ORDER BY id", dataset_id=ds_id)
    assert "notes" not in r.masked_columns
    text = json.dumps(r.rows)
    for raw in ("555-0132", "bob@corp", "98765-43210", "123-45-6789", "4111 1111"):
        assert raw not in text, raw
    assert "[pii:phone]" in text and "[pii:national_id_like]" in text
    assert "delivered on time with no issues" in text


# --------------------------------------------------------------------------- #
# Inline scrubber (shared with profiler _truncate)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text",
    [
        "+1 (415) 555-0132",
        "+91 98765 43210",
        "+44 20 7946 0958",
        "+14155550132",
        "(022) 2345-6789",
        "(415) 555-0132",
        "415-555-0132",
        "415.555.0132",
        "415 555 0132",
        "98765-43210",
        "98765 43210",
    ],
)
def test_inline_phone_numbers_are_scrubbed(text):
    out = scrub_text(f"call {text} now")
    assert out == "call [pii:phone] now"


@pytest.mark.parametrize(
    "text",
    [
        "123-45-6789",
        "123 45 6789",
        "1234 5678 9012",
        "1234-5678-9012",
        "QQ123456C",
        "QQ 12 34 56 C",
    ],
)
def test_inline_national_ids_are_scrubbed(text):
    assert scrub_text(f"id {text} ok") == "id [pii:national_id_like] ok"


@pytest.mark.parametrize(
    "text",
    [
        "2025-01-15",
        "2025-01-15 10:30:00",
        "15/01/2025",
        "10:30",
        "1234.56",
        "1,234,567.89",
        "192.168.1.10",
        "ORD-12345",
        "10-20 units",
        "2024-2025",
        "v1.2.3",
        "order 4155550132",  # unformatted: not detected (documented gap)
        "zip 94107",
        "qty 3 x 12.50",
    ],
)
def test_scrubber_leaves_ordinary_values(text):
    assert scrub_text(text) == text


def test_card_still_wins_over_national_id():
    assert scrub_text("4111-1111-1111-1111") == "[pii:card_like]"


def test_truncate_uses_new_patterns():
    assert _truncate("ring 415-555-0132") == "ring [pii:phone]"


def test_scrubber_is_fast_on_long_input():
    import time

    start = time.monotonic()
    for s in ("a" * 20000, "1" * 20000, "1-" * 10000, "+1 " * 7000, "@a." * 7000):
        scrub_text(s)
    assert time.monotonic() - start < 2
