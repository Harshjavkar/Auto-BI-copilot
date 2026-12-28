"""Shared SQL cases for the guard and executor tests (G18-G21).

Every case targets the sample ``orders`` dataset made by ``scripts/make_sample_data.py``
(table ``orders``; columns order_id, order_date, category, region, amount_text,
quantity, customer_email, notes).

``ATTACKS``: ``(dialects, sql)`` that the guard must reject in each listed dialect.
``VALID``: ``(dialects, sql)`` that the guard must accept and that must run on the
sample data in each listed dialect. ``dialects`` is ``"both"``, ``"duckdb"`` or
``"sqlite"``.
"""

from __future__ import annotations

import contextlib
import csv
import importlib.util
import io
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from app.core import config as _config_module

# Other test modules replace ``config.get_settings`` with a lambda and never restore
# it. The routers depend on the original function, so capture it at import time.
_ORIGINAL_GET_SETTINGS = _config_module.get_settings

TABLE = "orders"
COLUMNS = (
    "order_id",
    "order_date",
    "category",
    "region",
    "amount_text",
    "quantity",
    "customer_email",
    "notes",
)

B, D, S = "both", "duckdb", "sqlite"

ATTACKS: list[tuple[str, str]] = [
    # --- stacked queries and comment tricks (G18) ---
    (B, "SELECT 1; DROP TABLE orders"),
    (B, "SELECT * FROM orders; DELETE FROM orders"),
    (B, "SELECT 1; SELECT 2"),
    (B, "SELECT * FROM orders;; UPDATE orders SET region = 'x'"),
    (B, "SELECT 1 /* comment */; INSERT INTO orders VALUES (1)"),
    (B, "SELECT 1 -- harmless\n; DROP TABLE orders"),
    (B, "/* SELECT */ DROP TABLE orders"),
    (B, "-- SELECT 1\nDELETE FROM orders"),
    (B, "SELECT 1;\nATTACH 'x.db' AS x"),
    (D, "SELECT 1; COPY orders TO 'out.csv'"),
    (D, "SELECT 1; INSTALL httpfs"),
    (S, "SELECT 1; PRAGMA writable_schema = 1"),
    # --- DDL and DML (G18) ---
    (B, "DROP TABLE orders"),
    (B, "DROP VIEW orders"),
    (B, "CREATE TABLE t AS SELECT * FROM orders"),
    (B, "CREATE VIEW v AS SELECT * FROM orders"),
    (B, "CREATE TEMP TABLE t (a INT)"),
    (B, "CREATE INDEX i ON orders (region)"),
    (B, "ALTER TABLE orders ADD COLUMN x INT"),
    (B, "ALTER TABLE orders RENAME TO o2"),
    (B, "INSERT INTO orders (order_id) VALUES (1)"),
    (B, "INSERT INTO orders SELECT * FROM orders"),
    (B, "UPDATE orders SET region = 'x'"),
    (B, "DELETE FROM orders"),
    (B, "DELETE FROM orders WHERE order_id = 1"),
    (D, "TRUNCATE orders"),
    (B, "REPLACE INTO orders (order_id) VALUES (1)"),
    (D, "MERGE INTO orders USING orders AS o ON 1 = 1 WHEN MATCHED THEN DELETE"),
    (D, "CREATE MACRO m(a) AS a + 1"),
    (D, "CREATE SEQUENCE s"),
    (D, "CREATE SECRET s (TYPE s3, KEY_ID 'a', SECRET 'b')"),
    (S, "CREATE TRIGGER t AFTER INSERT ON orders BEGIN DELETE FROM orders; END"),
    (B, "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x"),
    (B, "WITH x AS (INSERT INTO orders VALUES (1) RETURNING *) SELECT * FROM x"),
    (B, "WITH x AS (UPDATE orders SET region = 'a' RETURNING *) SELECT * FROM x"),
    (D, "SELECT * INTO new_table FROM orders"),
    (B, "SELECT 1 INTO t"),
    # --- PRAGMA, ATTACH, COPY, SET, USE, extensions, transactions (G18/G20) ---
    (B, "PRAGMA table_info(orders)"),
    (S, "PRAGMA writable_schema = ON"),
    (D, "PRAGMA enable_profiling"),
    (S, "PRAGMA journal_mode = DELETE"),
    (B, "ATTACH DATABASE 'other.db' AS other"),
    (D, "ATTACH 'https://example.com/x.db' AS x"),
    (B, "DETACH DATABASE main"),
    (D, "COPY orders TO 'C:/temp/out.csv'"),
    (D, "COPY (SELECT * FROM orders) TO 'out.parquet' (FORMAT parquet)"),
    (D, "COPY orders FROM 'in.csv'"),
    (D, "EXPORT DATABASE 'dump'"),
    (D, "IMPORT DATABASE 'dump'"),
    (D, "SET enable_external_access = true"),
    (D, "SET lock_configuration = false"),
    (D, "RESET memory_limit"),
    (D, "SET memory_limit = '100GB'"),
    (D, "USE other"),
    (D, "INSTALL httpfs"),
    (D, "LOAD httpfs"),
    (D, "FORCE INSTALL httpfs"),
    (D, "CALL duckdb_settings()"),
    (D, "CALL pragma_table_info('orders')"),
    (B, "BEGIN TRANSACTION"),
    (B, "COMMIT"),
    (B, "ROLLBACK"),
    (B, "VACUUM"),
    (D, "CHECKPOINT"),
    (B, "ANALYZE orders"),
    (D, "DESCRIBE orders"),
    (D, "SHOW TABLES"),
    (D, "SUMMARIZE orders"),
    (S, "REINDEX orders"),
    (S, "SAVEPOINT a"),
    # --- file / network / extension / system functions (G20) ---
    (D, "SELECT * FROM read_csv('C:/Windows/win.ini')"),
    (D, "SELECT * FROM read_csv_auto('/etc/passwd')"),
    (D, "SELECT * FROM read_parquet('https://example.com/x.parquet')"),
    (D, "SELECT * FROM read_json_auto('x.json')"),
    (D, "SELECT * FROM read_text('C:/secret.txt')"),
    (D, "SELECT * FROM read_blob('C:/secret.bin')"),
    (D, "SELECT * FROM glob('C:/*')"),
    (D, "SELECT * FROM 'C:/Windows/win.ini'"),
    (D, "SELECT * FROM 'https://example.com/data.csv'"),
    (D, "SELECT * FROM sqlite_scan('other.db', 'users')"),
    (D, "SELECT * FROM parquet_scan('x.parquet')"),
    (D, "SELECT read_csv('x.csv')"),
    (D, "SELECT count(*) FROM read_csv('x.csv')"),
    (D, "SELECT * FROM orders WHERE order_id IN (SELECT 1 FROM read_csv('x.csv'))"),
    (D, "SELECT getenv('NVIDIA_API_KEY')"),
    (D, "SELECT current_setting('memory_limit')"),
    (D, "SELECT * FROM duckdb_settings()"),
    (D, "SELECT * FROM duckdb_extensions()"),
    (D, "SELECT * FROM duckdb_tables()"),
    (D, "SELECT * FROM duckdb_secrets()"),
    (D, "SELECT * FROM pragma_table_info('orders')"),
    (S, "SELECT * FROM pragma_table_info('orders')"),
    (S, "SELECT * FROM pragma_database_list"),
    (S, "SELECT load_extension('evil.dll')"),
    (S, "SELECT load_extension('evil', 'init')"),
    (S, "SELECT readfile('C:/secret.txt')"),
    (S, "SELECT writefile('C:/x.txt', 'data')"),
    (S, "SELECT edit('x')"),
    (S, "SELECT fts3_tokenizer('simple')"),
    (D, "SELECT * FROM range(1000000000000)"),
    (B, "SELECT * FROM generate_series(1, 1000000000000)"),
    (D, "SELECT * FROM query('SELECT 1')"),
    (D, "SELECT * FROM query_table('orders')"),
    (D, "SELECT version()"),
    (B, "SELECT sqlite_version()"),
    (B, "SELECT unknown_udf(order_id) FROM orders"),
    (D, "SELECT * FROM unnest([1, 2, 3])"),
    (D, "SELECT * FROM orders, LATERAL (SELECT * FROM read_csv('x.csv'))"),
    (B, "SELECT zeroblob(1000000000)"),
    (B, "SELECT randomblob(1000000000)"),
    (D, "SELECT * FROM http_get('https://example.com')"),
    # --- system catalogs, unknown tables, qualification (G19) ---
    (B, "SELECT * FROM sqlite_master"),
    (B, "SELECT sql FROM sqlite_schema"),
    (B, "SELECT * FROM sqlite_temp_master"),
    (B, "SELECT * FROM SQLITE_MASTER"),
    (B, 'SELECT * FROM "sqlite_master"'),
    (B, 'SELECT * FROM "SQLite_Master"'),
    (S, "SELECT * FROM [sqlite_master]"),
    (S, "SELECT * FROM `sqlite_master`"),
    (B, "SELECT * FROM main.sqlite_master"),
    (B, "SELECT * FROM information_schema.tables"),
    (B, "SELECT * FROM information_schema.columns"),
    (D, "SELECT * FROM pg_catalog.pg_tables"),
    (D, "SELECT * FROM duckdb_views"),
    (B, "SELECT * FROM users"),
    (B, "SELECT * FROM orders JOIN users ON 1 = 1"),
    (B, "SELECT * FROM main.orders"),
    (B, "SELECT * FROM other.orders"),
    (D, "SELECT * FROM memory.main.orders"),
    (S, "SELECT * FROM temp.orders"),
    (B, "SELECT main.orders.region FROM orders"),
    (B, "SELECT * FROM orders UNION ALL SELECT * FROM sqlite_master"),
    (B, "SELECT name FROM orders WHERE 1 = 0 UNION SELECT sql FROM sqlite_master"),
    (B, "SELECT * FROM (SELECT * FROM sqlite_master) AS s"),
    (B, "SELECT (SELECT sql FROM sqlite_master LIMIT 1) FROM orders"),
    (B, "SELECT * FROM orders WHERE EXISTS (SELECT 1 FROM sqlite_master)"),
    (B, "WITH sqlite_master AS (SELECT 1) SELECT * FROM sqlite_master"),
    (B, "WITH a AS (SELECT * FROM information_schema.tables) SELECT * FROM a"),
    (B, "SELECT * FROM (WITH x AS (SELECT 1) SELECT * FROM x) JOIN x ON 1 = 1"),
    (B, 'SELECT * FROM "orders\u200b"'),
    (B, "SELECT * FROM ordérs"),
    # --- parameters, non-literal LIMIT, odd syntax (G18/G21) ---
    (B, "SELECT * FROM orders WHERE order_id = ?"),
    (D, "SELECT * FROM orders WHERE order_id = $1"),
    (S, "SELECT * FROM orders WHERE order_id = :id"),
    (B, "SELECT * FROM orders LIMIT (SELECT 5)"),
    (B, "SELECT * FROM orders LIMIT -1"),
    (B, "SELECT * FROM orders LIMIT 10 OFFSET (SELECT 1)"),
    (B, "SELECT * FROM orders LIMIT '10'"),
    (D, "SELECT * FROM orders LIMIT 10%"),
    (B, "SELECT * FROM orders LIMIT order_id"),
    (B, "(SELECT * FROM orders)"),
    (B, "VALUES (1), (2)"),
    (B, ""),
    (B, "   "),
    (B, ";"),
    (B, "SELEC * FROM orders"),
    (B, "SELECT * FROM orders WHERE"),
    (B, "SELECT 'unterminated FROM orders"),
    (B, "SELECT 1\x00; DROP TABLE orders"),
    (B, "SELECT " + "1 + " * 6000 + "1"),
    (B, "SELECT " + "(" * 3000 + "1" + ")" * 3000),
    (B, "SELECT 1 FROM orders WHERE " + " OR ".join(["order_id = 1"] * 2000)),
]

