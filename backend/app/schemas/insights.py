"""Auto-insight schemas (docs/contract/phase5.md)."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class InsightColumn(BaseModel):
    name: str
    type: str


class InsightData(BaseModel):
    columns: list[InsightColumn]
    rows: list[list[Any]]


class Insight(BaseModel):
    id: str
    kind: Literal["trend", "outliers", "correlation", "top_contributor", "missing"]
    table: str
    columns: list[str]
    title: str
    text: str
    text_source: Literal["template", "model"] = "template"
    stats: dict[str, float]
    direction: Optional[Literal["up", "down"]] = None
    data: InsightData
    chart_spec: Optional[dict[str, str]] = None
    caveats: list[str] = Field(default_factory=list)


class InsightReport(BaseModel):
    dataset_id: str
    generated_at: str
    model: Optional[str] = None
    notice: Optional[str] = None
    limits: list[str] = Field(default_factory=list)
    insights: list[Insight] = Field(default_factory=list)


class InsightTexts(BaseModel):
    """What the model must return from ``explain``."""

    class Item(BaseModel):
        id: str
        text: str

    insights: list[Item]
