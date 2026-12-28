"""SQL executor (G22, G30). Owned by Agent A.

Runs a query that passed :func:`~app.services.sql_guard.guard_sql` against one
dataset, read-only, with a real timeout and a memory cap, and returns JSON-safe,
PII-masked rows.

CSV datasets: an in-memory DuckDB connection loads the CSV (through the shared
``utf8_csv`` / ``read_csv_sql`` reader) into a table with the cleaned column names,
then locks itself down: no external access (files, network, extensions), no
replacement scans, no temp spill directory, a memory limit, few threads and a
locked configuration. A timer calls ``interrupt()`` at the deadline.

SQLite datasets: the file is opened ``mode=ro``. Temp views expose the cleaned
column names where they differ from the stored ones. Then ``query_only``, limits
(no ATTACH, value length, compound selects, expression depth) and an authorizer
that allows only SELECT, column reads of user tables and allowlisted functions.
A progress handler aborts the query at the deadline. SQLite has no per-connection
heap cap; see the handoff notes for what bounds its memory.

The executor re-runs the guard on every query it is handed, so a forged
:class:`GuardedQuery` cannot bypass it.
"""

from __future__ import annotations

import datetime as _dt
import math
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import duckdb
from sqlglot import exp

from ..core.config import get_settings
from ..core.errors import AppError, UploadError
from . import dataset as dataset_service
from . import result_masking
from .profiler import quote_ident, scrub_text
from .sql_guard import guard_tree, render, set_limit
from .sql_types import Dialect, GuardedQuery, QueryError, QueryResult, QueryTimeout, ResultColumn

MAX_CELL_CHARS = 1_000
MAX_ERROR_CHARS = 300
DUCKDB_THREADS = 2
SQLITE_MAX_VALUE_BYTES = 16 * 1024 * 1024
_SQLITE_PROGRESS_STEPS = 1_000

# Functions SQLite may call while running a guarded query (the authorizer denies
# every other one, e.g. load_extension, sqlite_version, zeroblob, randomblob).
SQLITE_FUNCTIONS = frozenset(
    {
        "abs", "avg", "count", "sum", "total", "min", "max", "group_concat", "string_agg",
        "round", "length", "octet_length", "lower", "upper", "substr", "substring", "trim",
        "ltrim", "rtrim", "replace", "instr", "coalesce", "ifnull", "iif", "if", "nullif",
        "date", "time", "datetime", "julianday", "unixepoch", "strftime", "timediff",
        "printf", "format", "typeof", "like", "glob", "sign", "ceil", "ceiling", "floor",
        "sqrt", "pow", "power", "exp", "ln", "log", "log10", "log2", "mod", "pi", "trunc",
        "row_number", "rank", "dense_rank", "percent_rank", "cume_dist", "ntile", "lag",
        "lead", "first_value", "last_value", "nth_value", "hex", "unicode", "char",
        "quote", "random", "concat", "concat_ws", "likely", "unlikely", "likelihood",
        "current_date", "current_time", "current_timestamp", "median",
    }
)  # fmt: skip


# --------------------------------------------------------------------------- #
# Dataset lookup
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class DatasetSource:
    id: str
    kind: str  # "csv" | "sqlite"
    path: str
    display_name: str
    tables: list[dict] = field(default_factory=list)  # dataset detail ``schema.tables``

    @property
    def dialect(self) -> Dialect:
        return Dialect.DUCKDB if self.kind == "csv" else Dialect.SQLITE

    @property
    def table_names(self) -> list[str]:
        return [t["name"] for t in self.tables]


def load_dataset(dataset_id: str, settings=None) -> DatasetSource:
    """Resolve a dataset id to its source file and its public (cleaned) schema."""
    from ..core.db import get_session_factory
    from ..models import dataset as dataset_model

    settings = settings or get_settings()
    db = get_session_factory()()
    try:
        row = db.get(dataset_model.Dataset, dataset_id)
    finally:
        db.close()
    if row is None or row.status != "ready":
        raise AppError("not_found", "Dataset not found", status_code=404)
    source_name = "source.csv" if row.kind == "csv" else "source.db"
    path = os.path.join(settings.DATA_DIR, "datasets", dataset_id, source_name)
    try:
        if row.kind == "csv":
            schema = dataset_service.inspect_csv(path, row.display_name)
        else:
            schema = dataset_service.inspect_sqlite(path)
    except (UploadError, OSError) as exc:
        raise AppError("not_found", "Dataset storage is unavailable", status_code=404) from exc
    return DatasetSource(
        id=dataset_id,
        kind=row.kind,
        path=path,
        display_name=row.display_name,
        tables=schema["tables"],
    )


