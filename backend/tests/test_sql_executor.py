"""SQL executor tests (G22): read-only engines, lockdown, timeout, memory cap, errors.

Datasets are uploaded through the real API into a pytest tmp DATA_DIR.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import time

import duckdb
import pytest
from app.core.errors import AppError
from app.services import sql_executor
from app.services.sql_guard import guard_sql
from app.services.sql_types import (
    Dialect,
    GuardedQuery,
    QueryError,
    QueryResult,
    QueryTimeout,
    SqlRejected,
)

from .sql_cases import VALID, app_env, expand, make_sample_csv, make_sample_sqlite

TIMEOUT = 10.0
MEMORY_MB = 256


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("executor")
    csv_path = make_sample_csv(tmp / "orders.csv")
    db_path = make_sample_sqlite(csv_path, tmp / "orders.db")
    with app_env(tmp) as e:
        e.csv_id = e.upload("orders.csv", csv_path.read_bytes())  # type: ignore[attr-defined]
        e.sqlite_id = e.upload("orders.db", db_path.read_bytes())  # type: ignore[attr-defined]
        yield e


def _run(env, dataset_id, sql, dialect, *, max_rows=1000, timeout=TIMEOUT, memory=MEMORY_MB):
    q = guard_sql(sql, dialect=dialect, allowed_tables=env.tables(dataset_id), max_rows=max_rows)
    return sql_executor.execute_query(
        dataset_id, q, timeout_seconds=timeout, memory_limit_mb=memory, settings=env.settings
    )


def _assert_json_safe(result: QueryResult):
    json.dumps(result.rows, allow_nan=False)
    for row in result.rows:
        assert len(row) == len(result.columns)
        for v in row:
            assert v is None or isinstance(v, (str, int, float, bool))
            if isinstance(v, float):
                assert math.isfinite(v)
    assert result.row_count == len(result.rows)
    assert result.elapsed_ms >= 0


# --------------------------------------------------------------------------- #
# Every VALID case actually runs
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("sql", expand(VALID, "duckdb"))
def test_valid_queries_run_on_csv(env, sql):
    result = _run(env, env.csv_id, sql, Dialect.DUCKDB)
    _assert_json_safe(result)
    assert result.columns and all(c.type for c in result.columns)


@pytest.mark.parametrize("sql", expand(VALID, "sqlite"))
def test_valid_queries_run_on_sqlite(env, sql):
    result = _run(env, env.sqlite_id, sql, Dialect.SQLITE)
    _assert_json_safe(result)
    assert result.columns and all(c.type for c in result.columns)


def test_same_answer_on_both_engines(env):
    sql = (
        "SELECT region, COUNT(*) AS n, SUM(quantity) AS q FROM orders "
        "WHERE region IS NOT NULL GROUP BY region ORDER BY region"
    )
    a = _run(env, env.csv_id, sql, Dialect.DUCKDB)
    b = _run(env, env.sqlite_id, sql, Dialect.SQLITE)
    assert [c.name for c in a.columns] == ["region", "n", "q"]
    assert a.rows == b.rows


# --------------------------------------------------------------------------- #
# Row cap and truncation (G21 at execution)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(("which", "dialect"), [("csv_id", "duckdb"), ("sqlite_id", "sqlite")])
def test_truncated_when_more_rows_exist(env, which, dialect):
    r = _run(env, getattr(env, which), "SELECT * FROM orders", Dialect(dialect), max_rows=10)
    assert r.row_count == 10 and r.truncated is True
    r = _run(env, getattr(env, which), "SELECT * FROM orders LIMIT 7", Dialect(dialect))
    assert r.row_count == 7 and r.truncated is False  # the query asked for 7
    r = _run(env, getattr(env, which), "SELECT COUNT(*) FROM orders", Dialect(dialect))
    assert r.row_count == 1 and r.truncated is False and r.rows[0][0] == 500
    r = _run(env, getattr(env, which), "SELECT * FROM orders LIMIT 0", Dialect(dialect))
    assert r.row_count == 0


def test_forged_query_with_big_limit_is_capped(env):
    forged = GuardedQuery(
        sql="SELECT * FROM orders LIMIT 100000", dialect=Dialect.DUCKDB,
        tables=frozenset({"orders"}), limit=5,
    )  # fmt: skip
    r = sql_executor.execute_query(
        env.csv_id,
        forged,
        timeout_seconds=TIMEOUT,
        memory_limit_mb=MEMORY_MB,
        settings=env.settings,
    )
    assert r.row_count == 5 and r.truncated is True


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM read_csv('C:/Windows/win.ini')",
        "SELECT * FROM orders; DROP TABLE orders",
        "SELECT * FROM sqlite_master",
        "ATTACH 'x.db' AS x",
    ],
)
def test_forged_unguarded_query_is_rechecked(env, sql):
    forged = GuardedQuery(sql=sql, dialect=Dialect.DUCKDB, tables=frozenset(), limit=10)
    with pytest.raises(SqlRejected):
        sql_executor.execute_query(
            env.csv_id, forged, timeout_seconds=TIMEOUT, memory_limit_mb=MEMORY_MB,
            settings=env.settings,
        )  # fmt: skip


def test_dialect_must_match_dataset(env):
    q = guard_sql("SELECT 1", dialect=Dialect.SQLITE, allowed_tables=["orders"], max_rows=5)
    with pytest.raises(QueryError):
        sql_executor.execute_query(
            env.csv_id, q, timeout_seconds=TIMEOUT, memory_limit_mb=MEMORY_MB, settings=env.settings
        )


def test_unknown_dataset_is_not_found(env):
    q = guard_sql("SELECT 1", dialect=Dialect.DUCKDB, allowed_tables=["orders"], max_rows=5)
    with pytest.raises(AppError) as info:
        sql_executor.execute_query(
            "00000000-0000-4000-8000-000000000000", q, timeout_seconds=TIMEOUT,
            memory_limit_mb=MEMORY_MB, settings=env.settings,
        )  # fmt: skip
    assert info.value.status_code == 404


# --------------------------------------------------------------------------- #
# JSON-safe values and engine types
# --------------------------------------------------------------------------- #


def test_values_are_json_safe_duckdb(env):
    r = _run(
        env,
        env.csv_id,
        "SELECT CAST(1.25 AS DECIMAL(5, 2)) AS d, DATE '2020-01-02' AS dt, "
        "CAST('2020-01-02 03:04:05' AS TIMESTAMP) AS ts, CAST('nan' AS DOUBLE) AS n, "
        "CAST('inf' AS DOUBLE) AS i, CAST('ab' AS BLOB) AS b, TRUE AS t, NULL AS z, "
        "CAST(7 AS BIGINT) AS big",
        Dialect.DUCKDB,
    )
    assert r.rows == [[1.25, "2020-01-02", "2020-01-02T03:04:05", None, None, "[binary]", True,
                       None, 7]]  # fmt: skip
    types = {c.name: c.type for c in r.columns}
    assert types["d"].startswith("DECIMAL") and types["dt"] == "DATE" and types["big"] == "BIGINT"
    assert types["b"] == "BLOB"


def test_midnight_only_timestamps_are_shown_as_dates(env):
    """Months used to appear as 2025-01-01T00:00:00 in tables, charts and reports."""
    r = _run(
        env,
        env.csv_id,
        "SELECT CAST(a AS TIMESTAMP) AS month, CAST(b AS TIMESTAMP) AS seen FROM ("
        "SELECT '2025-01-01' AS a, '2025-01-01' AS b "
        "UNION ALL SELECT '2025-02-01', '2025-01-01 10:30:00' UNION ALL SELECT NULL, NULL"
        ") AS v ORDER BY a",
        Dialect.DUCKDB,
    )
    assert r.rows == [
        ["2025-01-01", "2025-01-01T00:00:00"],
        ["2025-02-01", "2025-01-01T10:30:00"],
        [None, None],
    ]


def test_values_are_json_safe_sqlite(env):
    r = _run(
        env,
        env.sqlite_id,
        "SELECT CAST('ab' AS BLOB) AS b, 1.5 AS f, 2 AS i, 'x' AS s, NULL AS z",
        Dialect.SQLITE,
    )
    assert r.rows == [["[binary]", 1.5, 2, "x", None]]
    assert [c.type for c in r.columns] == ["BLOB", "REAL", "INTEGER", "TEXT", "NULL"]


def test_csv_types_come_from_engine(env):
    r = _run(env, env.csv_id, "SELECT order_id, order_date, category FROM orders", Dialect.DUCKDB)
    assert [c.type for c in r.columns] == ["BIGINT", "DATE", "VARCHAR"]
    assert isinstance(r.rows[0][1], str) and r.rows[0][1].startswith("2025-")


# --------------------------------------------------------------------------- #
# Timeout and memory (G22)
# --------------------------------------------------------------------------- #

_SLOW = "SELECT COUNT(*) FROM orders a, orders b, orders c, orders d WHERE a.quantity + b.quantity > c.quantity + d.quantity"


@pytest.mark.parametrize(("which", "dialect"), [("csv_id", "duckdb"), ("sqlite_id", "sqlite")])
def test_timeout_interrupts_query(env, which, dialect):
    start = time.monotonic()
    with pytest.raises(QueryTimeout) as info:
        _run(env, getattr(env, which), _SLOW, Dialect(dialect), timeout=0.5)
    assert time.monotonic() - start < 8
    assert info.value.status_code == 408 and info.value.code == "query_timeout"


def test_memory_limit_is_enforced_duckdb(env):
    sql = (
        "SELECT COUNT(DISTINCT CAST(a.order_id AS VARCHAR) || '-' || CAST(b.order_id AS VARCHAR) "
        "|| '-' || CAST(c.order_id AS VARCHAR)) FROM orders a, orders b, orders c"
    )
    with pytest.raises((QueryError, QueryTimeout)) as info:
        _run(env, env.csv_id, sql, Dialect.DUCKDB, memory=16, timeout=60)
    if isinstance(info.value, QueryError):
        assert "memory" in info.value.message.lower()


def test_duckdb_connection_is_locked_down(env):
    ds = sql_executor.load_dataset(env.csv_id, env.settings)
    con = sql_executor.connect(ds, memory_limit_mb=64)
    assert isinstance(con, duckdb.DuckDBPyConnection)
    try:
        assert con.execute('SELECT COUNT(*) FROM "orders"').fetchone() == (500,)
        for sql in (
            "SELECT * FROM read_csv('" + str(ds.path).replace("\\", "/") + "')",
            "SET enable_external_access = true",
            "SET lock_configuration = false",
            "SET memory_limit = '64GB'",
            "INSTALL httpfs",
            "LOAD httpfs",
            "ATTACH 'other.db' AS other",
            "COPY (SELECT 1) TO 'out.csv'",
        ):
            with pytest.raises(duckdb.Error):
                con.execute(sql)
        setting = con.execute("SELECT current_setting('enable_external_access')").fetchone()
        assert setting == (False,)
    finally:
        con.close()


def test_sqlite_connection_is_locked_down(env):
    ds = sql_executor.load_dataset(env.sqlite_id, env.settings)
    con = sql_executor.connect(ds, memory_limit_mb=64)
    assert isinstance(con, sqlite3.Connection)
    try:
        assert con.execute('SELECT COUNT(*) FROM "orders"').fetchone() == (500,)
        for sql in (
            "SELECT * FROM sqlite_master",
            "SELECT * FROM sqlite_temp_master",
            "PRAGMA table_info(orders)",
            "PRAGMA query_only = 0",
            "ATTACH 'other.db' AS other",
            "DELETE FROM orders",
            "INSERT INTO orders (order_id) VALUES (1)",
            "CREATE TEMP TABLE t (a)",
            "DROP TABLE orders",
            "SELECT load_extension('x')",
            "SELECT sqlite_version()",
            "SELECT zeroblob(10)",
        ):
            with pytest.raises(sqlite3.Error):
                con.execute(sql).fetchall()
    finally:
        con.close()


def test_sqlite_source_file_is_not_modified(env):
    ds = sql_executor.load_dataset(env.sqlite_id, env.settings)
    before = hashlib.sha256(open(ds.path, "rb").read()).hexdigest(), os.path.getmtime(ds.path)
    for sql in expand(VALID, "sqlite")[:10]:
        _run(env, env.sqlite_id, sql, Dialect.SQLITE)
    after = hashlib.sha256(open(ds.path, "rb").read()).hexdigest(), os.path.getmtime(ds.path)
    assert before == after


# --------------------------------------------------------------------------- #
# Error messages never echo cell values or paths
# --------------------------------------------------------------------------- #


def test_conversion_error_does_not_echo_email(env):
    with pytest.raises(QueryError) as info:
        _run(env, env.csv_id, "SELECT CAST(customer_email AS INTEGER) FROM orders", Dialect.DUCKDB)
    msg = info.value.message
    assert "@" not in msg and "customer" not in msg.replace("customer_email", "")
    assert "example" not in msg and len(msg) <= 300


def test_date_conversion_error_does_not_echo_literal(env):
    with pytest.raises(QueryError) as info:
        _run(
            env,
            env.csv_id,
            "SELECT * FROM orders WHERE order_date = CAST(customer_email AS DATE)",
            Dialect.DUCKDB,
        )
    assert "@" not in info.value.message and "example.com" not in info.value.message


def test_unknown_column_error_keeps_identifier(env):
    with pytest.raises(QueryError) as info:
        _run(env, env.csv_id, "SELECT no_such_col FROM orders", Dialect.DUCKDB)
    assert "no_such_col" in info.value.message
    assert "LINE" not in info.value.message
    with pytest.raises(QueryError) as info:
        _run(env, env.sqlite_id, "SELECT no_such_col FROM orders", Dialect.SQLITE)
    assert "no_such_col" in info.value.message


@pytest.mark.parametrize(
    ("raw", "forbidden"),
    [
        ("Conversion Error: Could not convert string 'alice@example.com' to INT32", "alice"),
        ('Invalid Input Error: Could not parse "Bob Smith" with format', "Bob"),
        ('Permission Error: Cannot access file "C:\\Users\\me\\secret.csv" - disabled', "Users"),
        ("IO Error: No files found that match the pattern /home/me/data/x.csv", "home"),
        (
            "Out of Range Error: Overflow in multiplication of INT64 (987654321 * 1234567)",
            "987654321",
        ),
        ("Binder Error: x\nLINE 1: SELECT 'secret-literal' FROM orders", "secret-literal"),
        ("Error: card 4111 1111 1111 1111 rejected", "4111"),
        ("near \"'drop me'\": syntax error", "drop me"),
    ],
)
def test_sanitize_error_strips_values(raw, forbidden):
    msg = sql_executor.sanitize_error(raw, identifiers={"orders", "customer_email"})
    assert forbidden not in msg
    assert len(msg) <= 300


def test_sanitize_error_keeps_known_identifiers_and_class():
    raw = 'Binder Error: Referenced column "amount" not found. Candidate bindings: "orders.amount_text"'
    msg = sql_executor.sanitize_error(raw, identifiers={"orders", "amount", "amount_text"})
    assert msg.startswith("Binder Error")
    assert '"amount"' in msg and '"orders.amount_text"' in msg


def test_sanitize_error_caps_length():
    msg = sql_executor.sanitize_error("Binder Error: " + "x" * 5000, identifiers=set())
    assert len(msg) <= 300


# --------------------------------------------------------------------------- #
# Hostile and cleaned names
# --------------------------------------------------------------------------- #


def test_csv_cleaned_column_names_are_queryable(env):
    data = (
        'first name,"a""b; DROP TABLE x;--",dup,dup,,123start\nAnn,1,2,3,4,5\nBen,6,7,8,9,10\n'
    ).encode()
    ds_id = env.upload("we ird;name.csv", data)
    detail = env.client.get(f"/api/datasets/{ds_id}").json()
    table = detail["schema"]["tables"][0]
    cols = [c["name"] for c in table["columns"]]
    sql = "SELECT " + ", ".join(f'"{c}"' for c in cols) + f' FROM "{table["name"]}"'
    r = _run(env, ds_id, sql, Dialect.DUCKDB)
    assert [c.name for c in r.columns] == cols
    assert r.row_count == 2


def test_sqlite_hostile_table_and_cleaned_columns(env, tmp_path):
    db = tmp_path / "hostile.db"
    con = sqlite3.connect(db)
    con.execute('CREATE TABLE "we""ird; DROP TABLE x" ("first name" TEXT, "a-b" INT, ok INT)')
    con.execute("INSERT INTO \"we\"\"ird; DROP TABLE x\" VALUES ('Ann', 1, 2), ('Ben', 3, 4)")
    con.execute("CREATE TABLE plain (id INTEGER, label TEXT)")
    con.execute("INSERT INTO plain VALUES (1, 'a')")
    con.commit()
    con.close()
    ds_id = env.upload("hostile.db", db.read_bytes())
    tables = env.tables(ds_id)
    hostile = 'we"ird; DROP TABLE x'
    assert hostile in tables
    r = _run(env, ds_id, 'SELECT first_name, a_b, ok FROM "we""ird; DROP TABLE x"', Dialect.SQLITE)
    assert [c.name for c in r.columns] == ["first_name", "a_b", "ok"]
    assert r.row_count == 2
    r = _run(env, ds_id, "SELECT id, label FROM plain", Dialect.SQLITE)
    assert r.row_count == 1
