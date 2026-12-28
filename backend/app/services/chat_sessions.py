"""Chat sessions, history, dataset context and the SSE event stream (G25, G26, G28).

Sessions live in the app SQLite database. History sent to the model is built only from
the stored questions and SQL of answered turns in the same session. Query results are
never stored.

:func:`stream_events` runs one question in a background task and yields SSE frames:
``status`` events, then exactly one ``answer`` or ``error``, then ``done``. When the
client goes away the generator is closed, which cancels the task (and any model call in
flight); nothing is stored for a cancelled question.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any, Optional

from sqlalchemy import select

from ..core.db import get_session_factory
from ..core.errors import AppError, NotFoundError, QuestionTimeout, ValidationError
from ..models.chat import ChatMessage, ChatSession
from ..models.dataset import Dataset
from ..schemas.chat import ChatMessageOut, ChatSessionOut, ErrorInfo
from . import dataset as dataset_service
from .chat import AnswerOutcome, ChatEngine, DatasetContext

logger = logging.getLogger("app.services.chat")

HISTORY_TURNS = 5
DEFAULT_SAMPLE_ROWS = 5

_INTERNAL = ("internal_error", "An unexpected error occurred")


# --------------------------------------------------------------------------- ids & rows


def validate_uuid(value: str, what: str) -> None:
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        raise ValidationError(f"Invalid {what} id.") from None


def ready_dataset_or_404(db, dataset_id: str) -> Dataset:
    validate_uuid(dataset_id, "dataset")
    row = db.get(Dataset, dataset_id)
    if row is None or row.status != "ready":
        raise NotFoundError("Dataset not found")
    return row


def session_or_404(db, session_id: str) -> tuple[ChatSession, Dataset]:
    """The session and its dataset; 404 when either is gone (deleted dataset included)."""
    validate_uuid(session_id, "session")
    session = db.get(ChatSession, session_id)
    if session is None:
        raise NotFoundError("Chat session not found")
    dataset = db.get(Dataset, session.dataset_id)
    if dataset is None or dataset.status != "ready":
        raise NotFoundError("Chat session not found")
    return session, dataset


def session_out(row: ChatSession) -> ChatSessionOut:
    return ChatSessionOut(
        id=row.id,
        dataset_id=row.dataset_id,
        privacy_mode=row.privacy_mode,  # type: ignore[arg-type]
        sample_rows=row.sample_rows,
        created_at=row.created_at,
    )


def message_out(row: ChatMessage) -> ChatMessageOut:
    error = None
    if row.error_code:
        error = ErrorInfo(code=row.error_code, message=row.error_message or "")
    return ChatMessageOut(
        id=row.id,
        question=row.question,
        sql=row.sql,
        explanation=row.explanation,
        explanation_flagged=row.explanation_flagged,
        chart_spec=json.loads(row.chart_spec) if row.chart_spec else None,
        status=row.status,  # type: ignore[arg-type]
        error=error,
        model=row.model,
        created_at=row.created_at,
    )


# --------------------------------------------------------------------------- sessions


def resolve_privacy(
    privacy_mode: Optional[str], sample_rows: Optional[int], settings
) -> tuple[str, int]:
    """Apply defaults and bounds: 0 rows for schema_only, else 1..SAMPLE_ROWS_MAX."""
    mode = privacy_mode or settings.PRIVACY_MODE
    cap = int(settings.SAMPLE_ROWS_MAX)
    if mode == "schema_only":
        if sample_rows:
            raise ValidationError("sample_rows must be 0 when privacy_mode is schema_only.")
        return mode, 0
    rows = min(DEFAULT_SAMPLE_ROWS, cap) if sample_rows is None else sample_rows
    if not 1 <= rows <= cap:
        raise ValidationError(f"sample_rows must be between 1 and {cap}.")
    return mode, rows


def create_session(
    dataset_id: str, privacy_mode: Optional[str], sample_rows: Optional[int], settings
) -> ChatSessionOut:
    db = get_session_factory()()
    try:
        ready_dataset_or_404(db, dataset_id)
        mode, rows = resolve_privacy(privacy_mode, sample_rows, settings)
        row = ChatSession(
            id=str(uuid.uuid4()), dataset_id=dataset_id, privacy_mode=mode, sample_rows=rows
        )
        db.add(row)
        db.commit()
        return session_out(row)
    finally:
        db.close()


def list_sessions(dataset_id: str) -> list[ChatSessionOut]:
    db = get_session_factory()()
    try:
        ready_dataset_or_404(db, dataset_id)
        rows = (
            db.query(ChatSession)
            .filter(ChatSession.dataset_id == dataset_id)
            .order_by(ChatSession.created_at.desc())
            .all()
        )
        return [session_out(r) for r in rows]
    finally:
        db.close()


def get_session_detail(session_id: str) -> tuple[ChatSessionOut, list[ChatMessageOut]]:
    db = get_session_factory()()
    try:
        session, _ = session_or_404(db, session_id)
        rows = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.created_at.asc())
            .all()
        )
        return session_out(session), [message_out(r) for r in rows]
    finally:
        db.close()


def delete_session(session_id: str) -> None:
    db = get_session_factory()()
    try:
        session, _ = session_or_404(db, session_id)
        db.query(ChatMessage).filter(ChatMessage.session_id == session_id).delete()
        db.delete(session)
        db.commit()
    finally:
        db.close()


def delete_for_dataset(db, dataset_id: str) -> None:
    """Remove a dataset's sessions and questions. The caller commits."""
    ids = select(ChatSession.id).where(ChatSession.dataset_id == dataset_id)
    db.query(ChatMessage).filter(ChatMessage.session_id.in_(ids)).delete(synchronize_session=False)
    db.query(ChatSession).filter(ChatSession.dataset_id == dataset_id).delete()


