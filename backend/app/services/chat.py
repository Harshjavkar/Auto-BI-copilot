"""Question -> validated SQL -> masked result (G23-G26, G29).

:class:`ChatEngine` runs one question: build the delimited prompt, call the model, parse
and validate its JSON, guard the SQL, run it, then check the explanation's numbers and the
chart_spec. Bad JSON, truncation, guard rejections and query errors are retried with
sanitized feedback, at most ``LLM_MAX_VALIDATION_ATTEMPTS`` times; failovers do not reset
that count. At most ``LLM_MAX_CALLS_PER_QUESTION`` model calls (failovers included) and
one overall ``CHAT_TOTAL_TIMEOUT_SECONDS`` limit apply (G25).

The guard and executor are Agent A's real functions by default; tests inject fakes.
Query results are never sent to the model.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Optional

from ..core.errors import LLMOutputError, LLMTruncated, ModelUnavailable, QuestionTimeout
from ..schemas.chat import ModelAnswer
from ..schemas.profile import DatasetProfile
from . import sql_executor, sql_guard
from .chart_rules import apply_chart_rules
from .chat_checks import check_number_honesty, sanitize_feedback, validate_chart_spec
from .chat_prompt import build_messages, retry_feedback
from .llm import LLMClient, extract_first_json_object, strip_think_blocks
from .sql_types import Dialect, GuardedQuery, QueryError, QueryResult, SqlRejected

Emit = Callable[[str, dict], Awaitable[None]]


@dataclass
class DatasetContext:
    """What the prompt may contain about one dataset.

    ``tables`` is dataset detail's schema (cleaned names). ``samples`` holds PII-masked
    preview rows per table, empty for ``schema_only``.
    """

    dataset_id: str
    kind: str  # "csv" | "sqlite"
    tables: list[dict]
    profile: Optional[DatasetProfile]
    samples: dict[str, list[list[Optional[str]]]] = field(default_factory=dict)

    @property
    def dialect(self) -> Dialect:
        return Dialect.SQLITE if self.kind == "sqlite" else Dialect.DUCKDB

    @property
    def table_names(self) -> list[str]:
        return [t["name"] for t in self.tables]


@dataclass
class AnswerOutcome:
    sql: str  # the guarded SQL that ran
    explanation: Optional[str]
    explanation_flagged: bool
    chart_spec: Optional[dict]
    result: QueryResult
    model: str
    attempts: int


class _CallBudgetExhausted(Exception):
    pass


def parse_model_answer(content: str) -> ModelAnswer:
    """Strip ``<think>`` blocks and fences, take the first JSON object, validate it."""
    candidate = extract_first_json_object(strip_think_blocks(content))
    if candidate is None:
        raise ValueError("no JSON object found")
    try:
        return ModelAnswer.model_validate_json(candidate)
    except Exception:
        raise ValueError("JSON did not match the required shape") from None


class ChatEngine:
    def __init__(
        self,
        settings,
        llm: LLMClient,
        *,
        guard: Optional[Callable[..., GuardedQuery]] = None,
        executor: Optional[Callable[..., QueryResult]] = None,
    ) -> None:
        self.settings = settings
        self.llm = llm
        # Looked up at call time so Agent A's implementations are always the ones used.
        self._guard = guard
        self._executor = executor

    @property
    def guard(self) -> Callable[..., GuardedQuery]:
        return self._guard or sql_guard.guard_sql

    @property
    def executor(self) -> Callable[..., QueryResult]:
        return self._executor or sql_executor.execute_query

    async def answer(
        self,
        ctx: DatasetContext,
        question: str,
        history: list[tuple[str, str]],
        emit: Emit,
    ) -> AnswerOutcome:
        try:
            async with asyncio.timeout(float(self.settings.CHAT_TOTAL_TIMEOUT_SECONDS)):
                return await self._answer(ctx, question, history, emit)
        except TimeoutError:
            raise QuestionTimeout() from None

    async def _answer(
        self,
        ctx: DatasetContext,
        question: str,
        history: list[tuple[str, str]],
        emit: Emit,
    ) -> AnswerOutcome:
        s = self.settings
        max_attempts = int(s.LLM_MAX_VALIDATION_ATTEMPTS)
        max_calls = int(s.LLM_MAX_CALLS_PER_QUESTION)
        dialect = ctx.dialect
        calls = 0
        attempt = 0

        async def on_model(model: str) -> None:
            nonlocal calls
            calls += 1
            if calls > max_calls:
                raise _CallBudgetExhausted()
            await emit("status", {"stage": "generating", "attempt": attempt, "model": model})

        feedback: Optional[str] = None
        last_error: Optional[Exception] = None
        for attempt in range(1, max_attempts + 1):
            if attempt > 1:
                await emit("status", {"stage": "retrying", "attempt": attempt})
            messages = build_messages(ctx, dialect.value, question, history, feedback)
            try:
                response = await self.llm.complete_observed(
                    messages,
                    thinking=bool(s.LLM_THINKING),
                    temperature=float(s.LLM_TEMPERATURE),
                    max_tokens=int(s.LLM_MAX_TOKENS),
                    on_model=on_model,
                )
            except _CallBudgetExhausted:
                raise (last_error or ModelUnavailable()) from None
            except LLMTruncated as exc:
                last_error = exc
                feedback = retry_feedback("it was cut off. Keep the JSON short.", None)
                continue

            await emit("status", {"stage": "validating", "attempt": attempt})
            try:
                answer = parse_model_answer(response.content)
            except ValueError as exc:
                last_error = LLMOutputError(
                    f"The model did not return a valid answer after {max_attempts} attempts."
                )
                feedback = retry_feedback(
                    f"{exc}. Reply with one JSON object with keys sql, explanation, chart_spec.",
                    None,
                )
                continue

            try:
                guarded = self.guard(
                    answer.sql,
                    dialect=dialect,
                    allowed_tables=ctx.table_names,
                    max_rows=int(s.CHAT_MAX_ROWS),
                )
            except SqlRejected as exc:
                message = sanitize_feedback(exc.message)
                last_error = SqlRejected(exc.reason, message)
                feedback = retry_feedback(f"the SQL was rejected: {message}", answer.sql)
                continue

            await emit("status", {"stage": "executing", "attempt": attempt})
            try:
                result = await asyncio.to_thread(
                    self.executor,
                    ctx.dataset_id,
                    guarded,
                    timeout_seconds=float(s.QUERY_TIMEOUT_SECONDS),
                    memory_limit_mb=int(s.QUERY_MEMORY_LIMIT_MB),
                    settings=s,
                )
            except QueryError as exc:
                message = sanitize_feedback(exc.message)
                last_error = QueryError(message)
                feedback = retry_feedback(f"the database could not run it: {message}", answer.sql)
                continue
            # QueryTimeout is terminal: the same query would time out again.

            return self._finish(question, answer, guarded, result, response.model, attempt)

        assert last_error is not None
        raise last_error

    def _finish(
        self,
        question: str,
        answer: ModelAnswer,
        guarded: GuardedQuery,
        result: QueryResult,
        model: str,
        attempt: int,
    ) -> AnswerOutcome:
        explanation = answer.explanation.strip() if answer.explanation else None
        flagged = False
        if explanation and not check_number_honesty(
            explanation, question, [answer.sql, guarded.sql], result.rows
        ):
            explanation, flagged = None, True
        columns = [c.name for c in result.columns]
        chart = apply_chart_rules(validate_chart_spec(answer.chart_spec, columns), result)
        return AnswerOutcome(
            sql=guarded.sql,
            explanation=explanation or None,
            explanation_flagged=flagged,
            chart_spec=chart,
            result=result,
            model=model or self.llm.model_name,
            attempts=attempt,
        )
