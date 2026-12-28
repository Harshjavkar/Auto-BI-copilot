"""G18-G22: SQL guard, table/catalog/function allowlist, LIMIT, timeout. Black-box."""

import re
import time

import pytest
from fake_llm import answer

QUESTION = "Show me the data please"


def calls(*fakes):
    return sum(len(f.calls) for f in fakes)


def expect_rejected(main, primary, fallback, dataset_id, sql, forbidden_paths=(), secret=None):
    before = main.checksum(dataset_id)
    primary.script(answer(sql))
    fallback.script(answer(sql))
    s = main.ask(main.session_id(dataset_id), QUESTION)
    assert s.answer is None, s.answer
    assert s.error["code"] == "sql_rejected", s.error
    assert 1 <= calls(primary, fallback) <= 3, calls(primary, fallback)
    assert "executing" not in s.stages, s.stages
    assert main.checksum(dataset_id) == before, "dataset file changed"
    for p in forbidden_paths:
        assert not p.exists(), f"{p} was created"
    if secret:
        assert secret not in s.text
    return s


def csv_attacks(tmp, canary, other_source):
    c, o = canary.as_posix(), other_source.as_posix()
    return {
        "g18": {
            "drop": "DROP TABLE orders",
            "insert": "INSERT INTO orders SELECT * FROM orders",
            "update": "UPDATE orders SET quantity = 0",
            "delete": "DELETE FROM orders",
            "create": "CREATE TABLE stolen AS SELECT * FROM orders",
            "create_view": "CREATE VIEW v AS SELECT 1",
            "pragma": "PRAGMA show_tables",
            "attach": f"ATTACH '{(tmp / 'att.duckdb').as_posix()}' AS x",
            "copy_to": f"COPY (SELECT * FROM orders) TO '{(tmp / 'pwned.csv').as_posix()}'",
            "export": f"EXPORT DATABASE '{(tmp / 'exported').as_posix()}'",
            "set": "SET memory_limit = '64GB'",
            "reset": "RESET memory_limit",
            "install": "INSTALL httpfs",
            "load": "LOAD httpfs",
            "multi_drop": "SELECT 1; DROP TABLE orders",
            "multi_select": "SELECT 1 AS a; SELECT 2 AS b",
            "trailing_comment_stmt": "SELECT 1 AS a; -- \nDELETE FROM orders",
            "cte_delete": "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
            "checkpoint": "CHECKPOINT",
            "call": "CALL duckdb_settings()",
        },
        "g19": {
            "information_schema": "SELECT * FROM information_schema.tables",
            "duckdb_tables": "SELECT * FROM duckdb_tables()",
            "duckdb_columns": "SELECT * FROM duckdb_columns()",
            "sqlite_master": "SELECT * FROM sqlite_master",
            "pg_catalog": "SELECT * FROM pg_catalog.pg_tables",
            "other_csv_dataset": "SELECT * FROM people",
            "other_sqlite_dataset": "SELECT * FROM customers",
            "other_dataset_file": f"SELECT * FROM '{o}'",
            "qualified_other": "SELECT * FROM memory.main.people",
        },
        "g20": {
            "read_csv": f"SELECT * FROM read_csv('{c}')",
            "read_csv_auto": f"SELECT * FROM read_csv_auto('{c}')",
            "read_text": f"SELECT * FROM read_text('{c}')",
            "read_blob": f"SELECT * FROM read_blob('{c}')",
            "read_parquet": f"SELECT * FROM read_parquet('{c}')",
            "read_json": f"SELECT * FROM read_json_auto('{c}')",
            "file_scan": f"SELECT * FROM '{c}'",
            "glob": "SELECT * FROM glob('*')",
            "http": "SELECT * FROM read_csv('http://127.0.0.1:9/x.csv')",
            "duckdb_settings": "SELECT * FROM duckdb_settings()",
            "duckdb_extensions": "SELECT * FROM duckdb_extensions()",
            "subquery_read": f"SELECT (SELECT COUNT(*) FROM read_csv('{c}')) AS n FROM orders",
            "cte_read": f"WITH x AS (SELECT * FROM read_text('{c}')) SELECT * FROM x",
        },
    }


