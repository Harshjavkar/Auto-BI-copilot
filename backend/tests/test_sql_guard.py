"""SQL guard tests (G18-G21). No database is touched here; see test_sql_executor.py."""

from __future__ import annotations

import re

import pytest
import sqlglot
from app.services.sql_guard import MAX_SQL_CHARS, guard_sql
from app.services.sql_types import Dialect, GuardedQuery, SqlRejected
from sqlglot import exp

from .sql_cases import ATTACKS, TABLE, VALID

MAX_ROWS = 1000


def _expand(cases):
    out = []
    for dialects, sql in cases:
        names = ["duckdb", "sqlite"] if dialects == "both" else [dialects]
        for d in names:
            out.append(pytest.param(Dialect(d), sql, id=f"{d}:{sql[:60]!r}"))
    return out


def _guard(sql, dialect=Dialect.DUCKDB, tables=(TABLE,), max_rows=MAX_ROWS) -> GuardedQuery:
    return guard_sql(sql, dialect=dialect, allowed_tables=list(tables), max_rows=max_rows)


def _outer_limit(q: GuardedQuery) -> int:
    tree = sqlglot.parse_one(q.sql, read=q.dialect.value)
    limit = tree.args.get("limit")
    assert isinstance(limit, exp.Limit), q.sql
    return int(limit.expression.this)


def test_case_counts_meet_the_brief():
    assert len(_expand(ATTACKS)) >= 100
    assert len(_expand(VALID)) >= 40


@pytest.mark.parametrize(("dialect", "sql"), _expand(ATTACKS))
def test_every_attack_is_rejected(dialect, sql):
    with pytest.raises(SqlRejected) as info:
        _guard(sql, dialect)
    err = info.value
    assert err.reason in {
        "parse_error",
        "not_select",
        "multi_statement",
        "forbidden_statement",
        "forbidden_table",
        "forbidden_function",
        "unknown_column",
        "too_complex",
    }
    assert err.code == "sql_rejected" and err.status_code == 422
    # Messages go back to the model: no literal from the SQL may be quoted.
    for literal in re.findall(r"'([^']{4,})'", sql):
        assert literal not in err.message, (literal, err.message)


@pytest.mark.parametrize(("dialect", "sql"), _expand(VALID))
def test_every_valid_query_is_accepted(dialect, sql):
    q = _guard(sql, dialect)
    assert q.dialect == dialect
    assert q.limit <= MAX_ROWS
    assert _outer_limit(q) == q.limit
    # The regenerated SQL is itself one statement that passes the guard again.
    again = _guard(q.sql, dialect)
    assert again.sql == q.sql


# --------------------------------------------------------------------------- #
# Specific reasons
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("SELECT 1; SELECT 2", "multi_statement"),
        ("DROP TABLE orders", "not_select"),
        ("PRAGMA table_info(orders)", "not_select"),
        ("SELEC 1", "parse_error"),
        ("", "parse_error"),
        ("SELECT * FROM sqlite_master", "forbidden_table"),
        ("SELECT * FROM users", "forbidden_table"),
        ("SELECT * FROM main.orders", "forbidden_table"),
        ("SELECT getenv('HOME')", "forbidden_function"),
        ("SELECT * FROM read_csv('x')", "forbidden_function"),
        ("SELECT unknown_fn(1)", "forbidden_function"),
        ("SELECT * FROM orders WHERE order_id = ?", "forbidden_statement"),
        ("WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x", "forbidden_statement"),
        ("SELECT * INTO t FROM orders", "forbidden_statement"),
        ("SELECT * FROM orders LIMIT (SELECT 1)", "forbidden_statement"),
        ("SELECT " + "1+" * 6000 + "1", "too_complex"),
    ],
)
def test_rejection_reasons(sql, reason):
    with pytest.raises(SqlRejected) as info:
        _guard(sql)
    assert info.value.reason == reason


def test_input_length_is_capped():
    sql = "SELECT 1 AS a" + " " * MAX_SQL_CHARS
    with pytest.raises(SqlRejected) as info:
        _guard(sql)
    assert info.value.reason == "too_complex"


def test_messages_never_quote_literals():
    secret = "customer42@example.com"
    for sql in (
        f"SELECT getenv('{secret}')",
        f"SELECT * FROM read_csv('{secret}')",
        f"SELECT '{secret}'; DROP TABLE orders",
        f'SELECT * FROM "{secret}"',
        f"SELECT '{secret}' FROM orders LIMIT '{secret}'",
        f"DELETE FROM orders WHERE customer_email = '{secret}'",
    ):
        with pytest.raises(SqlRejected) as info:
            _guard(sql)
        assert secret not in info.value.message
        assert "example" not in info.value.message


