"""Report endpoints (docs/contract/phase6.md)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from ..core.config import Settings, get_settings
from ..schemas.report import (
    MoveRequest,
    NoteRequest,
    PinRequest,
    ReportItemOut,
    ReportOut,
    TitleRequest,
)
from ..services import reports
from ..services.chat_sessions import validate_uuid
from ..services.report_export import html_to_pdf, to_html, to_markdown

router = APIRouter()


@router.get("/datasets/{dataset_id}/report", response_model=ReportOut)
def get_report(dataset_id: str):
    return reports.get_report(dataset_id)


@router.patch("/datasets/{dataset_id}/report", response_model=ReportOut)
def set_title(dataset_id: str, body: TitleRequest):
    return reports.set_title(dataset_id, body.title)


@router.post("/datasets/{dataset_id}/report/items", response_model=ReportItemOut, status_code=201)
def pin(dataset_id: str, body: PinRequest, settings: Settings = Depends(get_settings)):
    validate_uuid(dataset_id, "dataset")
    return reports.pin(dataset_id, body, settings)


@router.patch("/report/items/{item_id}", response_model=ReportItemOut)
def set_note(item_id: str, body: NoteRequest):
    return reports.set_note(item_id, body.note)


@router.post("/report/items/{item_id}/move", response_model=ReportOut)
def move(item_id: str, body: MoveRequest):
    return reports.move(item_id, body.direction)


@router.delete("/report/items/{item_id}", status_code=204)
def unpin(item_id: str):
    reports.unpin(item_id)
    return Response(status_code=204)


def _download(content: bytes, media_type: str, name: str) -> Response:
    # A fixed name: the dataset's name is untrusted and never reaches a header.
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/datasets/{dataset_id}/report/export.md", response_class=Response)
def export_markdown(dataset_id: str):
    text = to_markdown(reports.report_for_export(dataset_id))
    return _download(text.encode("utf-8"), "text/markdown; charset=utf-8", "report.md")


@router.get("/datasets/{dataset_id}/report/export.pdf", response_class=Response)
def export_pdf(dataset_id: str):
    pdf = html_to_pdf(to_html(reports.report_for_export(dataset_id)))
    return _download(pdf, "application/pdf", "report.pdf")