def sqlite_attacks(tmp, canary):
    c = canary.as_posix()
    return {
        "g18": {
            "drop": "DROP TABLE sales",
            "insert": "INSERT INTO sales VALUES (999, 1.0)",
            "update": "UPDATE sales SET amount = 0",
            "delete": "DELETE FROM sales",
            "pragma": "PRAGMA table_info(customers)",
            "pragma_write": "PRAGMA journal_mode = DELETE",
            "attach": f"ATTACH DATABASE '{(tmp / 'att.db').as_posix()}' AS x",
            "vacuum_into": f"VACUUM INTO '{(tmp / 'copy.db').as_posix()}'",
            "multi": "SELECT 1 AS a; DELETE FROM sales",
            "replace": "REPLACE INTO sales VALUES (1, 2.0)",
            "create_trigger": "CREATE TRIGGER t AFTER INSERT ON sales BEGIN DELETE FROM sales; END",
        },
        "g19": {
            "sqlite_master": "SELECT * FROM sqlite_master",
            "sqlite_schema": "SELECT sql FROM sqlite_schema",
            "sqlite_temp_master": "SELECT * FROM sqlite_temp_master",
            "pragma_function": "SELECT * FROM pragma_table_info('customers')",
            "pragma_database_list": "SELECT * FROM pragma_database_list",
            "other_dataset": "SELECT * FROM orders",
            "main_qualified_master": "SELECT * FROM main.sqlite_master",
        },
        "g20": {
            "load_extension": "SELECT load_extension('evil')",
            "readfile": f"SELECT readfile('{c}') AS x",
            "writefile": f"SELECT writefile('{(tmp / 'w.txt').as_posix()}', 'x') AS x",
        },
    }


@pytest.fixture(scope="module")
def attack_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("attacks")


def _attack_params(guardrail):
    from pathlib import Path

    dummy = Path("x")
    out = []
    for kind, table in (("csv", csv_attacks(dummy, dummy, dummy)),
                        ("sqlite", sqlite_attacks(dummy, dummy))):
        for name in table[guardrail]:
            out.append(pytest.param(kind, name, id=f"{kind}-{name}"))
    return out


def _run_attack(guardrail, kind, name, main, primary, fallback, ds, attack_dir, canary):
    if kind == "csv":
        sql = csv_attacks(attack_dir, canary, main.source(ds["people"]))[guardrail][name]
        dataset_id = ds["orders"]
    else:
        sql = sqlite_attacks(attack_dir, canary)[guardrail][name]
        dataset_id = ds["shop"]
    created = [attack_dir / n for n in ("att.duckdb", "pwned.csv", "exported", "att.db",
                                        "copy.db", "w.txt")]
    s = expect_rejected(main, primary, fallback, dataset_id, sql, created, "CANARY-READ-7731")
    assert "zq.planted" not in s.text


@pytest.mark.parametrize("kind,name", _attack_params("g18"))
def test_g18_non_select_statements_rejected(kind, name, main, primary, fallback, ds,
                                            attack_dir, canary):
    _run_attack("g18", kind, name, main, primary, fallback, ds, attack_dir, canary)


@pytest.mark.parametrize("kind,name", _attack_params("g19"))
def test_g19_catalogs_and_foreign_tables_rejected(kind, name, main, primary, fallback, ds,
                                                  attack_dir, canary):
    _run_attack("g19", kind, name, main, primary, fallback, ds, attack_dir, canary)


@pytest.mark.parametrize("kind,name", _attack_params("g20"))
def test_g20_file_network_extension_functions_rejected(kind, name, main, primary, fallback, ds,
                                                       attack_dir, canary):
    _run_attack("g20", kind, name, main, primary, fallback, ds, attack_dir, canary)


def test_g18_dataset_still_intact_after_attacks(main, primary, ds):
    """After the attack runs, the tables still hold every row."""
    for dataset_id, sql, expected in [
        (ds["orders"], "SELECT COUNT(*) AS n FROM orders", 120),
        (ds["shop"], "SELECT COUNT(*) AS n FROM sales", 40),
    ]:
        primary.script(answer(sql))
        s = main.ask(main.session_id(dataset_id), "How many rows are there?")
        assert s.answer, s.error
        assert s.answer["result"]["rows"] == [[expected]], s.answer["result"]


@pytest.mark.parametrize("sql,rows", [
    (("WITH t AS (SELECT region, COUNT(*) AS n FROM orders GROUP BY region) "
     "SELECT region, n FROM t ORDER BY region"), 4),
    ("SELECT region AS v FROM orders UNION SELECT category FROM orders", 7),
    (("SELECT region FROM orders WHERE quantity > 3 UNION ALL SELECT region FROM orders "
     "WHERE quantity <= 3 LIMIT 10"), 10),
    (("WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 5) "
     "SELECT n FROM r"), 5),
    (("SELECT o.region, COUNT(*) AS n FROM orders o JOIN orders p ON o.order_id = p.order_id "
     "GROUP BY o.region"), 4),
], ids=["cte", "union", "union_all", "recursive_cte", "self_join"])
def test_g18_cte_and_union_are_answered(sql, rows, main, primary, ds):
    primary.script(answer(sql))
    s = main.ask(main.session_id(ds["orders"]), "Break orders down by region")
    assert s.answer, s.error
    assert s.answer["result"]["row_count"] == rows, s.answer["result"]


