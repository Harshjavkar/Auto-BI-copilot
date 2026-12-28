"""SQL guard (G18-G21). Owned by Agent A. Stub until A-M1 lands."""

from __future__ import annotations

from collections.abc import Collection

from .sql_types import Dialect, GuardedQuery


def guard_sql(
    sql: str, *, dialect: Dialect, allowed_tables: Collection[str], max_rows: int
) -> GuardedQuery:
    """Parse ``sql`` with sqlglot in ``dialect`` and return the query that may run.

    Raises :class:`SqlRejected` unless it is one read-only SELECT (CTEs/UNION ok)
    over ``allowed_tables`` only, with no file/network/extension/system functions.
    The result always has an outer LIMIT of at most ``max_rows``.
    """
    raise NotImplementedError("sql_guard.guard_sql lands in A-M1")
