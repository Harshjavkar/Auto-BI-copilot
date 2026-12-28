"""Cleaning schemas (docs/contract/cleaning.md)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Fix = Literal["trim", "case", "numbers", "duplicates"]


class CleaningRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fixes: list[Fix] = Field(max_length=4)


class CleaningColumn(BaseModel):
    name: str
    count: int


class CleaningFix(BaseModel):
    fix: Fix
    count: int
    columns: list[CleaningColumn] = Field(default_factory=list)


class CleaningPreview(BaseModel):
    rows: int
    rows_after: int
    fixes: list[CleaningFix]