# --------------------------------------------------------------------------- #
# Connections
# --------------------------------------------------------------------------- #


def connect(ds: DatasetSource, *, memory_limit_mb: int):
    """Open a locked-down, read-only connection exposing the cleaned names."""
    if ds.kind == "csv":
        return _connect_duckdb(ds, memory_limit_mb)
    return _connect_sqlite(ds, memory_limit_mb)


def _connect_duckdb(ds: DatasetSource, memory_limit_mb: int) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(
        database=":memory:",
        config={
            "memory_limit": f"{int(memory_limit_mb)}MB",
            "threads": DUCKDB_THREADS,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            "allow_community_extensions": False,
        },
    )
    try:
        table = ds.tables[0]
        clean = [c["name"] for c in table["columns"]]
        with dataset_service.csv_source(ds.path) as source:
            stored = [str(r[0]) for r in con.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()]
            if len(stored) != len(clean):
                raise QueryError("The dataset could not be loaded for querying.")
            cols = ", ".join(
                f"{quote_ident(s)} AS {quote_ident(c)}" for s, c in zip(stored, clean, strict=True)
            )
            con.execute(f"CREATE TABLE {quote_ident(table['name'])} AS SELECT {cols} FROM {source}")
        for statement in (
            "SET python_enable_replacements = false",
            "SET temp_directory = ''",
            "SET enable_external_access = false",
            "SET lock_configuration = true",
        ):
            con.execute(statement)
    except QueryError:
        con.close()
        raise
    except duckdb.Error as exc:
        con.close()
        raise QueryError("The dataset could not be loaded for querying.") from exc
    except BaseException:
        con.close()
        raise
    return con


def _sqlite_authorizer(action, arg1, arg2, _db_name, _source):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        if isinstance(arg1, str) and arg1.lower().startswith("sqlite_"):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        if isinstance(arg2, str) and arg2.lower() in SQLITE_FUNCTIONS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_DENY


def _connect_sqlite(ds: DatasetSource, memory_limit_mb: int) -> sqlite3.Connection:
    uri = f"file:{os.path.abspath(ds.path).replace(os.sep, '/')}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise QueryError("The dataset could not be opened for querying.") from exc
    try:
        if hasattr(con, "enable_load_extension"):
            con.enable_load_extension(False)
        for table in ds.tables:
            qtable = quote_ident(table["name"])
            live = [str(r[1]) for r in con.execute(f"PRAGMA main.table_info({qtable})")]
            clean = [c["name"] for c in table["columns"]]
            if len(live) != len(clean):
                raise QueryError("The dataset could not be loaded for querying.")
            if live != clean:
                cols = ", ".join(
                    f"{quote_ident(s)} AS {quote_ident(c)}"
                    for s, c in zip(live, clean, strict=True)
                )
                # Unqualified names resolve to temp first, so the view shadows the table.
                con.execute(f"CREATE TEMP VIEW {qtable} AS SELECT {cols} FROM main.{qtable}")
        con.execute(f"PRAGMA cache_size = -{max(1024, int(memory_limit_mb) * 1024)}")
        con.execute("PRAGMA query_only = 1")
        con.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, SQLITE_MAX_VALUE_BYTES)
        con.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 64)
        con.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 250)
        con.set_authorizer(_sqlite_authorizer)
    except QueryError:
        con.close()
        raise
    except sqlite3.Error as exc:
        con.close()
        raise QueryError("The dataset could not be loaded for querying.") from exc
    except BaseException:
        con.close()
        raise
    return con


# --------------------------------------------------------------------------- #
# Execution
# --------------------------------------------------------------------------- #


