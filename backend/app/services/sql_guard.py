"""SQL guard (G18-G21). Owned by Agent A.

Every query the model writes passes through :func:`guard_sql` before it runs. The
guard parses the SQL with sqlglot in the dataset's dialect and accepts only one
read-only SELECT (CTEs and set operations allowed) built from an allowlist of
expression nodes and functions, over the dataset's own tables. It then forces an
outermost ``LIMIT`` of at most ``max_rows`` and regenerates the SQL from the
checked syntax tree, so the engine never sees the original text (comments, stacked
statements and tokenizer tricks are dropped with it).

Rejection messages are fed back to the model. They name identifiers and node
types at most, never a literal from the SQL.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Collection

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.expressions.core import Expr
from sqlglot.expressions.ddl import DDL
from sqlglot.expressions.dml import DML

from .sql_types import Dialect, GuardedQuery, SqlRejected

# sqlglot logs unsupported-syntax warnings that quote the whole SQL text (which can
# hold values the model copied from samples). Nothing from it may reach the logs.
logging.getLogger("sqlglot").setLevel(logging.CRITICAL)

MAX_SQL_CHARS = 20_000
MAX_NODES = 5_000
MAX_DEPTH = 200

SQLGLOT_DIALECT = {Dialect.DUCKDB: "duckdb", Dialect.SQLITE: "sqlite"}

# --------------------------------------------------------------------------- #
# Allowlists
# --------------------------------------------------------------------------- #

_STRUCTURAL_NAMES = (
    # query shape
    "Select", "Union", "Intersect", "Except", "With", "CTE", "TableAlias", "Subquery",
    "From", "Join", "Where", "Group", "Having", "Order", "Ordered", "Limit", "Offset",
    "Qualify", "Window", "WindowSpec", "Distinct", "Alias", "Column", "Identifier",
    "Star", "Table", "Tuple", "Filter", "WithinGroup", "IgnoreNulls", "RespectNulls",
    # values
    "Literal", "Null", "Boolean", "DataType", "DataTypeParam", "Interval", "Var",
    "Paren",
    # predicates and operators
    "And", "Or", "Not", "Xor", "EQ", "NEQ", "GT", "GTE", "LT", "LTE", "NullSafeEQ",
    "NullSafeNEQ", "Is", "In", "Between", "Like", "ILike", "Glob", "SimilarTo",
    "RegexpLike", "RegexpFullMatch", "Escape", "Exists", "Any", "All", "Add", "Sub",
    "Mul", "Div", "IntDiv", "Mod", "Neg", "DPipe", "BitwiseAnd", "BitwiseOr",
    "BitwiseXor", "BitwiseNot", "BitwiseLeftShift", "BitwiseRightShift", "Collate",
)  # fmt: skip

FUNCTION_NAMES = (
    # conditional / casts
    "Case", "If", "Coalesce", "Nullif", "Cast", "TryCast", "Greatest", "Least",
    # aggregates
    "Count", "CountIf", "Sum", "Avg", "Min", "Max", "Stddev", "StddevPop", "StddevSamp",
    "Variance", "VariancePop", "Median", "Mode", "PercentileCont", "PercentileDisc",
    "Quantile", "ApproxDistinct", "GroupConcat", "First", "Last", "AnyValue", "Corr",
    "CovarPop", "CovarSamp", "LogicalAnd", "LogicalOr",
    # window functions
    "RowNumber", "Rank", "DenseRank", "PercentRank", "CumeDist", "Ntile", "Lag", "Lead",
    "FirstValue", "LastValue", "NthValue",
    # math
    "Abs", "Round", "Ceil", "Floor", "Sqrt", "Pow", "Exp", "Ln", "Log", "Sign", "Trunc",
    "Pi", "IsNan", "IsInf", "WidthBucket",
    # strings
    "Lower", "Upper", "Length", "BitLength", "Substring", "Trim", "Concat", "ConcatWs",
    "Replace", "Left", "Right", "StrPosition", "Initcap", "Pad", "Reverse", "SplitPart",
    "RegexpExtract", "RegexpReplace", "StartsWith", "EndsWith", "Contains", "Ascii",
    "Chr", "Unicode", "Hex", "Typeof", "Format", "MD5",
    # dates and times
    "CurrentDate", "CurrentTimestamp", "DateTrunc", "TimestampTrunc", "TimeTrunc",
    "Extract", "Year", "Month", "Day", "DayOfWeek", "DayOfMonth", "DayOfYear", "Week",
    "WeekOfYear", "Quarter", "Hour", "Minute", "Second", "DateAdd", "DateSub",
    "DateDiff", "TimestampAdd", "TimestampSub", "TimestampDiff", "TimeToStr",
    "StrToTime", "StrToDate", "TsOrDsToDate", "TsOrDsToTimestamp", "TimeStrToTime",
    "DateFromParts", "LastDay", "Dayname", "Monthname", "TimeToUnix", "UnixToTime",
    "Date", "Datetime", "Time", "TsOrDsAdd", "TsOrDsDiff",
)  # fmt: skip

# Functions sqlglot does not model (``exp.Anonymous``). Only these pure, well-known
# scalar/aggregate functions may appear; every other unknown name is rejected.
ANONYMOUS_ALLOWED = frozenset(
    {
        "date_part", "datepart", "now", "today", "age", "julianday", "unixepoch",
        "date", "datetime", "time", "total", "printf", "octet_length", "date_sub",
        "quantile_cont", "regexp_matches", "make_date", "epoch", "to_timestamp",
        "strptime",
    }
)  # fmt: skip

# Never allowed, whatever sqlglot parses them into (defence in depth; the allowlists
# above already exclude them).
BLOCKED_FUNCTION_NAMES = frozenset(
    {
        "read_csv", "read_csv_auto", "read_parquet", "parquet_scan", "read_json",
        "read_json_auto", "read_json_objects", "read_ndjson", "read_text", "read_blob",
        "glob", "sniff_csv", "httpfs", "http_get", "sqlite_scan", "sqlite_attach",
        "postgres_scan", "mysql_scan", "attach", "detach", "load_extension",
        "load", "install", "readfile", "writefile", "edit", "fts3_tokenizer",
        "current_setting", "getenv", "set_config", "pragma", "query", "query_table",
        "iceberg_scan", "delta_scan", "zipfile", "sqlar_compress", "sqlar_uncompress",
        "system", "shell", "pg_read_file", "lo_import", "lo_export", "copy",
    }
)  # fmt: skip
_BLOCKED_FUNCTION_PREFIXES = ("duckdb_", "pragma_", "read_", "sqlite_", "pg_")

_BLOCKED_TABLES = frozenset(
    {"sqlite_master", "sqlite_schema", "sqlite_temp_master", "sqlite_temp_schema",
     "information_schema", "pg_catalog", "sqlite_sequence", "sqlite_stat1"}
)  # fmt: skip
_BLOCKED_TABLE_PREFIXES = ("sqlite_", "duckdb_", "pg_", "information_schema", "pragma_")

# Statement-like nodes, so the rejection can say what was refused.
_STATEMENT_NAMES = (
    "Create", "Drop", "Insert", "Update", "Delete", "Merge", "Alter", "AlterColumn",
    "Pragma", "Attach", "Detach", "Copy", "Set", "SetItem", "Use", "Install", "Load",
    "Export", "Command", "Transaction", "Commit", "Rollback", "Into", "Describe",
    "Show", "Cache", "Uncache", "Refresh", "Analyze", "TruncateTable", "Grant",
    "Revoke", "Comment", "Summarize", "Kill", "LoadData", "Returning",
)  # fmt: skip


def _classes(names: tuple[str, ...]) -> frozenset[type]:
    return frozenset(c for n in names if isinstance(c := getattr(exp, n, None), type))


_STRUCTURAL = _classes(_STRUCTURAL_NAMES)
_FUNCTIONS = _classes(FUNCTION_NAMES)
_STATEMENTS = _classes(_STATEMENT_NAMES)
_ALLOWED = _STRUCTURAL | _FUNCTIONS

_SIMPLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def ascii_lower(name: str) -> str:
    """Case-fold the way DuckDB and SQLite match identifiers (ASCII letters only)."""
    return name.translate(_ASCII_LOWER)


def _show(name: str) -> str:
    """An identifier safe to quote back to the model, or a neutral placeholder."""
    return name if _SIMPLE_NAME_RE.match(name) else "(name not shown)"


# --------------------------------------------------------------------------- #
# Public entry points
# --------------------------------------------------------------------------- #


def guard_sql(
    sql: str, *, dialect: Dialect, allowed_tables: Collection[str], max_rows: int
) -> GuardedQuery:
    """Parse ``sql`` with sqlglot in ``dialect`` and return the query that may run.

    Raises :class:`SqlRejected` unless it is one read-only SELECT (CTEs/UNION ok)
    over ``allowed_tables`` only, with no file/network/extension/system functions.
    The result always has an outer LIMIT of at most ``max_rows``.
    """
    tree, tables, limit = guard_tree(
        sql, dialect=dialect, allowed_tables=allowed_tables, max_rows=max_rows
    )
    return GuardedQuery(
        sql=render(tree, dialect),
        dialect=Dialect(dialect),
        tables=tables,
        limit=limit,
        capped=limit >= max_rows,
    )


def render(tree: Expr, dialect: Dialect) -> str:
    """Generate SQL for a checked tree, without comments."""
    try:
        return tree.sql(dialect=SQLGLOT_DIALECT[Dialect(dialect)], comments=False)
    except RecursionError as exc:
        raise SqlRejected("too_complex", "The query is too deeply nested.") from exc
    except SqlglotError as exc:
        raise SqlRejected("parse_error", "The query could not be rewritten safely.") from exc


def guard_tree(
    sql: str, *, dialect: Dialect, allowed_tables: Collection[str], max_rows: int
) -> tuple[Expr, frozenset[str], int]:
    """Validate ``sql``; return ``(checked tree, tables read, enforced limit)``.

    Table identifiers in the tree are rewritten to the exact allowed names (quoted)
    and the outermost LIMIT is set. Used by :func:`guard_sql` and again by the
    executor, which re-checks every query it is handed.
    """
    if max_rows < 1:
        raise ValueError("max_rows must be at least 1")
    dialect = Dialect(dialect)
    if not isinstance(sql, str) or not sql.strip():
        raise SqlRejected("parse_error", "The query is empty.")
    if len(sql) > MAX_SQL_CHARS:
        raise SqlRejected("too_complex", f"The query is longer than {MAX_SQL_CHARS} characters.")
    if "\x00" in sql:
        raise SqlRejected("parse_error", "The query contains a NUL character.")

    try:
        statements = [s for s in sqlglot.parse(sql, read=SQLGLOT_DIALECT[dialect]) if s]
    except RecursionError as exc:
        raise SqlRejected("too_complex", "The query is too deeply nested.") from exc
    except SqlglotError as exc:
        raise SqlRejected("parse_error", _parse_message(exc)) from exc
    except Exception as exc:  # sqlglot can raise plain errors on odd input
        raise SqlRejected("parse_error", "The query could not be parsed.") from exc

    if not statements:
        raise SqlRejected("parse_error", "The query is empty.")
    if len(statements) > 1:
        raise SqlRejected(
            "multi_statement", "Only one statement is allowed; remove every ';' separator."
        )
    root = statements[0]
    if not isinstance(root, (exp.Select, exp.SetOperation)):
        raise SqlRejected(
            "not_select",
            f"Only a single SELECT query is allowed (got {type(root).__name__.upper()}).",
        )

    allowed: dict[str, str] = {}
    for name in allowed_tables:
        allowed.setdefault(ascii_lower(name), name)
    tables = _check_nodes(root, allowed)
    limit = _enforce_limit(root, max_rows)
    return root, frozenset(tables), limit


def set_limit(root: Expr, limit: int) -> None:
    """Set (or replace) the outermost LIMIT of ``root``; OFFSET is kept."""
    root.set("limit", exp.Limit(expression=exp.Literal.number(int(limit))))


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #


def _parse_message(exc: SqlglotError) -> str:
    errors = getattr(exc, "errors", None) or []
    if errors and isinstance(errors[0], dict):
        line, col = errors[0].get("line"), errors[0].get("col")
        if isinstance(line, int) and isinstance(col, int):
            return f"The query could not be parsed (syntax error near line {line}, column {col})."
    return "The query could not be parsed."


def _check_nodes(root: Expr, allowed: dict[str, str]) -> set[str]:
    tables: set[str] = set()
    count = 0
    stack: list[tuple[Expr, int]] = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        count += 1
        if count > MAX_NODES:
            raise SqlRejected("too_complex", "The query is too large.")
        if depth > MAX_DEPTH:
            raise SqlRejected("too_complex", "The query is too deeply nested.")
        _check_node(node, allowed, tables)
        for child in node.iter_expressions():
            stack.append((child, depth + 1))
    return tables


def _check_node(node: Expr, allowed: dict[str, str], tables: set[str]) -> None:
    kind = type(node)
    if kind in (exp.Placeholder, exp.Parameter):
        raise SqlRejected(
            "forbidden_statement", "Query parameters and placeholders are not allowed."
        )
    if isinstance(node, exp.Func) and kind not in _STRUCTURAL:
        _check_function(node)
    elif kind not in _ALLOWED:
        if kind in _STATEMENTS or isinstance(node, (DDL, DML)):
            raise SqlRejected(
                "forbidden_statement",
                f"{kind.__name__.upper()} is not allowed; only read-only SELECT queries run.",
            )
        raise SqlRejected("forbidden_statement", f"Unsupported SQL construct: {kind.__name__}.")

    if isinstance(node, exp.Table):
        _check_table(node, allowed, tables)
    elif isinstance(node, exp.CTE):
        if _is_blocked_table(ascii_lower(node.alias_or_name)):
            raise SqlRejected("forbidden_table", "A CTE may not use a system catalog name.")
    elif isinstance(node, exp.Column):
        if node.args.get("db") is not None or node.args.get("catalog") is not None:
            raise SqlRejected(
                "forbidden_table", "Schema- or catalog-qualified column references are not allowed."
            )
    elif isinstance(node, (exp.Limit, exp.Offset)):
        if not _int_literal(node.expression) or node.args.get("offset") is not None:
            raise SqlRejected(
                "forbidden_statement", "LIMIT and OFFSET must be plain non-negative integers."
            )


def _check_function(node: exp.Func) -> None:
    if isinstance(node, exp.Anonymous):
        raw = str(node.name)
        name = ascii_lower(raw)
        if name in ANONYMOUS_ALLOWED and not _is_blocked_function(name):
            return
        raise SqlRejected("forbidden_function", f"Function {_show(raw)} is not allowed.")
    raw = node.sql_name()
    if type(node) in _FUNCTIONS and not _is_blocked_function(ascii_lower(raw)):
        return
    raise SqlRejected("forbidden_function", f"Function {_show(raw)} is not allowed.")


def _is_blocked_function(name: str) -> bool:
    return name in BLOCKED_FUNCTION_NAMES or name.startswith(_BLOCKED_FUNCTION_PREFIXES)


def _is_blocked_table(name: str) -> bool:
    return name in _BLOCKED_TABLES or name.startswith(_BLOCKED_TABLE_PREFIXES)


def _check_table(node: exp.Table, allowed: dict[str, str], tables: set[str]) -> None:
    if not isinstance(node.this, exp.Identifier):
        raise SqlRejected(
            "forbidden_function", "Table functions are not allowed in FROM; query a table."
        )
    if node.args.get("db") is not None or node.args.get("catalog") is not None:
        raise SqlRejected(
            "forbidden_table",
            "Schema- or catalog-qualified table names are not allowed; use the bare table name.",
        )
    if any(v not in (None, False, []) for k, v in node.args.items() if k not in ("this", "alias")):
        raise SqlRejected("forbidden_statement", "This table clause is not supported.")
    raw = node.this.name
    key = ascii_lower(raw)
    if _is_blocked_table(key):
        raise SqlRejected("forbidden_table", "System catalog tables are not allowed.")
    if key in _visible_ctes(node):
        return
    canonical = allowed.get(key)
    if canonical is None:
        names = ", ".join(_show(n) for n in sorted(allowed.values()))
        raise SqlRejected(
            "forbidden_table", f"Unknown table {_show(raw)}. Allowed tables: {names}."
        )
    node.set("this", exp.to_identifier(canonical, quoted=True))
    tables.add(canonical)


def _visible_ctes(node: Expr) -> set[str]:
    names: set[str] = set()
    parent = node.parent
    while parent is not None:
        with_ = parent.args.get("with_") if isinstance(parent, exp.Query) else None
        if isinstance(with_, exp.With):
            names.update(ascii_lower(cte.alias_or_name) for cte in with_.expressions)
        parent = parent.parent
    return names


def _int_literal(node: object) -> bool:
    return (
        isinstance(node, exp.Literal) and not node.is_string and node.is_int and int(node.this) >= 0
    )


def _enforce_limit(root: Expr, max_rows: int) -> int:
    existing = root.args.get("limit")
    if existing is None:
        limit = max_rows
    elif isinstance(existing, exp.Limit) and _int_literal(existing.expression):
        limit = min(int(existing.expression.this), max_rows)
    else:
        raise SqlRejected("forbidden_statement", "The outer LIMIT must be a plain integer.")
    set_limit(root, limit)
    return limit
