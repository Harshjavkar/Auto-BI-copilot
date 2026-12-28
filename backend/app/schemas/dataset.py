"""Pydantic request/response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class HealthResponse(BaseModel):
    model_config = ConfigDict(json_schema_extra={"example": {"status": "ok"}})

    status: str = "ok"


# ---------------------------------------------------------------------------
# Dataset schemas
# ---------------------------------------------------------------------------


class ColumnInfo(BaseModel):
    name: str
    original_name: Optional[str] = None
    data_type: str


class TableInfo(BaseModel):
    name: str
    row_count: int
    columns: list[ColumnInfo]


class DatasetSchema(BaseModel):
    tables: list[TableInfo]


class DatasetMetadata(BaseModel):
    id: str
    display_name: str
    kind: str
    size_bytes: int
    created_at: datetime
    status: str


class ProfileSummary(BaseModel):
    quality_score: float
    issues_by_severity: dict[str, int]


class DatasetDetail(BaseModel):
    # "schema" shadows a BaseModel method, so the field is named dataset_schema
    # while its public alias keeps the API/JSON key as "schema".
    model_config = ConfigDict(populate_by_name=True)

    metadata: DatasetMetadata
    dataset_schema: DatasetSchema = Field(alias="schema")
    profile_summary: Optional[ProfileSummary] = None


class DatasetList(BaseModel):
    datasets: list[DatasetMetadata]


class DatasetPreview(BaseModel):
    """One page of rows. Cells are strings, truncated, with PII masked."""

    table: str
    columns: list[str]
    rows: list[list[Optional[str]]]
    row_count: int  # rows in this page, not in the table
    limit: int
    offset: int


class DatasetUploadResponse(BaseModel):
    id: str
    display_name: str
    kind: str
    size_bytes: int
    status: str


# ---------------------------------------------------------------------------
# LLM schemas
# ---------------------------------------------------------------------------


class LLPingResponse(BaseModel):
    ok: bool
    model: str
    latency_ms: float