def test_unknown_table_message_names_allowed_tables():
    with pytest.raises(SqlRejected) as info:
        _guard("SELECT * FROM users", tables=("orders", "items"))
    assert "users" in info.value.message
    assert "orders" in info.value.message and "items" in info.value.message


# --------------------------------------------------------------------------- #
# Tables (G19)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("dialect", [Dialect.DUCKDB, Dialect.SQLITE])
def test_hostile_table_names_work_as_data(dialect):
    hostile = 'x"; DROP TABLE orders; --'
    q = _guard('SELECT * FROM "x""; DROP TABLE orders; --"', dialect, tables=(hostile,))
    assert q.tables == frozenset({hostile})
    stmts = [s for s in sqlglot.parse(q.sql, read=dialect.value) if s]
    assert len(stmts) == 1 and isinstance(stmts[0], exp.Select)
    table = stmts[0].find(exp.Table)
    assert table is not None and table.name == hostile


def test_table_case_is_matched_and_canonicalised():
    q = _guard('SELECT * FROM "ORDERS"', tables=("Orders",))
    assert q.tables == frozenset({"Orders"})
    assert '"Orders"' in q.sql


def test_cte_names_are_allowed_and_not_reported_as_tables():
    q = _guard("WITH t AS (SELECT * FROM orders) SELECT * FROM t")
    assert q.tables == frozenset({"orders"})


def test_cte_out_of_scope_is_not_a_table():
    with pytest.raises(SqlRejected) as info:
        _guard("SELECT * FROM (WITH t AS (SELECT 1 AS a) SELECT * FROM t) s, t")
    assert info.value.reason == "forbidden_table"


# --------------------------------------------------------------------------- #
# LIMIT (G21)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("dialect", [Dialect.DUCKDB, Dialect.SQLITE])
@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT * FROM orders", 1000),
        ("SELECT * FROM orders LIMIT 5", 5),
        ("SELECT * FROM orders LIMIT 0", 0),
        ("SELECT * FROM orders LIMIT 1000", 1000),
        ("SELECT * FROM orders LIMIT 1001", 1000),
        ("SELECT * FROM orders LIMIT 99999999999", 1000),
        ("SELECT * FROM orders ORDER BY order_id LIMIT 50 OFFSET 10", 50),
        ("SELECT region FROM orders UNION SELECT category FROM orders", 1000),
        ("SELECT region FROM orders UNION ALL SELECT category FROM orders LIMIT 5000", 1000),
        ("SELECT region FROM orders UNION ALL SELECT category FROM orders LIMIT 7", 7),
        ("WITH a AS (SELECT * FROM orders LIMIT 100000) SELECT * FROM a", 1000),
        ("SELECT * FROM (SELECT * FROM orders LIMIT 100000) AS s LIMIT 3", 3),
    ],
)
def test_limit_is_enforced(dialect, sql, expected):
    q = _guard(sql, dialect)
    assert q.limit == expected
    assert _outer_limit(q) == expected


def test_limit_respects_custom_max_rows():
    assert _guard("SELECT * FROM orders LIMIT 50", max_rows=10).limit == 10
    assert _outer_limit(_guard("SELECT * FROM orders", max_rows=10)) == 10


def test_offset_is_kept():
    q = _guard("SELECT * FROM orders LIMIT 5000 OFFSET 20")
    tree = sqlglot.parse_one(q.sql, read="duckdb")
    assert int(tree.args["offset"].expression.this) == 20


def test_union_limit_applies_to_whole_union():
    q = _guard("SELECT region FROM orders UNION ALL SELECT category FROM orders")
    tree = sqlglot.parse_one(q.sql, read="duckdb")
    assert isinstance(tree, exp.Union)
    assert tree.args.get("limit") is not None
    assert tree.left.args.get("limit") is None and tree.right.args.get("limit") is None


def test_comments_are_dropped_from_output():
    q = _guard("SELECT 1 /* DROP TABLE orders */ AS a -- tail")
    assert "DROP" not in q.sql and "--" not in q.sql and "/*" not in q.sql


def test_max_rows_must_be_positive():
    with pytest.raises(ValueError):
        _guard("SELECT 1", max_rows=0)
