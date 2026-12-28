"""Reports: pin masked snapshots, order them, add notes (docs/contract/phase6.md)."""

from __future__ import annotations

import json
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy.orm import Session

from ..core.db import get_session_factory
from ..core.errors import AppError, NotFoundError, ValidationError
from ..models.chat import ChatMessage, ChatSession
from ..models.dataset import Dataset
from ..models.report import Report, ReportItem
from ..schemas.report import PinRequest, ReportItemOut, ReportOut, Snapshot
from .chat_sessions import _json_safe, ready_dataset_or_404, validate_uuid
from .insights import get_insights
from .profiler import scrub_text
from .sql_executor import execute_query, load_dataset
from .sql_guard import guard_sql

MAX_ITEMS = 50


@contextmanager
def _db() -> Generator[Session]:
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()


def _item_out(row: ReportItem) -> ReportItemOut:
    return ReportItemOut(
        id=row.id, note=row.note, created_at=row.created_at, **json.loads(row.snapshot)
    )


def _items(db: Session, dataset_id: str) -> list[ReportItem]:
    return (
        db.query(ReportItem)
        .filter(ReportItem.dataset_id == dataset_id)
        .order_by(ReportItem.position)
        .all()
    )


def _report_out(db: Session, dataset: Dataset) -> ReportOut:
    report = db.get(Report, dataset.id)
    title = report.title if report else f"Report on {scrub_text(dataset.display_name)}"
    return ReportOut(
        dataset_id=dataset.id, title=title, items=[_item_out(r) for r in _items(db, dataset.id)]
    )


def _item_or_404(db: Session, item_id: str) -> ReportItem:
    validate_uuid(item_id, "report item")
    row = db.get(ReportItem, item_id)
    if row is None:
        raise NotFoundError("Report item not found")
    ready_dataset_or_404(db, row.dataset_id)
    return row


def get_report(dataset_id: str) -> ReportOut:
    with _db() as db:
        return _report_out(db, ready_dataset_or_404(db, dataset_id))


def set_title(dataset_id: str, title: str) -> ReportOut:
    title = scrub_text(" ".join(title.split()))
    if not title:
        raise ValidationError("title must not be blank.")
    with _db() as db:
        dataset = ready_dataset_or_404(db, dataset_id)
        db.merge(Report(dataset_id=dataset_id, title=title))
        db.commit()
        return _report_out(db, dataset)


def pin(dataset_id: str, body: PinRequest, settings) -> ReportItemOut:
    with _db() as db:
        ready_dataset_or_404(db, dataset_id)
        if len(_items(db, dataset_id)) >= MAX_ITEMS:
            raise AppError(
                "report_full", f"A report holds at most {MAX_ITEMS} items.", status_code=409
            )
    if body.kind == "insight":
        snapshot = _insight_snapshot(dataset_id, body.insight_id, settings)
    else:
        snapshot = _answer_snapshot(dataset_id, body.kind, body.message_id, settings)
    with _db() as db:
        ready_dataset_or_404(db, dataset_id)  # it may be gone after a slow query
        items = _items(db, dataset_id)
        row = ReportItem(
            dataset_id=dataset_id,
            position=items[-1].position + 1 if items else 0,
            note="",
            snapshot=json.dumps(_json_safe(snapshot.model_dump(mode="json")), ensure_ascii=False),
        )
        db.add(row)
        db.commit()
        return _item_out(row)


def _answer_snapshot(dataset_id: str, kind: Any, message_id: str | None, settings) -> Snapshot:
    if message_id is None:
        raise ValidationError("message_id is required.")
    validate_uuid(message_id, "message")
    with _db() as db:
        message = db.get(ChatMessage, message_id)
        session = db.get(ChatSession, message.session_id) if message else None
        if message is None or session is None or session.dataset_id != dataset_id:
            raise NotFoundError("Message not found")
    if message.status != "answered" or not message.sql:
        raise AppError("cannot_pin", "Only answered questions can be added.", status_code=422)
    chart = json.loads(message.chart_spec) if message.chart_spec else None
    if kind == "chart" and (chart is None or chart["type"] == "table"):
        raise AppError("cannot_pin", "This answer has no chart.", status_code=422)

    # Chat keeps no rows. Run the stored SQL again: same guard, read-only executor and masking.
    dataset = load_dataset(dataset_id, settings)
    query = guard_sql(
        message.sql,
        dialect=dataset.dialect,
        allowed_tables=dataset.table_names,
        max_rows=int(settings.CHAT_MAX_ROWS),
    )
    result = execute_query(
        dataset_id,
        query,
        timeout_seconds=float(settings.QUERY_TIMEOUT_SECONDS),
        memory_limit_mb=int(settings.QUERY_MEMORY_LIMIT_MB),
        settings=settings,
    )
    caveats = []
    if result.masked_columns:
        caveats.append(f"Personal data is masked in: {', '.join(result.masked_columns)}.")
    if message.explanation_flagged:
        caveats.append(
            "The model's explanation was withheld: it had a number that is not in the result."
        )
    return Snapshot(
        kind=kind,
        title=scrub_text(message.question),
        text=scrub_text(message.explanation or ""),
        sql=scrub_text(message.sql),
        source=f"Query written by {message.model or 'the model'}",
        caveats=caveats,
        chart_spec=chart,
        columns=[{"name": c.name, "type": c.type} for c in result.columns],  # type: ignore[misc]
        rows=result.rows,
        row_count=result.row_count,
        truncated=result.truncated,
    )


def _insight_snapshot(dataset_id: str, insight_id: str | None, settings) -> Snapshot:
    if not insight_id:
        raise ValidationError("insight_id is required.")
    found = [i for i in get_insights(dataset_id, settings).insights if i.id == insight_id]
    if not found:
        raise NotFoundError("Insight not found")
    insight = found[0]
    return Snapshot(
        kind="insight",
        title=insight.title,
        text=insight.text,
        source="Calculated by Auto-BI Copilot, without a language model",
        caveats=insight.caveats,
        chart_spec=insight.chart_spec,
        columns=insight.data.columns,
        rows=insight.data.rows,
        row_count=len(insight.data.rows),
    )


def set_note(item_id: str, note: str) -> ReportItemOut:
    with _db() as db:
        row = _item_or_404(db, item_id)
        row.note = scrub_text(note.strip())
        db.commit()
        return _item_out(row)


def move(item_id: str, direction: str) -> ReportOut:
    with _db() as db:
        row = _item_or_404(db, item_id)
        items = _items(db, row.dataset_id)
        index = next(i for i, item in enumerate(items) if item.id == item_id)
        other = index + (-1 if direction == "up" else 1)
        if 0 <= other < len(items):
            row, swap = items[index], items[other]
            row.position, swap.position = swap.position, row.position
            db.commit()
        return _report_out(db, ready_dataset_or_404(db, row.dataset_id))


def unpin(item_id: str) -> None:
    with _db() as db:
        db.delete(_item_or_404(db, item_id))
        db.commit()


def delete_for_dataset(db: Session, dataset_id: str) -> None:
    """Remove a dataset's report. The caller commits."""
    db.query(ReportItem).filter(ReportItem.dataset_id == dataset_id).delete()
    db.query(Report).filter(Report.dataset_id == dataset_id).delete()


def report_for_export(dataset_id: str) -> ReportOut:
    report = get_report(dataset_id)
    if not report.items:
        raise AppError("report_empty", "Add something to the report first.", status_code=422)
    return report
