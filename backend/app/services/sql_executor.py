"""SQL executor (G22, G30). Owned by Agent A. Stub until A-M2 lands."""

from __future__ import annotations

from .sql_types import GuardedQuery, QueryResult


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
    are masked (G30). Raises :class:`QueryTimeout` or :class:`QueryError`.
    """
    raise NotImplementedError("sql_executor.execute_query lands in A-M2")
