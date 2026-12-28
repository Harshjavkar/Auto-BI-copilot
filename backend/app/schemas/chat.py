"""Chat request/response schemas (docs/contract/phase3.md)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

PrivacyMode = Literal["schema_only", "schema_plus_samples"]


def _iso_z(value: datetime) -> str:
    return value.replace(tzinfo=None, microsecond=0).isoformat() + "Z"


class ModelAnswer(BaseModel):
    """The one JSON object the model must return (G24). Extra keys are ignored."""

    model_config = ConfigDict(extra="ignore")

    sql: str = Field(min_length=1, max_length=20_000)
    explanation: Optional[str] = Field(default=None, max_length=4000)
    chart_spec: Optional[Any] = None

    @field_validator("sql")
    @classmethod
    def _sql_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("sql is blank")
        return value.strip()


class CreateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    privacy_mode: Optional[PrivacyMode] = None
    sample_rows: Optional[int] = Field(default=None, ge=0)


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str


class ChatSessionOut(BaseModel):
    id: str
    dataset_id: str
    privacy_mode: PrivacyMode
    sample_rows: int
    created_at: datetime

    @field_serializer("created_at")
    def _created(self, value: datetime) -> str:
        return _iso_z(value)


class ChatSessionList(BaseModel):
    sessions: list[ChatSessionOut]


class ErrorInfo(BaseModel):
    code: str
    message: str


class ChatMessageOut(BaseModel):
    id: str
    question: str
    sql: Optional[str] = None
    explanation: Optional[str] = None
    explanation_flagged: bool = False
    chart_spec: Optional[dict] = None
    status: Literal["answered", "failed"]
    error: Optional[ErrorInfo] = None
    model: Optional[str] = None
    created_at: datetime

    @field_serializer("created_at")
    def _created(self, value: datetime) -> str:
        return _iso_z(value)


class ChatSessionDetail(BaseModel):
    session: ChatSessionOut
    messages: list[ChatMessageOut]
