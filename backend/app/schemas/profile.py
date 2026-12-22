"""Pydantic schemas for the data profile (Phase 2A).

The profile is deterministic, cached and typed. No LLM is involved. All cell
values that appear in the profile are truncated / masked so raw user data and
PII never leak into responses, logs or ``profile.json``.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class QualityIssueCode(str, Enum):
    """Machine-readable quality issue codes."""

    HIGH_NULLS = "HIGH_NULLS"
    ALL_NULL = "ALL_NULL"
    CONSTANT_COLUMN = "CONSTANT_COLUMN"
    DUPLICATE_ROWS = "DUPLICATE_ROWS"
    DUPLICATE_KEY = "DUPLICATE_KEY"
    MIXED_TYPES = "MIXED_TYPES"
    NUMERIC_AS_TEXT = "NUMERIC_AS_TEXT"
    DATE_AS_TEXT = "DATE_AS_TEXT"
    WHITESPACE_PADDING = "WHITESPACE_PADDING"
    INCONSISTENT_CASE = "INCONSISTENT_CASE"
    NEGATIVE_IN_NONNEGATIVE_LIKE = "NEGATIVE_IN_NONNEGATIVE_LIKE"
    FUTURE_DATES = "FUTURE_DATES"
    HIGH_CARDINALITY_TEXT = "HIGH_CARDINALITY_TEXT"
    PII_DETECTED = "PII_DETECTED"
    EMPTY_STRING_AS_NULL = "EMPTY_STRING_AS_NULL"


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class PiiHint(str, Enum):
    NONE = "none"
    EMAIL = "email"
    PHONE = "phone"
    CARD_LIKE = "card_like"
    NATIONAL_ID_LIKE = "national_id_like"
    NAME_LIKE = "name_like"


class SemanticType(str, Enum):
    INTEGER = "integer"
    FLOAT = "float"
    BOOLEAN = "boolean"
    DATETIME = "datetime"
    DATE = "date"
    CATEGORICAL = "categorical"
    TEXT = "text"
    IDENTIFIER = "identifier"
    CONSTANT = "constant"
    EMPTY = "empty"


class TopValue(BaseModel):
    """A frequent value and its count. Value is truncated to 100 chars."""

    value: str = Field(max_length=100)
    count: int


class NumericStats(BaseModel):
    min: Optional[float] = None
    max: Optional[float] = None
    mean: Optional[float] = None
    median: Optional[float] = None
    std: Optional[float] = None
    p25: Optional[float] = None
    p75: Optional[float] = None


class DatetimeStats(BaseModel):
    min: Optional[str] = None
    max: Optional[str] = None
    span_days: Optional[float] = None


class TextStats(BaseModel):
    min_len: Optional[int] = None
    max_len: Optional[int] = None
    avg_len: Optional[float] = None


class QualityIssue(BaseModel):
    code: QualityIssueCode
    severity: Severity
    column: Optional[str] = None
    message: str
    count: int = 0
    details: dict = Field(default_factory=dict)


class ColumnProfile(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str
    original_name: Optional[str] = None
    physical_type: str
    semantic_type: SemanticType
    null_count: int
    null_pct: float
    distinct_count: int
    distinct_pct: float
    is_constant: bool
    is_unique: bool
    pii_hint: PiiHint = PiiHint.NONE
    numeric_stats: Optional[NumericStats] = None
    datetime_stats: Optional[DatetimeStats] = None
    text_stats: Optional[TextStats] = None
    top_values: list[TopValue] = Field(default_factory=list)
    issues: list[QualityIssue] = Field(default_factory=list)
    sampled: bool = False


class DuplicateInfo(BaseModel):
    count: int
    percent: float


class TableProfile(BaseModel):
    name: str
    row_count: int
    column_count: int
    duplicate_rows: DuplicateInfo
    duplicate_sample: list[dict] = Field(default_factory=list)
    columns: list[ColumnProfile]
    issues: list[QualityIssue] = Field(default_factory=list)
    sampled: bool = False


class DatasetProfile(BaseModel):
    dataset_id: str
    profile_version: int
    generated_at: datetime
    tables: list[TableProfile]
    quality_score: float = Field(ge=0, le=100)
    warnings: list[str] = Field(default_factory=list)
    sampled: bool = False