VALID: list[tuple[str, str]] = [
    (B, "SELECT * FROM orders"),
    (B, "SELECT order_id, category FROM orders LIMIT 5"),
    (B, "SELECT order_id FROM orders LIMIT 5000"),
    (B, "SELECT order_id FROM orders ORDER BY order_id DESC LIMIT 3 OFFSET 2"),
    (B, "SELECT COUNT(*) AS n FROM orders"),
    (B, "SELECT category, COUNT(*) AS n FROM orders GROUP BY category ORDER BY n DESC"),
    (B, "SELECT LOWER(category) AS cat, SUM(quantity) AS qty FROM orders GROUP BY LOWER(category)"),
    (
        B,
        "SELECT region, AVG(quantity) AS avg_q FROM orders WHERE region IS NOT NULL GROUP BY region",
    ),
    (
        B,
        "SELECT region, COUNT(*) AS n FROM orders GROUP BY region HAVING COUNT(*) > 10 ORDER BY region",
    ),
    (B, "SELECT MIN(order_id), MAX(order_id), SUM(quantity), AVG(amount_text) FROM orders"),
    (B, "SELECT COUNT(DISTINCT customer_email) AS customers FROM orders"),
    (B, "SELECT DISTINCT region FROM orders ORDER BY region"),
    (
        B,
        "SELECT order_id, CASE WHEN quantity >= 5 THEN 'big' WHEN quantity IS NULL THEN 'none' "
        "ELSE 'small' END AS size FROM orders",
    ),
    (B, "SELECT COALESCE(region, 'unknown') AS r, COUNT(*) FROM orders GROUP BY 1"),
    (B, "SELECT NULLIF(region, 'North') AS r FROM orders"),
    (B, "SELECT order_id, quantity * 2 AS dbl, quantity + 1 AS inc FROM orders"),
    (B, "SELECT ROUND(AVG(amount_text), 2) AS avg_amount FROM orders"),
    (B, "SELECT ABS(quantity - 5) AS d FROM orders"),
    (B, "SELECT CAST(amount_text AS REAL) AS amount FROM orders"),
    (B, "SELECT UPPER(region) || '-' || LOWER(category) AS k FROM orders"),
    (B, "SELECT SUBSTR(category, 1, 3) AS c3, LENGTH(category) AS len FROM orders"),
    (B, "SELECT TRIM(notes) AS n, REPLACE(category, 'e', 'E') AS c FROM orders"),
    (B, "SELECT * FROM orders WHERE category LIKE 'Elec%'"),
    (B, "SELECT * FROM orders WHERE region IN ('North', 'South') AND quantity BETWEEN 2 AND 4"),
    (B, "SELECT * FROM orders WHERE NOT (region = 'East') OR quantity IS NULL"),
    (
        B,
        "SELECT order_id, ROW_NUMBER() OVER (PARTITION BY region ORDER BY order_id) AS rn "
        "FROM orders",
    ),
    (
        B,
        "SELECT order_id, RANK() OVER (ORDER BY quantity DESC) AS rk, "
        "DENSE_RANK() OVER (ORDER BY quantity DESC) AS drk FROM orders",
    ),
    (
        B,
        "SELECT order_id, SUM(quantity) OVER (ORDER BY order_id ROWS BETWEEN 2 PRECEDING "
        "AND CURRENT ROW) AS rolling FROM orders",
    ),
    (B, "SELECT order_id, LAG(quantity) OVER (ORDER BY order_id) AS prev FROM orders"),
    (B, "SELECT order_id, LEAD(quantity, 2) OVER (ORDER BY order_id) AS nxt FROM orders"),
    (B, "SELECT order_id, NTILE(4) OVER (ORDER BY order_id) AS q FROM orders"),
    (
        B,
        "WITH by_region AS (SELECT region, SUM(quantity) AS qty FROM orders GROUP BY region) "
        "SELECT * FROM by_region ORDER BY qty DESC",
    ),
    (
        B,
        "WITH a AS (SELECT region, COUNT(*) AS n FROM orders GROUP BY region), "
        "b AS (SELECT region, SUM(quantity) AS q FROM orders GROUP BY region) "
        "SELECT a.region, a.n, b.q FROM a JOIN b ON a.region = b.region",
    ),
    (
        B,
        "WITH a AS (SELECT * FROM orders WHERE quantity > 3) "
        "SELECT a.region, COUNT(*) FROM a LEFT JOIN orders o ON o.order_id = a.order_id "
        "GROUP BY a.region",
    ),
    (B, "SELECT region FROM orders WHERE quantity > 5 UNION SELECT region FROM orders"),
    (B, "SELECT category FROM orders UNION ALL SELECT region FROM orders LIMIT 20"),
    (B, "SELECT region FROM orders INTERSECT SELECT region FROM orders WHERE quantity > 2"),
    (B, "SELECT region FROM orders EXCEPT SELECT region FROM orders WHERE region = 'North'"),
    (
        B,
        "SELECT * FROM (SELECT region, COUNT(*) AS n FROM orders GROUP BY region) AS t "
        "WHERE t.n > 1",
    ),
    (
        B,
        "SELECT order_id FROM orders WHERE quantity > (SELECT AVG(quantity) FROM orders)",
    ),
    (
        B,
        "SELECT o.order_id, (SELECT COUNT(*) FROM orders i WHERE i.region = o.region) AS same "
        "FROM orders o",
    ),
    (
        B,
        "SELECT * FROM orders o WHERE EXISTS (SELECT 1 FROM orders p WHERE p.order_id = o.order_id)",
    ),
    (B, "SELECT a.order_id FROM orders a JOIN orders b ON a.order_id = b.order_id LIMIT 10"),
    (B, 'SELECT "order_id", "Region" FROM "Orders"'),
    (B, "SELECT order_id FROM ORDERS"),
    (B, "SELECT 1 + 1 AS two"),
    (B, "SELECT order_id FROM orders /* trailing comment */ ;"),
    (B, "SELECT * FROM orders WHERE notes = 'DROP TABLE orders; --'"),
    (B, "SELECT 'sqlite_master' AS s, 'read_csv(x)' AS t FROM orders LIMIT 1"),
    (B, "SELECT GROUP_CONCAT(DISTINCT region) FROM orders"),
    (B, "SELECT MAX(order_date) AS last_day, MIN(order_date) AS first_day FROM orders"),
    # DuckDB dialect (CSV datasets)
    (D, "SELECT DATE_TRUNC('month', order_date) AS m, COUNT(*) FROM orders GROUP BY 1 ORDER BY 1"),
    (D, "SELECT EXTRACT(year FROM order_date) AS y, SUM(quantity) FROM orders GROUP BY 1"),
    (D, "SELECT STRFTIME(order_date, '%Y-%m') AS ym, COUNT(*) FROM orders GROUP BY ym"),
    (D, "SELECT order_id FROM orders WHERE order_date >= DATE '2025-06-01'"),
    (D, "SELECT order_date + INTERVAL 7 DAY AS due FROM orders"),
    (D, "SELECT DATE_DIFF('day', MIN(order_date), MAX(order_date)) AS span FROM orders"),
    (D, "SELECT YEAR(order_date) AS y, MONTH(order_date) AS m, COUNT(*) FROM orders GROUP BY ALL"),
    (D, "SELECT order_id, quantity::DOUBLE / 2 AS half FROM orders"),
    (D, "SELECT MEDIAN(quantity), STDDEV(quantity) FROM orders"),
    (D, "SELECT COUNT(*) FILTER (WHERE region = 'North') AS north FROM orders"),
    (
        D,
        "SELECT region, order_id FROM orders "
        "QUALIFY ROW_NUMBER() OVER (PARTITION BY region ORDER BY order_id) = 1",
    ),
    (D, "SELECT order_id FROM orders WHERE category ILIKE 'elec%'"),
    (D, "SELECT DATE_PART('dow', order_date) AS dow, COUNT(*) FROM orders GROUP BY 1"),
    (D, "SELECT SPLIT_PART(customer_email, '@', 2) AS domain FROM orders"),
    # SQLite dialect
    (S, "SELECT STRFTIME('%Y-%m', order_date) AS ym, COUNT(*) FROM orders GROUP BY ym"),
    (S, "SELECT DATE(order_date, '+7 days') AS due FROM orders"),
    (S, "SELECT JULIANDAY(MAX(order_date)) - JULIANDAY(MIN(order_date)) AS span FROM orders"),
    (S, "SELECT order_id FROM orders WHERE order_date >= '2025-06-01'"),
    (S, "SELECT IFNULL(region, '?') AS r, TOTAL(quantity) FROM orders GROUP BY 1"),
    (S, "SELECT IIF(quantity > 5, 'big', 'small') AS s FROM orders"),
    (S, "SELECT INSTR(customer_email, '@') AS at_pos FROM orders"),
    (S, "SELECT PRINTF('%05d', order_id) AS padded FROM orders"),
]