def load_history(session_id: str, turns: int = HISTORY_TURNS) -> list[tuple[str, str]]:
    """Last answered (question, sql) pairs of this session only, oldest first (G28)."""
    db = get_session_factory()()
    try:
        rows = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == session_id, ChatMessage.status == "answered")
            .order_by(ChatMessage.created_at.desc())
            .limit(turns)
            .all()
        )
        return [(r.question, r.sql) for r in reversed(rows) if r.sql]
    finally:
        db.close()


def store_message(
    *,
    session_id: str,
    question: str,
    message_id: str,
    status: str,
    sql: Optional[str] = None,
    explanation: Optional[str] = None,
    explanation_flagged: bool = False,
    chart_spec: Optional[dict] = None,
    error: Optional[tuple[str, str]] = None,
    model: Optional[str] = None,
) -> None:
    db = get_session_factory()()
    try:
        db.add(
            ChatMessage(
                id=message_id,
                session_id=session_id,
                question=question,
                sql=sql,
                explanation=explanation,
                explanation_flagged=explanation_flagged,
                chart_spec=json.dumps(chart_spec) if chart_spec else None,
                status=status,
                error_code=error[0] if error else None,
                error_message=error[1] if error else None,
                model=model,
            )
        )
        db.commit()
    finally:
        db.close()


# --------------------------------------------------------------------------- context


def load_dataset_context(
    dataset_id: str, kind: str, display_name: str, privacy_mode: str, sample_rows: int, settings
) -> DatasetContext:
    """Schema (cleaned names, as dataset detail shows them), profile, masked samples.

    Blocking; run it with ``asyncio.to_thread``. Samples come only from the PII-masked
    preview path (G26); a table whose preview fails gets no samples (fail closed).
    """
    from .profiler import Profiler, preview_table

    path = os.path.join(
        settings.DATA_DIR, "datasets", dataset_id, "source.csv" if kind == "csv" else "source.db"
    )
    try:
        if kind == "csv":
            schema = dataset_service.inspect_csv(path, display_name)
        else:
            schema = dataset_service.inspect_sqlite(path)
    except AppError:
        raise NotFoundError("Dataset storage is unavailable") from None
    try:
        profile = Profiler(dataset_id, settings).profile()
    except Exception:
        logger.warning("profile unavailable for chat context")
        profile = None
    samples: dict[str, list[list[Optional[str]]]] = {}
    if privacy_mode == "schema_plus_samples" and sample_rows > 0:
        for table in schema["tables"]:
            try:
                preview = preview_table(
                    dataset_id, table["name"], limit=sample_rows, offset=0, settings=settings
                )
            except Exception:
                logger.warning("sample rows unavailable for one table")
                continue
            samples[table["name"]] = preview["rows"]
    return DatasetContext(
        dataset_id=dataset_id,
        kind=kind,
        tables=schema["tables"],
        profile=profile,
        samples=samples,
    )