def execute_query(
    dataset_id: str,
    query: GuardedQuery,
    *,
    timeout_seconds: float,
    memory_limit_mb: int,
    settings=None,
) -> QueryResult:
    """Run a guarded query against the dataset, read-only, and return masked results.

    Blocking: callers in async code use ``asyncio.to_thread``. Tables and columns are
    exposed under the cleaned names from dataset detail. PII columns in the result
    are masked (G30). Raises :class:`QueryTimeout` or :class:`QueryError` (and
    :class:`SqlRejected` if the query does not pass the guard again).
    """
    started = time.monotonic()
    settings = settings or get_settings()
    ds = load_dataset(dataset_id, settings)
    if Dialect(query.dialect) != ds.dialect:
        raise QueryError(
            "The query was checked for a different SQL dialect than this dataset uses."
        )

    tree, _tables, limit = guard_tree(
        query.sql, dialect=ds.dialect, allowed_tables=ds.table_names, max_rows=max(1, query.limit)
    )
    limit = min(limit, max(0, query.limit))
    identifiers = _known_identifiers(ds, tree)
    run_tree = tree.copy()
    set_limit(run_tree, limit + 1)  # one extra row tells us whether the result was cut
    sql = render(run_tree, ds.dialect)

    con = connect(ds, memory_limit_mb=memory_limit_mb)
    try:
        if ds.kind == "csv":
            names, types, raw_rows = _run_duckdb(con, sql, limit + 1, timeout_seconds, identifiers)
        else:
            names, types, raw_rows = _run_sqlite(con, sql, limit + 1, timeout_seconds, identifiers)
    finally:
        con.close()

    truncated = query.capped and len(raw_rows) > limit
    rows = [[json_safe(v) for v in row] for row in _whole_days(raw_rows[:limit])]
    if types is None:
        types = [_sqlite_type(rows, i) for i in range(len(names))]
    # G30: mask every output column traced to a PII (or unprofiled) source column.
    sources = result_masking.trace_sources(tree, ds.dialect, ds.tables)
    hints = result_masking.dataset_hints(ds.id, ds.tables, settings)
    rows, masked = result_masking.mask_rows(names, rows, sources=sources, hints=hints)
    return QueryResult(
        columns=[ResultColumn(name=n, type=t) for n, t in zip(names, types, strict=True)],
        rows=rows,
        row_count=len(rows),
        truncated=truncated,
        elapsed_ms=round((time.monotonic() - started) * 1000, 2),
        masked_columns=masked,
    )


def _run_duckdb(con, sql: str, fetch: int, timeout: float, identifiers: set[str]):
    if len(con.extract_statements(sql)) != 1:
        raise QueryError("Only one statement can run.")
    timed_out = threading.Event()

    def _fire() -> None:
        timed_out.set()
        con.interrupt()

    timer = threading.Timer(max(0.0, float(timeout)), _fire)
    timer.daemon = True
    timer.start()
    try:
        cur = con.execute(sql)
        raw_rows = cur.fetchmany(fetch)
        description = cur.description or []
    except duckdb.Error as exc:
        if timed_out.is_set() or isinstance(exc, duckdb.InterruptException):
            raise QueryTimeout() from None
        raise QueryError(sanitize_error(exc, identifiers)) from None
    finally:
        timer.cancel()
    return [str(d[0]) for d in description], [str(d[1]) for d in description], raw_rows


def _run_sqlite(con, sql: str, fetch: int, timeout: float, identifiers: set[str]):
    deadline = time.monotonic() + max(0.0, float(timeout))
    timed_out = threading.Event()

    def _progress() -> int:
        if time.monotonic() > deadline:
            timed_out.set()
            return 1
        return 0

    con.set_progress_handler(_progress, _SQLITE_PROGRESS_STEPS)
    try:
        cur = con.execute(sql)
        raw_rows = cur.fetchmany(fetch)
        description = cur.description or []
    except sqlite3.Error as exc:
        if timed_out.is_set():
            raise QueryTimeout() from None
        raise QueryError(sanitize_error(exc, identifiers)) from None
    finally:
        con.set_progress_handler(None, 0)
    return [str(d[0]) for d in description], None, raw_rows