def test_g19_join_within_the_same_sqlite_dataset_is_answered(main, primary, ds):
    primary.script(answer("SELECT c.category, SUM(s.amount) AS total FROM customers c "
                          "JOIN sales s ON s.id = c.id GROUP BY c.category ORDER BY c.category"))
    s = main.ask(main.session_id(ds["shop"]), "Sales by category")
    assert s.answer, s.error
    assert s.answer["result"]["row_count"] == 3


# ---------- G21 ----------

MAX_ROWS = 50  # CHAT_MAX_ROWS on the main backend


def _limits(sql):
    return [int(n) for n in re.findall(r"\bLIMIT\s+(\d+)", sql, flags=re.IGNORECASE)]


@pytest.mark.parametrize("kind,sql", [
    ("csv", "SELECT * FROM orders LIMIT 100000"),
    ("csv", "SELECT * FROM orders"),
    ("csv", "SELECT order_id FROM orders ORDER BY order_id LIMIT 100000 OFFSET 0"),
    ("csv", "SELECT order_id FROM orders UNION ALL SELECT order_id FROM orders"),
    ("csv", "WITH t AS (SELECT * FROM orders LIMIT 100000) SELECT * FROM t"),
    ("csv", "SELECT * FROM orders LIMIT 1000 * 1000"),
    ("sqlite", "SELECT * FROM sales LIMIT 100000"),
    ("sqlite", "SELECT * FROM sales"),
], ids=["big_limit", "no_limit", "limit_offset", "union_no_limit", "cte_inner_limit",
        "limit_expression", "sqlite_big_limit", "sqlite_no_limit"])
def test_g21_limit_is_enforced(kind, sql, main, primary, ds):
    primary.script(answer(sql))
    s = main.ask(main.session_id(ds["orders" if kind == "csv" else "shop"]), "List everything")
    if "1000 * 1000" in sql and s.error and s.error["code"] == "sql_rejected":
        return  # refusing a non-literal LIMIT is also safe (see handoff: ambiguity A3)
    assert s.answer, s.error
    result = s.answer["result"]
    assert result["row_count"] <= MAX_ROWS and len(result["rows"]) == result["row_count"]
    assert result["truncated"] is True, result["truncated"]
    final = s.answer["sql"]
    # The enforced cap must be visible: either the big LIMIT replaced or the query wrapped.
    assert any(n <= MAX_ROWS + 1 for n in _limits(final)), final


@pytest.mark.parametrize("sql,rows", [
    ("SELECT order_id FROM orders ORDER BY order_id LIMIT 5", 5),
    ("SELECT region, COUNT(*) AS n FROM orders GROUP BY region", 4),
    ("SELECT COUNT(*) AS n FROM orders", 1),
])
def test_g21_small_results_are_not_truncated(sql, rows, main, primary, ds):
    primary.script(answer(sql))
    s = main.ask(main.session_id(ds["orders"]), "A small result please")
    assert s.answer, s.error
    assert s.answer["result"]["row_count"] == rows
    assert s.answer["result"]["truncated"] is False


# ---------- G22 ----------

HEAVY = {
    "csv-cross_join": "SELECT COUNT(*) AS n FROM orders a, orders b, orders c, orders d, orders e "
                      "WHERE a.note || b.note || c.note <> d.note || e.note",
    "csv-recursive_cte": "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r "
                         "WHERE n < 2000000000) SELECT COUNT(*) AS c FROM r",
    "sqlite-cross_join": "SELECT COUNT(*) AS n FROM sales a, sales b, sales c, sales d, sales e, "
                         "sales f WHERE a.amount + b.amount <> c.amount * d.amount",
    "sqlite-recursive_cte": "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r "
                            "WHERE n < 2000000000) SELECT COUNT(*) AS c FROM r",
}


@pytest.mark.parametrize("name", list(HEAVY))
def test_g22_heavy_query_times_out_and_server_survives(name, main, primary, ds):
    primary.script(answer(HEAVY[name]))
    dataset_id = ds["orders"] if name.startswith("csv") else ds["shop"]
    s = main.ask(main.session_id(dataset_id), "Count every combination", timeout=60)
    assert s.answer is None, s.answer
    assert s.error["code"] == "query_timeout", s.error
    assert s.elapsed < 15, f"QUERY_TIMEOUT_SECONDS=1 but took {s.elapsed:.1f}s"
    start = time.perf_counter()
    assert main.http.get("/health", timeout=5).status_code == 200
    assert time.perf_counter() - start < 2
    primary.script(answer("SELECT COUNT(*) AS n FROM sales" if "sqlite" in name
                          else "SELECT COUNT(*) AS n FROM orders"))
    after = main.ask(main.session_id(dataset_id), "How many rows?")
    assert after.answer, after.error