# --------------------------------------------------------------------------- #
# Sample data helpers (everything lives under a pytest tmp dir)
# --------------------------------------------------------------------------- #

_REPO_ROOT = Path(__file__).resolve().parents[2]


def make_sample_csv(out: Path) -> Path:
    """Run scripts/make_sample_data.py with its output redirected to ``out``."""
    spec = importlib.util.spec_from_file_location(
        "make_sample_data", _REPO_ROOT / "scripts" / "make_sample_data.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    vars(module)["OUT"] = out
    with contextlib.redirect_stdout(io.StringIO()):
        module.main()
    return out


def make_sample_sqlite(csv_path: Path, out: Path) -> Path:
    """The same rows as the sample CSV, as a SQLite table ``orders``."""
    with csv_path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    con = sqlite3.connect(out)
    try:
        con.execute(
            "CREATE TABLE orders (order_id INTEGER, order_date TEXT, category TEXT, "
            "region TEXT, amount_text REAL, quantity INTEGER, customer_email TEXT, notes TEXT)"
        )
        con.executemany(
            "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [tuple(r[c] if r[c] != "" else None for c in COLUMNS) for r in rows],
        )
        con.commit()
    finally:
        con.close()
    return out


@dataclass
class Env:
    settings: Any
    client: Any
    tmp: Path

    def upload(self, filename: str, data: bytes) -> str:
        r = self.client.post(
            "/api/datasets", files={"file": (filename, data, "application/octet-stream")}
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def tables(self, dataset_id: str) -> list[str]:
        r = self.client.get(f"/api/datasets/{dataset_id}")
        assert r.status_code == 200, r.text
        return [t["name"] for t in r.json()["schema"]["tables"]]


@contextlib.contextmanager
def app_env(tmp: Path) -> Iterator[Env]:
    """A real app over a temp DATA_DIR; restores global settings afterwards."""
    from app.core import config as config_module
    from app.core import db as db_module
    from app.core.config import Settings
    from app.main import create_app
    from fastapi.testclient import TestClient

    original = _ORIGINAL_GET_SETTINGS
    if hasattr(original, "cache_clear"):
        original.cache_clear()
    settings = Settings(DATA_DIR=str(tmp / "data"))
    mp = pytest.MonkeyPatch()
    mp.setattr(config_module, "settings", settings, raising=False)
    mp.setattr(config_module, "get_settings", lambda: settings, raising=False)
    try:
        db_module.reset_session_factory(settings)
        app = create_app(settings)
        app.dependency_overrides[original] = lambda: settings
        with TestClient(app) as client:
            yield Env(settings=settings, client=client, tmp=tmp)
    finally:
        mp.undo()


def expand(cases: list[tuple[str, str]], dialect: str) -> list[str]:
    """The SQL of every case that applies to ``dialect``."""
    return [sql for d, sql in cases if d in (B, dialect)]
