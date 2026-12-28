"""Shared types between the SQL guard/executor (Agent A) and the chat service (Agent B).

This file is the Phase 3 interface contract (docs/contract/phase3.md, "Python
interfaces"). Changing it needs the orchestrator; both sides code against it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from ..core.errors import AppError


class Dialect(StrEnum):
    DUCKDB = "duckdb"  # CSV datasets
    SQLITE = "sqlite"  # SQLite datasets


@dataclass(frozen=True)
class GuardedQuery:
    """A query that passed the guard. ``sql`` is the rewritten text that will run.

    ``tables`` are the dataset tables it reads (cleaned names). ``limit`` is the row
    cap the guard enforced on the outermost SELECT.
    """

    sql: str
    dialect: Dialect
    tables: frozenset[str]
    limit: int
    # False when the query's own LIMIT is below the app's row cap, so stopping there is
    # what was asked for and not a truncation.
    capped: bool = True


@dataclass(frozen=True)
class ResultColumn:
    name: str
    type: str  # engine type name, e.g. "BIGINT", "VARCHAR", "DOUBLE", "DATE"


@dataclass
class QueryResult:
    columns: list[ResultColumn]
    rows: list[list[Any]]  # JSON-safe values only (str/int/float/bool/None)
    row_count: int
    truncated: bool  # True when the app's row cap cut the result
    elapsed_ms: float
    masked_columns: list[str] = field(default_factory=list)  # output names masked as PII


class SqlRejected(AppError):
    """The guard refused a query. ``reason`` is a stable code; message has no cell text.

    Reasons: parse_error, not_select, multi_statement, forbidden_statement,
    forbidden_table, forbidden_function, unknown_column, too_complex.
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__("sql_rejected", message, status_code=422)
        self.reason = reason


class QueryTimeout(AppError):
    def __init__(self, message: str = "The query took too long and was stopped.") -> None:
        super().__init__("query_timeout", message, status_code=408)


class QueryError(AppError):
    """The database refused or failed the query. ``message`` never quotes cell values."""

    def __init__(self, message: str = "The query could not be run.") -> None:
        super().__init__("query_error", message, status_code=422)