# --------------------------------------------------------------------------- SSE


def _json_safe(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    return value


def sse(name: str, data: dict) -> str:
    payload = json.dumps(_json_safe(data), ensure_ascii=False, separators=(",", ":"))
    return f"event: {name}\ndata: {payload}\n\n"


def answer_payload(message_id: str, outcome: AnswerOutcome) -> dict:
    r = outcome.result
    return {
        "message_id": message_id,
        "sql": outcome.sql,
        "explanation": outcome.explanation,
        "explanation_flagged": outcome.explanation_flagged,
        "chart_spec": outcome.chart_spec,
        "result": {
            "columns": [{"name": c.name, "type": c.type} for c in r.columns],
            "rows": r.rows,
            "row_count": r.row_count,
            "truncated": r.truncated,
            "elapsed_ms": r.elapsed_ms,
            "masked_columns": list(r.masked_columns),
        },
        "model": outcome.model,
        "attempts": outcome.attempts,
    }


async def stream_events(
    engine: ChatEngine,
    *,
    question: str,
    history: list[tuple[str, str]],
    load_context: Callable[[], Awaitable[DatasetContext]],
    store: Callable[..., None],
    settings,
) -> AsyncGenerator[str, None]:
    """Yield the SSE frames for one question (see module docstring)."""
    message_id = str(uuid.uuid4())
    queue: asyncio.Queue[Optional[str]] = asyncio.Queue()

    async def emit(name: str, data: dict) -> None:
        queue.put_nowait(sse(name, data))

    def safe_store(**fields) -> None:
        try:
            store(message_id=message_id, **fields)
        except Exception as exc:
            logger.warning("could not store chat message (%s)", type(exc).__name__)

    async def run() -> None:
        try:
            await emit("status", {"stage": "received", "attempt": 0})
            try:
                async with asyncio.timeout(float(settings.CHAT_TOTAL_TIMEOUT_SECONDS)):
                    ctx = await load_context()
                    outcome = await engine.answer(ctx, question, history, emit)
            except TimeoutError:
                raise QuestionTimeout() from None
            safe_store(
                status="answered",
                sql=outcome.sql,
                explanation=outcome.explanation,
                explanation_flagged=outcome.explanation_flagged,
                chart_spec=outcome.chart_spec,
                model=outcome.model,
            )
            await emit("answer", answer_payload(message_id, outcome))
        except AppError as exc:
            safe_store(status="failed", error=(exc.code, exc.message))
            await emit("error", {"code": exc.code, "message": exc.message})
        except Exception as exc:
            # The exception text may quote SQL or cell values: log its type only (G27).
            logger.error("chat question failed (%s)", type(exc).__name__)
            safe_store(status="failed", error=_INTERNAL)
            await emit("error", {"code": _INTERNAL[0], "message": _INTERNAL[1]})
        finally:
            close = getattr(engine.llm, "aclose", None)
            if close is not None:
                try:
                    await close()
                except Exception:
                    pass
        await emit("done", {"message_id": message_id})
        queue.put_nowait(None)

    task = asyncio.create_task(run())
    try:
        while True:
            frame = await queue.get()
            if frame is None:
                break
            yield frame
    finally:
        if not task.done():
            task.cancel()
            try:
                await asyncio.wait({task}, timeout=5)
            except BaseException:  # cancelled again while waiting: the task still stops
                pass
