"""Report schemas (docs/contract/phase6.md)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from .chat import _iso_z
from .insights import InsightColumn


class PinRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["answer", "chart", "insight"]
    message_id: Optional[str] = None
    insight_id: Optional[str] = Field(default=None, max_length=64)


class TitleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)


class NoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(max_length=2000)


class MoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    direction: Literal["up", "down"]


class Snapshot(BaseModel):
    """What was pinned. Made by the server and already PII-masked."""

    kind: Literal["answer", "chart", "insight"]
    title: str
    text: str = ""
    sql: Optional[str] = None
    source: str
    caveats: list[str] = Field(default_factory=list)
    chart_spec: Optional[dict[str, str]] = None
    columns: list[InsightColumn]
    rows: list[list[Any]]
    row_count: int
    truncated: bool = False


class ReportItemOut(Snapshot):
    id: str
    note: str = ""
    created_at: datetime

    @field_serializer("created_at")
    def _created(self, value: datetime) -> str:
        return _iso_z(value)


class ReportOut(BaseModel):
    dataset_id: str
    title: str
    items: list[ReportItemOut]