def _sqlite_type(rows: list[list[Any]], index: int) -> str:
    for row in rows:
        v = row[index]
        if v is None:
            continue
        if v == "[binary]":
            return "BLOB"
        if isinstance(v, bool) or isinstance(v, int):
            return "INTEGER"
        if isinstance(v, float):
            return "REAL"
        return "TEXT"
    return "NULL"


# --------------------------------------------------------------------------- #
# Values
# --------------------------------------------------------------------------- #


def _whole_days(rows: list) -> list:
    """Timestamps become dates in columns that hold only midnights, such as date_trunc results."""
    days = [
        any(v is not None for v in column)
        and all(
            v is None or (isinstance(v, _dt.datetime) and v.time() == _dt.time.min and not v.tzinfo)
            for v in column
        )
        for column in zip(*rows, strict=True)
    ]
    if not any(days):
        return rows
    return [
        [v.date() if v and day else v for v, day in zip(row, days, strict=True)] for row in rows
    ]


def json_safe(v: Any) -> Any:
    """Convert an engine value to str/int/float/bool/None; strings are PII-scrubbed."""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, Decimal):
        f = float(v)
        return f if math.isfinite(f) else None
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "[binary]"
    if isinstance(v, (_dt.datetime, _dt.date, _dt.time)):
        return v.isoformat()
    text = v if isinstance(v, str) else str(v)
    text = text[: MAX_CELL_CHARS * 4]
    text = scrub_text(text)
    if len(text) > MAX_CELL_CHARS:
        text = text[: MAX_CELL_CHARS - 1] + "…"
    return text


# --------------------------------------------------------------------------- #
# Error messages
# --------------------------------------------------------------------------- #

_SIMPLE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_SINGLE_QUOTED_RE = re.compile(r"'(?:[^']|'')*'?")
_DOUBLE_QUOTED_RE = re.compile(r'"((?:[^"]|"")*)"?')
_WIN_PATH_RE = re.compile(r"(?i)(?<![A-Za-z])[A-Z]:[\\/][^\s,;)\]]*")
_POSIX_PATH_RE = re.compile(r"(?<![\w.])/(?:[^\s/,;)\]]+/)+[^\s,;)\]]*")
_NUMBER_RE = re.compile(r"(?<![\w.])[-+]?\d[\d.,:_\-]*(?![\w])")


def _known_identifiers(ds: DatasetSource, tree: exp.Expr) -> set[str]:
    names: set[str] = set()
    for table in ds.tables:
        names.add(table["name"].lower())
        names.update(c["name"].lower() for c in table["columns"])
    for ident in tree.find_all(exp.Identifier):
        if _SIMPLE_IDENT_RE.match(ident.name):
            names.add(ident.name.lower())
    return names


def sanitize_error(error: BaseException | str, identifiers: set[str]) -> str:
    """An engine error message safe to show the user and the model.

    Keeps the error class (``Binder Error: ...``) and double-quoted identifiers the
    dataset or query defines. Drops everything after the first line (DuckDB's
    ``LINE 1:`` echo of the query), every single-quoted string, other quoted text,
    file paths and numbers, scrubs inline PII, and caps the length.
    """
    text = str(error).replace("\r", "\n").split("\n", 1)[0]
    known = {i.lower() for i in identifiers}

    def _double(m: re.Match[str]) -> str:
        inner = m.group(1)
        parts = inner.split(".")
        if inner and all(p.lower() in known for p in parts):
            return f'"{inner}"'
        return '"?"'

    text = _SINGLE_QUOTED_RE.sub("'?'", text)
    text = _DOUBLE_QUOTED_RE.sub(_double, text)
    text = _WIN_PATH_RE.sub("[path]", text)
    text = _POSIX_PATH_RE.sub("[path]", text)
    text = _NUMBER_RE.sub("?", text)
    text = scrub_text(text).strip() or "The query could not be run."
    if len(text) > MAX_ERROR_CHARS:
        text = text[: MAX_ERROR_CHARS - 1] + "…"
    return text
