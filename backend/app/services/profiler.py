"""Data profiling and quality engine (Phase 2A).

Computes a deterministic, cached :class:`~app.schemas.profile.DatasetProfile`
for an uploaded dataset using SQL aggregates only (no pandas, no LLM).

The source file is opened read-only and is never modified. All identifiers
flow through :func:`quote_ident` so hostile table / column names can never be
concatenated into executable SQL.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Optional

import duckdb

from ..core.config import get_settings
from ..core.errors import AppError, NotFoundError, ValidationError
from ..schemas.profile import (
    ColumnProfile,
    DatasetProfile,
    DatetimeStats,
    DuplicateInfo,
    NumericStats,
    PiiHint,
    QualityIssue,
    QualityIssueCode,
    SemanticType,
    Severity,
    TableProfile,
    TextStats,
    TopValue,
)
from ..services import dataset as dataset_service

# ---------------------------------------------------------------------------
# Configuration knobs (all overridable via backend/.env)
# ---------------------------------------------------------------------------

PROFILE_VERSION = 4  # bump when profiling logic/config changes in a breaking way

# Regular expressions --------------------------------------------------------

_IDENTIFIER_NAME_RE = re.compile(
    r"(^|[^a-z0-9])(id|uuid|key|code|no|number|pk|ref)([^a-z0-9]|$)", re.IGNORECASE
)
_IDENTIFIER_MIN_UNIQUE_PCT = 0.95
_NONNEGATIVE_NAME_RE = re.compile(
    r"(quantity|qty|amount|price|cost|age|count|score|rating|duration|weight|length)", re.IGNORECASE
)
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
# Phone detection: require separators / country code / parens to avoid matching
# plain 10-digit identifiers, ZIPs, quantities, etc. Plain local 10-digit
# numbers are only accepted when the column name suggests a phone field
# (handled in _pii_hint via name hint + relaxed threshold).
_PHONE_RE = re.compile(r"^(?=(?:.*\d){7,15}$)(?=.*[- .()])[\+()]*[\d][\d\s().-]{5,20}\d$")
_CARD_RE = re.compile(r"^\d{4}[\s\-]?\d{4}[\s\-]?\d{4}[\s\-]?\d{4}$")
# Strict patterns scrubbed from every emitted value, even in columns that are not
# PII overall (e.g. one email address in a free-text notes column).
# The look-behind keeps the email pattern linear: a match can only start where a
# run of local-part characters starts.
_INLINE_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
)
_INLINE_CARD_RE = re.compile(r"(?<![\d.])\d{4}([ -]?)\d{4}\1\d{4}\1\d{4}(?!\d)")
# National-ID-like numbers inside free text: formatted US SSN (3-2-4), formatted
# 12-digit IDs in 4-4-4 groups (e.g. Aadhaar), UK National Insurance numbers.
_INLINE_NATIONAL_ID_RE = re.compile(
    r"(?<![\w\-.])(?:\d{3}([ -])\d{2}\1\d{4}|\d{4}([ -])\d{4}\2\d{4})(?![\w\-]|\.\d)"
    r"|\b[A-Z]{2} ?\d{2} ?\d{2} ?\d{2} ?[A-D]\b"
)
# Formatted phone numbers inside free text. Separators are required (or a leading
# "+"), so dates, decimals, times, IPs and plain numbers are left alone; a match
# must also hold 7-15 digits.
_INLINE_PHONE_RE = re.compile(
    r"(?<![\w+.\-/(])(?:"
    r"\+\d{1,3}[ .\-]?(?:\(\d{1,4}\)[ .\-]?)?\d{1,5}(?:[ .\-]\d{1,5}){1,4}"
    r"|\+\d{8,15}"
    r"|\(\d{2,5}\)[ .\-]?\d{2,5}(?:[ .\-]\d{2,5}){1,3}"
    r"|\d{3}([.\-])\d{3}\1\d{4}"
    r"|\d{3} \d{3} \d{4}"
    r"|\d{5}[ \-]\d{5}"
    r")(?![\w\-]|\.\d)"
)
_NATIONAL_ID_RE = re.compile(r"^\d{3}[\s\-]?\d{2}[\s\-]?\d{4}$|^\d{9,15}$")
_NAME_RE = re.compile(r"^[A-Za-z]+ [A-Za-z'.]+(?: [A-Za-z]+)?$")
# "Desk Lamp" and "New York" look like person names. A header whose last word (before an
# optional "name") is one of these holds things or places, so only the name check is
# skipped for it. "product_manager" still ends in a person and stays masked.
_THING_HEADER_RE = re.compile(
    r"(?:^|[^a-z])(?:product|item|(?:sub)?category|brand|city|state|country|region|segment|"
    r"department)(?:[^a-z]*name)?$"
)

_INTEGER_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_BOOLEAN_TRUE = {"true", "false", "yes", "no", "y", "n", "1", "0", "t", "f"}

# Common date / datetime formats tried when sniffing text columns.
_DATE_FORMATS = [
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%d-%m-%Y %H:%M:%S",
    "%d/%m/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%d/%m/%Y %H:%M",
    "%m/%d/%Y %H:%M",
]

# PII is evaluated on a bounded sample of non-null text values.
_PII_SAMPLE = 1000
_PII_RATIO = 0.6  # fraction of sample that must match a pattern

# Top values / duplicates caps
_TOP_VALUES = 3
_TOP_VALUE_LEN = 50
_DUPLICATE_SAMPLE = 3
_TYPE_SAMPLE = 5000  # values fetched for type inference / format sniffing
_STATS_SAMPLE = 10000  # bounded sample used for sample-based numeric stats

_PREVIEW_LIMIT_CAP = 200
_PREVIEW_OFFSET_CAP = 10_000
_VALUE_PREVIEW_LEN = 50

# Per-dataset locks shared across Profiler instances (concurrent requests for
# the same dataset must not corrupt profile.json or compute twice).
_DATASET_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.RLock()


def _dataset_lock(dataset_id: str) -> threading.RLock:
    with _LOCKS_GUARD:
        lock = _DATASET_LOCKS.get(dataset_id)
        if lock is None:
            lock = threading.RLock()
            _DATASET_LOCKS[dataset_id] = lock
        return lock


class _TimeoutError(Exception):
    """Raised internally when the per-profile deadline is exceeded."""


def quote_ident(name: str) -> str:
    """Quote an identifier for DuckDB / SQLite.

    Both engines use double-quoted identifiers; internal double-quotes are
    doubled. Because the *entire* identifier is wrapped and internal quotes are
    escaped, a hostile name (quotes, semicolons, keywords, unicode, very long)
    can never break out of the quoted context and is never executed as SQL.
    """
    return '"' + name.replace('"', '""') + '"'


@dataclass
class _TableSource:
    """A read-only handle to a data source.

    ``kind`` is ``"csv"`` (DuckDB) or ``"sqlite"`` (sqlite3, read-only).
    """

    kind: str
    conn: duckdb.DuckDBPyConnection | sqlite3.Connection

    def execute(self, sql: str):
        return self.conn.execute(sql)

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass


class Profiler:
    """Computes and caches a :class:`DatasetProfile` for a dataset."""

    def __init__(self, dataset_id: str, settings=None) -> None:
        self.dataset_id = dataset_id
        self.settings = settings or get_settings()
        self.deadline = time.time() + float(self.settings.PROFILE_TIMEOUT_SECONDS)
        self._lock = threading.RLock()
        self.warnings: list[str] = []
        self.sampled = False

    # ------------------------------------------------------------------ #
    # Public entry points
    # ------------------------------------------------------------------ #
    def profile(self, force: bool = False) -> DatasetProfile:
        """Return the cached profile, generating it on first call.

        Regenerates when ``force`` is true, the profile version bumps, or the
        source file mtime/size changes.
        """
        with _dataset_lock(self.dataset_id):
            if not force:
                cached = self._load_cached()
                if cached is not None and not self._is_stale(cached):
                    return cached

            profile = self._compute()
            self._persist(profile)
            return profile

    def profile_summary(self) -> Optional[dict]:
        """Compact ``{quality_score, issues_by_severity}`` without computing.

        Returns None when no cached profile exists.
        """
        cached = self._load_cached()
        if cached is None:
            return None
        by_severity: dict[str, int] = {"info": 0, "warning": 0, "critical": 0}
        for table in cached.tables:
            for issue in table.issues:
                by_severity[issue.severity.value] = by_severity.get(issue.severity.value, 0) + 1
        return {"quality_score": cached.quality_score, "issues_by_severity": by_severity}

    # ------------------------------------------------------------------ #
    # Computation
    # ------------------------------------------------------------------ #
    def _compute(self) -> DatasetProfile:
        from ..core.db import get_session_factory
        from ..models import dataset as dataset_model

        _db = get_session_factory()()
        try:
            _row = _db.get(dataset_model.Dataset, self.dataset_id)
        finally:
            _db.close()
        display_name = _row.display_name if _row else self.dataset_id
        kind, source_path = self._source_path()

        # Inspect schema (reuses Phase 1 inspection; read-only).
        # Use the display name (original filename) so table names match the
        # schema returned by GET /datasets/{id} and the preview endpoint.
        if kind == "csv":
            table_name = dataset_service.table_name_from_display(display_name)
            inspected = dataset_service.inspect_csv(source_path, display_name)
            conn = duckdb.connect(database=":memory:")
            source = self._open_csv(conn, source_path, table_name)
        else:
            inspected = dataset_service.inspect_sqlite(source_path)
            source = self._open_sqlite(source_path)

        try:
            table_profiles: list[TableProfile] = []
            try:
                for table_info in inspected["tables"]:
                    self._check_timeout()
                    table = table_info["name"]
                    qtable = quote_ident(table)
                    row_count = int(table_info.get("row_count", 0))
                    # Column names are taken from the live connection so that they
                    # always match the actual stored columns (DuckDB/SQLite may keep
                    # hostile quoted names verbatim).
                    columns = self._live_columns(source, kind, qtable)
                    table_profiles.append(
                        self._profile_table(source, kind, table, qtable, row_count, columns)
                    )
            except _TimeoutError:
                self.warnings.append(
                    "Profile deadline exceeded; returning partial results (timeout)."
                )

            quality_score = self._quality_score(table_profiles)
            return DatasetProfile(
                dataset_id=self.dataset_id,
                profile_version=PROFILE_VERSION,
                generated_at=datetime.now(UTC).replace(tzinfo=None),
                tables=table_profiles,
                quality_score=quality_score,
                warnings=list(self.warnings),
                sampled=self.sampled,
            )
        finally:
            source.close()

    # ------------------------------------------------------------------ #
    # Per-table profiling
    # ------------------------------------------------------------------ #
    def _profile_table(
        self,
        source: _TableSource,
        kind: str,
        table: str,
        qtable: str,
        row_count: int,
        columns: list[dict],
    ) -> TableProfile:
        # Truncate columns profiled when the table is very wide.
        max_columns = int(self.settings.PROFILE_MAX_COLUMNS)
        profiled_cols = columns[:max_columns]
        if len(columns) > max_columns:
            self.warnings.append(
                f"Table '{table}': only first {max_columns} of {len(columns)} columns profiled"
            )

        # Duplicate-row detection (expensive -> sampled on large tables).
        duplicate_info, duplicate_sample, table_sampled = self._duplicate_rows(
            source, qtable, columns, row_count
        )
        if table_sampled:
            self.sampled = True

        col_profiles: list[ColumnProfile] = []
        table_issues: list[QualityIssue] = []

        if duplicate_info.count > 0:
            table_issues.append(
                QualityIssue(
                    code=QualityIssueCode.DUPLICATE_ROWS,
                    severity=Severity.WARNING if duplicate_info.percent < 50 else Severity.CRITICAL,
                    message=f"{duplicate_info.count} duplicate row(s) "
                    f"({duplicate_info.percent:.1f}% of {row_count})",
                    count=duplicate_info.count,
                    details={"percent": round(duplicate_info.percent, 2)},
                )
            )

        for col in profiled_cols:
            self._check_timeout()
            col_profile = self._profile_column(source, kind, qtable, col, row_count, table_sampled)
            col_profiles.append(col_profile)
            table_issues.extend(col_profile.issues)

        # Mask duplicate-sample values for columns detected as PII.
        pii_cols = {c.name for c in col_profiles if c.pii_hint != PiiHint.NONE}
        if pii_cols and duplicate_sample:
            masked_sample: list[dict] = []
            for row in duplicate_sample:
                masked: dict = {}
                for k, v in row.items():
                    if k in pii_cols:
                        hint = next((c.pii_hint for c in col_profiles if c.name == k), PiiHint.NONE)
                        masked[k] = f"[pii:{hint.value}]"
                    else:
                        masked[k] = _truncate(v) if v is not None else None
                masked_sample.append(masked)
            duplicate_sample = masked_sample
        else:
            # Still enforce truncation on all values.
            duplicate_sample = [
                {k: (_truncate(v) if v is not None else None) for k, v in row.items()}
                for row in duplicate_sample
            ]

        return TableProfile(
            name=table,
            row_count=row_count,
            column_count=len(columns),
            duplicate_rows=duplicate_info,
            duplicate_sample=duplicate_sample,
            columns=col_profiles,
            issues=table_issues,
            sampled=table_sampled,
        )

    def _profile_column(
        self,
        source: _TableSource,
        kind: str,
        qtable: str,
        col: dict,
        row_count: int,
        table_sampled: bool,
    ) -> ColumnProfile:
        name = col["name"]
        qcol = quote_ident(name)
        original_name = col.get("original_name")
        physical_type = str(col.get("data_type") or "UNKNOWN")

        # Exact counts via SQL.
        agg = source.execute(
            f"SELECT count({qcol}), count(DISTINCT {qcol}) FROM {qtable}"
        ).fetchone()
        non_null = int(agg[0]) if agg else 0
        distinct = int(agg[1]) if agg else 0
        null_count = row_count - non_null
        null_pct = (null_count / row_count * 100.0) if row_count else 0.0
        distinct_pct = (distinct / row_count * 100.0) if row_count else 0.0
        is_constant = distinct == 1 and row_count > 0
        is_unique = distinct == row_count and row_count > 0

        issues: list[QualityIssue] = []

        # CONSTANT_COLUMN: fire for any column with exactly one distinct
        # non-null value and at least 2 rows.
        if is_constant and row_count >= 2:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.CONSTANT_COLUMN,
                    severity=Severity.WARNING,
                    column=name,
                    message="Column is constant (single distinct value).",
                    count=1,
                )
            )

        # ALL_NULL / HIGH_NULLS (exact counts).
        if row_count > 0 and null_count == row_count:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.ALL_NULL,
                    severity=Severity.CRITICAL,
                    column=name,
                    message="Every value is null.",
                    count=null_count,
                )
            )
        elif null_pct >= 50:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.HIGH_NULLS,
                    severity=Severity.CRITICAL,
                    column=name,
                    message=f"{null_pct:.1f}% of values are null.",
                    count=null_count,
                    details={"null_pct": round(null_pct, 2)},
                )
            )
        elif null_pct >= 20:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.HIGH_NULLS,
                    severity=Severity.WARNING,
                    column=name,
                    message=f"{null_pct:.1f}% of values are null.",
                    count=null_count,
                    details={"null_pct": round(null_pct, 2)},
                )
            )

        # Fetch a bounded sample of non-null values for inference / issues.
        sample = self._fetch_sample(source, qtable, qcol, row_count)
        sample_non_null = [v for v in sample if v is not None and str(v).strip() != ""]

        semantic_type, format_hint = self._infer_semantic_type(
            name, physical_type, sample_non_null, distinct, row_count
        )

        # NUMERIC_AS_TEXT: numeric values stored in a text physical column.
        physical_is_text = (
            any(k in physical_type.upper() for k in ("VARCHAR", "CHAR", "TEXT", "STRING"))
            or physical_type == "UNKNOWN"
        )
        if semantic_type in (SemanticType.INTEGER, SemanticType.FLOAT) and physical_is_text:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.NUMERIC_AS_TEXT,
                    severity=Severity.WARNING,
                    column=name,
                    message="Numeric values stored as a text column.",
                    count=len(sample_non_null),
                    details={"detected_as": semantic_type.value},
                )
            )

        # Type-specific stats + text-ish issues.
        numeric_stats: Optional[NumericStats] = None
        datetime_stats: Optional[DatetimeStats] = None
        text_stats: Optional[TextStats] = None

        if semantic_type in (SemanticType.INTEGER, SemanticType.FLOAT):
            numeric_stats = self._numeric_stats(source, qtable, qcol, sample_non_null)
            if numeric_stats is not None and numeric_stats.min is not None:
                self._non_negative_check(name, numeric_stats.min, issues)
        elif semantic_type in (SemanticType.DATETIME, SemanticType.DATE):
            datetime_stats = self._datetime_stats(source, qtable, qcol, sample_non_null)
            self._future_date_check(name, sample_non_null, issues)
        elif semantic_type == SemanticType.TEXT:
            text_stats = self._text_stats(sample_non_null)

        # PII hint. Never logs or returns raw values.
        # Text/categorical columns always checked. Numeric columns are checked too
        # because phone/card IDs may be stored as numbers; _pii_hint requires a
        # strong value-pattern match (and for plain 10-digit phones, a phone-like
        # column name) so this does not create name-only false positives.
        pii_hint = PiiHint.NONE
        pii_ratio = 0.0
        if (
            semantic_type
            in (
                SemanticType.TEXT,
                SemanticType.CATEGORICAL,
                SemanticType.INTEGER,
                SemanticType.FLOAT,
                SemanticType.IDENTIFIER,
                SemanticType.CONSTANT,
            )
            and sample_non_null
        ):
            pii_hint, pii_ratio = self._pii_hint(sample_non_null, name)
        if pii_hint != PiiHint.NONE:
            numeric_stats = None  # min/max would be real phone/card/ID numbers

        # Top values (masked when PII).
        top_values = self._top_values(source, qtable, qcol, row_count, sample_non_null, pii_hint)

        # Column-level quality issues (from sample).
        issues.extend(self._text_issues(name, sample_non_null, physical_type, semantic_type))
        issues.extend(
            self._cardinality_issues(name, semantic_type, distinct, distinct_pct, row_count)
        )
        if format_hint:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.DATE_AS_TEXT,
                    severity=Severity.WARNING,
                    column=name,
                    message=f"Dates stored as text (detected format: {format_hint}).",
                    count=len(sample_non_null),
                    details={"format": format_hint},
                )
            )
        if pii_hint != PiiHint.NONE:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.PII_DETECTED,
                    severity=Severity.INFO,
                    column=name,
                    message=f"Possible {pii_hint.value} values detected "
                    f"({pii_ratio:.0%} of sampled values).",
                    count=0,
                    details={"match_ratio": round(pii_ratio, 2)},
                )
            )

        # Identifier uniqueness check.
        if semantic_type == SemanticType.IDENTIFIER and not is_unique and row_count > 0:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.DUPLICATE_KEY,
                    severity=Severity.CRITICAL,
                    column=name,
                    message="Identifier column is not unique.",
                    count=row_count - distinct,
                    details={"distinct": distinct, "row_count": row_count},
                )
            )

        return ColumnProfile(
            name=name,
            original_name=original_name,
            physical_type=physical_type,
            semantic_type=semantic_type,
            null_count=null_count,
            null_pct=round(null_pct, 2),
            distinct_count=distinct,
            distinct_pct=round(distinct_pct, 2),
            is_constant=is_constant,
            is_unique=is_unique,
            pii_hint=pii_hint,
            numeric_stats=numeric_stats,
            datetime_stats=datetime_stats,
            text_stats=text_stats,
            top_values=top_values,
            issues=issues,
            sampled=table_sampled,
        )

    # ------------------------------------------------------------------ #
    # Connections
    # ------------------------------------------------------------------ #
    def _source_path(self) -> tuple[str, str]:
        from ..core.db import get_session_factory
        from ..models import dataset as dataset_model

        db = get_session_factory()()
        try:
            row = db.get(dataset_model.Dataset, self.dataset_id)
        finally:
            db.close()
        if row is None:
            raise AppError("not_found", "Dataset not found", status_code=404)
        storage_dir = os.path.join(self.settings.DATA_DIR, "datasets", self.dataset_id)
        source_name = "source.csv" if row.kind == "csv" else "source.db"
        return row.kind, os.path.join(storage_dir, source_name)

    def _open_csv(self, conn, path: str, table_name: str) -> _TableSource:
        qtable = quote_ident(table_name)
        with dataset_service.utf8_csv(path) as (sql_path, _text):
            conn.execute(
                f"CREATE TABLE {qtable} AS SELECT * FROM {dataset_service.read_csv_sql(sql_path)}"
            )
        return _TableSource(kind="csv", conn=conn)

    def _open_sqlite(self, path: str) -> _TableSource:
        abs_path = os.path.abspath(path).replace("\\", "/")
        uri = f"file:{abs_path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        return _TableSource(kind="sqlite", conn=conn)

    def _live_columns(self, source: _TableSource, kind: str, qtable: str) -> list[dict]:
        """Return the actual columns of a table from the live read-only connection.

        Using the live connection (rather than the Phase 1 inspection) guarantees
        the names match what DuckDB / SQLite actually stored, which matters for
        hostile quoted identifiers.
        """
        if kind == "csv":
            rows = source.execute(f"DESCRIBE {qtable}").fetchall()
            return [{"name": str(r[0]), "data_type": str(r[1])} for r in rows]
        rows = source.execute(f"PRAGMA table_info({qtable})").fetchall()
        return [{"name": str(r[1]), "data_type": str(r[2] or "UNKNOWN")} for r in rows]

    # ------------------------------------------------------------------ #
    # SQL helpers
    # ------------------------------------------------------------------ #
    def _fetch_sample(self, source: _TableSource, qtable: str, qcol: str, row_count: int) -> list:
        """Fetch up to _TYPE_SAMPLE non-null values (deterministic storage order)."""
        sql = f"SELECT {qcol} FROM {qtable} WHERE {qcol} IS NOT NULL LIMIT {_TYPE_SAMPLE}"
        rows = source.execute(sql).fetchall()
        return [r[0] for r in rows]

    def _check_timeout(self) -> None:
        if time.time() >= self.deadline:
            raise _TimeoutError("profile deadline exceeded")

    # ------------------------------------------------------------------ #
    # Semantic type inference
    # ------------------------------------------------------------------ #
    def _infer_semantic_type(
        self,
        name: str,
        physical_type: str,
        sample: list,
        distinct: int,
        row_count: int,
    ) -> tuple[SemanticType, Optional[str]]:
        pt = physical_type.upper()
        is_numeric_physical = any(
            k in pt for k in ("INT", "DECIMAL", "NUMERIC", "DOUBLE", "REAL", "FLOAT")
        )
        is_text_physical = (
            any(k in pt for k in ("VARCHAR", "CHAR", "TEXT", "STRING")) or pt == "UNKNOWN"
        )
        is_date_physical = any(k in pt for k in ("DATE", "TIME", "TIMESTAMP"))

        if row_count == 0 or distinct == 0:
            return SemanticType.EMPTY, None
        if distinct == 1:
            return SemanticType.CONSTANT, None

        # Identifier takes precedence for high-uniqueness id-like columns.
        if self._looks_like_identifier(name):
            unique_pct = distinct / row_count if row_count else 0
            if unique_pct >= _IDENTIFIER_MIN_UNIQUE_PCT:
                return SemanticType.IDENTIFIER, None

        if is_numeric_physical and not is_text_physical:
            return self._int_or_float(sample), None

        if is_date_physical:
            return SemanticType.DATETIME, None

        if is_text_physical:
            # numbers stored as text
            if sample and all(_looks_like_integer(v) for v in sample):
                return SemanticType.INTEGER, None
            if sample and all(_looks_like_float(v) for v in sample):
                return SemanticType.FLOAT, None
            # booleans stored as text / 0-1
            lowered = [str(v).strip().lower() for v in sample]
            if sample and all(v in _BOOLEAN_TRUE for v in lowered):
                return SemanticType.BOOLEAN, None
            # dates stored as text
            fmt = self._sniff_date_format(sample)
            if fmt:
                return SemanticType.DATETIME, fmt
            # categorical vs text
            threshold = max(20, 0.05 * row_count) if row_count else 20
            if distinct <= threshold:
                return SemanticType.CATEGORICAL, None
            return SemanticType.TEXT, None

        return SemanticType.TEXT, None

    @staticmethod
    def _looks_like_identifier(name: str) -> bool:
        return bool(_IDENTIFIER_NAME_RE.search(name)) or name.lower() in {"id"}

    @staticmethod
    def _int_or_float(sample: list) -> SemanticType:
        for v in sample:
            s = str(v).strip()
            if "." in s or "e" in s.lower():
                return SemanticType.FLOAT
        return SemanticType.INTEGER

    # ------------------------------------------------------------------ #
    # Type-specific statistics
    # ------------------------------------------------------------------ #
    def _numeric_stats(
        self, source: _TableSource, qtable: str, qcol: str, sample: list
    ) -> Optional[NumericStats]:
        """Exact min/max/mean via SQL; std/median/p25/p75 from a bounded sample."""
        try:
            agg = source.execute(
                f"SELECT min(CAST({qcol} AS DOUBLE)), max(CAST({qcol} AS DOUBLE)), "
                f"avg(CAST({qcol} AS DOUBLE)) FROM {qtable} WHERE {qcol} IS NOT NULL"
            ).fetchone()
        except Exception:
            return None
        if not agg or agg[0] is None:
            return None
        vmin = float(agg[0])
        vmax = float(agg[1])
        mean = float(agg[2])

        values = sorted(float(v) for v in sample if _is_number(v))
        std = median = p25 = p75 = None
        if values:
            std = _sample_std(values)
            median = _percentile(values, 0.5)
            p25 = _percentile(values, 0.25)
            p75 = _percentile(values, 0.75)

        return NumericStats(
            min=round(vmin, 6),
            max=round(vmax, 6),
            mean=round(mean, 6),
            median=None if median is None else round(median, 6),
            std=None if std is None else round(std, 6),
            p25=None if p25 is None else round(p25, 6),
            p75=None if p75 is None else round(p75, 6),
        )

    def _datetime_stats(
        self, source: _TableSource, qtable: str, qcol: str, sample: list
    ) -> Optional[DatetimeStats]:
        try:
            agg = source.execute(
                f"SELECT min(CAST({qcol} AS VARCHAR)), max(CAST({qcol} AS VARCHAR)) "
                f"FROM {qtable} WHERE {qcol} IS NOT NULL"
            ).fetchone()
        except Exception:
            return None
        if not agg or agg[0] is None:
            return None
        vmin = str(agg[0])
        vmax = str(agg[1])
        span = None
        try:
            from datetime import datetime as _dt

            d1 = _dt.fromisoformat(vmin.replace("Z", "+00:00"))
            d2 = _dt.fromisoformat(vmax.replace("Z", "+00:00"))
            span = abs((d2 - d1).total_seconds()) / 86400.0
        except Exception:
            span = None
        return DatetimeStats(min=vmin, max=vmax, span_days=None if span is None else round(span, 2))

    @staticmethod
    def _text_stats(sample: list) -> Optional[TextStats]:
        if not sample:
            return None
        lengths = [len(str(v)) for v in sample]
        return TextStats(
            min_len=min(lengths),
            max_len=max(lengths),
            avg_len=round(sum(lengths) / len(lengths), 2),
        )

    def _non_negative_check(self, name: str, vmin: float, issues: list) -> None:
        if vmin < 0 and _NONNEGATIVE_NAME_RE.search(name):
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.NEGATIVE_IN_NONNEGATIVE_LIKE,
                    severity=Severity.WARNING,
                    column=name,
                    message=f"Negative values found in a '{name}' column.",
                    count=1,
                    details={"min": vmin},
                )
            )

    def _future_date_check(self, name: str, sample: list, issues: list) -> None:
        now = datetime.now(UTC)
        count = 0
        for v in sample[:200]:
            try:
                from datetime import datetime as _dt

                d = _dt.fromisoformat(str(v).replace("Z", "+00:00"))
                if d.tzinfo is None:
                    d = d.replace(tzinfo=UTC)
                if d > now:
                    count += 1
            except Exception:
                continue
        if count:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.FUTURE_DATES,
                    severity=Severity.WARNING,
                    column=name,
                    message=f"{count} sampled value(s) are in the future.",
                    count=count,
                )
            )

    # ------------------------------------------------------------------ #
    # PII hints (never returns or logs raw matched values)
    # ------------------------------------------------------------------ #
    def _pii_hint(self, sample: list, name: str) -> tuple[PiiHint, float]:
        candidates = sample[:_PII_SAMPLE]
        if not candidates:
            return PiiHint.NONE, 0.0
        name_l = name.lower()
        # Weak name signal (never sufficient alone to mark PII).
        name_hint: Optional[PiiHint] = None
        if any(k in name_l for k in ("email", "e_mail")):
            name_hint = PiiHint.EMAIL
        elif any(k in name_l for k in ("phone", "tel", "mobile", "contact")):
            name_hint = PiiHint.PHONE
        elif any(k in name_l for k in ("card", "cc", "pan")):
            name_hint = PiiHint.CARD_LIKE
        elif any(k in name_l for k in ("ssn", "national_id", "aadhar", "nin")):
            name_hint = PiiHint.NATIONAL_ID_LIKE
        elif any(k in name_l for k in ("name", "firstname", "lastname", "full_name")):
            name_hint = PiiHint.NAME_LIKE

        spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", name).lower()  # ProductName
        is_thing = _THING_HEADER_RE.search(spaced) is not None

        best_hint = PiiHint.NONE
        best_ratio = 0.0
        for hint, rx in (
            (PiiHint.EMAIL, _EMAIL_RE),
            (PiiHint.PHONE, _PHONE_RE),
            (PiiHint.CARD_LIKE, _CARD_RE),
            (PiiHint.NATIONAL_ID_LIKE, _NATIONAL_ID_RE),
            (PiiHint.NAME_LIKE, _NAME_RE),
        ):
            if hint == PiiHint.NAME_LIKE and is_thing:
                continue
            matches = sum(1 for v in candidates if rx.match(str(v).strip()))
            ratio = matches / len(candidates)
            if ratio > best_ratio:
                best_ratio = ratio
                best_hint = hint
        # Phone special case: plain local 10-digit numbers (no separators) are
        # common in IDs/quantities, so the strict phone regex does NOT match
        # them. Only when the column name suggests a phone field AND a plain
        # 10-digit pattern dominates do we treat it as phone PII. This takes
        # precedence over generic national-id matches for 9-15 digit numbers.
        if name_hint == PiiHint.PHONE:
            plain_phone = re.compile(r"^\d{10}$")
            plain_ratio = sum(1 for v in candidates if plain_phone.match(str(v).strip())) / len(
                candidates
            )
            if plain_ratio >= _PII_RATIO:
                return PiiHint.PHONE, plain_ratio

        # Normal threshold: pattern must match a strong majority.
        if best_ratio >= _PII_RATIO:
            return best_hint, best_ratio

        # Name hint may lower the effective threshold, but column-name match
        # alone must never produce PII_DETECTED. Only return name_hint if the
        # regex-based ratio is already above the minimum floor.
        if name_hint is not None and best_ratio >= 0.10:
            return best_hint, best_ratio
        return PiiHint.NONE, best_ratio

    # ------------------------------------------------------------------ #
    # Top values (masked when PII is detected)
    # ------------------------------------------------------------------ #
    def _top_values(
        self,
        source: _TableSource,
        qtable: str,
        qcol: str,
        row_count: int,
        sample: list,
        pii_hint: PiiHint,
    ) -> list[TopValue]:
        if pii_hint != PiiHint.NONE:
            # Masked placeholder: count only, no raw value.
            distinct = len({str(v) for v in sample})
            return [TopValue(value=f"[pii:{pii_hint.value}]", count=distinct)]
        # Frequency via SQL, deterministic ordering by count desc then value.
        sql = (
            f"SELECT {qcol}, count(*) AS c FROM {qtable} "
            f"WHERE {qcol} IS NOT NULL GROUP BY {qcol} "
            f"ORDER BY c DESC, {qcol} LIMIT {_TOP_VALUES}"
        )
        try:
            rows = source.execute(sql).fetchall()
        except Exception:
            rows = []
        out: list[TopValue] = []
        for value, count in rows:
            out.append(TopValue(value=_truncate(value), count=int(count)))
        return out

    # ------------------------------------------------------------------ #
    # Column-level text quality issues
    # ------------------------------------------------------------------ #
    def _text_issues(
        self, name: str, sample: list, physical_type: str, semantic_type: SemanticType
    ) -> list[QualityIssue]:
        issues: list[QualityIssue] = []
        if not sample or semantic_type not in (SemanticType.TEXT, SemanticType.CATEGORICAL):
            return issues

        is_text_physical = (
            any(k in physical_type.upper() for k in ("VARCHAR", "CHAR", "TEXT", "STRING"))
            or physical_type == "UNKNOWN"
        )

        # Whitespace padding.
        padded = sum(1 for v in sample if str(v) != str(v).strip())
        if padded:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.WHITESPACE_PADDING,
                    severity=Severity.INFO,
                    column=name,
                    message=f"{padded} sampled value(s) have leading/trailing whitespace.",
                    count=padded,
                )
            )

        # Blank strings that should be nulls.
        blanks = sum(1 for v in sample if str(v).strip() == "")
        if blanks and is_text_physical:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.EMPTY_STRING_AS_NULL,
                    severity=Severity.INFO,
                    column=name,
                    message=f"{blanks} sampled blank string(s) that should be nulls.",
                    count=blanks,
                )
            )

        # Mixed types: numeric-looking values inside a text column.
        numeric_like = sum(1 for v in sample if _looks_like_float(v))
        if 0 < numeric_like < len(sample):
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.MIXED_TYPES,
                    severity=Severity.INFO,
                    column=name,
                    message=f"{numeric_like} sampled value(s) look numeric in a text column.",
                    count=numeric_like,
                )
            )

        # Inconsistent case: same value differing only by case/whitespace.
        normalized: dict[str, list] = {}
        for v in sample:
            key = str(v).strip().lower()
            normalized.setdefault(key, []).append(str(v))
        groups = [g for g in normalized.values() if len(set(g)) > 1]
        if groups:
            issues.append(
                QualityIssue(
                    code=QualityIssueCode.INCONSISTENT_CASE,
                    severity=Severity.INFO,
                    column=name,
                    message=f"{len(groups)} value group(s) differ only by case/whitespace.",
                    count=len(groups),
                    details={"groups": len(groups)},
                )
            )

        return issues

    @staticmethod
    def _cardinality_issues(
        name: str, semantic_type: SemanticType, distinct: int, distinct_pct: float, row_count: int
    ) -> list[QualityIssue]:
        issues: list[QualityIssue] = []
        if semantic_type == SemanticType.TEXT and row_count > 0:
            # High cardinality text that is not an identifier.
            if distinct_pct > 90 and distinct > 50:
                issues.append(
                    QualityIssue(
                        code=QualityIssueCode.HIGH_CARDINALITY_TEXT,
                        severity=Severity.INFO,
                        column=name,
                        message="High-cardinality text column.",
                        count=distinct,
                        details={"distinct_pct": round(distinct_pct, 2)},
                    )
                )
        return issues

    def _sniff_date_format(self, sample: list) -> Optional[str]:
        """Try a bounded set of formats; report the first that parses all samples."""
        if not sample:
            return None
        candidates = sample[: min(len(sample), 50)]
        for fmt in _DATE_FORMATS:
            ok = True
            for v in candidates:
                try:
                    datetime.strptime(str(v).strip(), fmt)
                except Exception:
                    ok = False
                    break
            if ok:
                return fmt
        return None

    # ------------------------------------------------------------------ #
    # Duplicate detection
    # ------------------------------------------------------------------ #
    def _duplicate_rows(
        self, source: _TableSource, qtable: str, columns: list[dict], row_count: int
    ) -> tuple[DuplicateInfo, list[dict], bool]:
        sampled = False
        if row_count == 0:
            return DuplicateInfo(count=0, percent=0.0), [], False

        col_exprs = ", ".join(quote_ident(c["name"]) for c in columns) or "*"

        sample_rows = min(row_count, int(self.settings.PROFILE_SAMPLE_ROWS))
        if row_count > self.settings.PROFILE_SAMPLE_ROWS:
            sampled = True
            self.sampled = True
            sql = (
                f"SELECT {col_exprs}, count(*) AS c FROM ("
                f"SELECT {col_exprs} FROM {qtable} LIMIT {sample_rows}"
                f") AS s GROUP BY {col_exprs} HAVING count(*) > 1 "
                f"ORDER BY c DESC LIMIT {_DUPLICATE_SAMPLE}"
            )
        else:
            sample_rows = row_count
            sql = (
                f"SELECT {col_exprs}, count(*) AS c FROM {qtable} "
                f"GROUP BY {col_exprs} HAVING count(*) > 1 "
                f"ORDER BY c DESC LIMIT {_DUPLICATE_SAMPLE}"
            )

        try:
            rows = source.execute(sql).fetchall()
        except Exception:
            rows = []

        # Count of duplicate (extra) rows = row_count - distinct rows.
        if sampled:
            # Approximate from sample: scale is not applied; report sample-based count.
            dup_count = sum(int(r[-1]) - 1 for r in rows)
            denom = max(1, sample_rows)
        else:
            distinct_sql = f"SELECT count(*) FROM (SELECT DISTINCT {col_exprs} FROM {qtable})"
            try:
                distinct_row = source.execute(distinct_sql).fetchone()
                distinct_rows = int(distinct_row[0]) if distinct_row is not None else row_count
            except Exception:
                distinct_rows = row_count
            dup_count = row_count - distinct_rows
            denom = row_count
        dup_count = max(0, dup_count)
        percent = dup_count / denom * 100.0

        # Collect a small sample of duplicate rows. PII masking is applied later
        # by the caller once column PII hints are known.
        sample_out: list[dict] = []
        for r in rows[:_DUPLICATE_SAMPLE]:
            entry: dict = {}
            for i, c in enumerate(columns):
                entry[c["name"]] = _truncate(r[i])
            sample_out.append(entry)

        return DuplicateInfo(count=dup_count, percent=round(percent, 2)), sample_out, sampled

    # ------------------------------------------------------------------ #
    # Quality score
    # ------------------------------------------------------------------ #
    def _quality_score(self, table_profiles: list[TableProfile]) -> float:
        """Documented formula: start at 100, subtract capped penalties.

        Penalties (per table):
          * each critical issue: -12 (cap -60 per table)
          * each warning issue:  -6  (cap -30 per table)
          * each info issue:     -2  (cap -10 per table)
          * null percentage:     -null_pct/10 per table (cap -30)
          * duplicate percent:   -duplicate_percent/5 per table (cap -30)
        Score is clamped to [0, 100].
        """
        score = 100.0
        for table in table_profiles:
            crit = sum(1 for i in table.issues if i.severity == Severity.CRITICAL)
            warn = sum(1 for i in table.issues if i.severity == Severity.WARNING)
            info = sum(1 for i in table.issues if i.severity == Severity.INFO)
            score -= min(60, crit * 12)
            score -= min(30, warn * 6)
            score -= min(10, info * 2)
            score -= min(30, table.duplicate_rows.percent / 5.0)
            max_null = max((c.null_pct for c in table.columns), default=0.0)
            score -= min(30, max_null / 10.0)
        return max(0.0, min(100.0, round(score, 2)))

    # ------------------------------------------------------------------ #
    # Caching
    # ------------------------------------------------------------------ #
    def _profile_path(self) -> str:
        return os.path.join(self.settings.DATA_DIR, "datasets", self.dataset_id, "profile.json")

    def _source_signature(self) -> tuple[float, int]:
        kind, path = self._source_path()
        st = os.stat(path)
        return st.st_mtime, st.st_size

    def _is_stale(self, cached: DatasetProfile) -> bool:
        from ..core.db import get_session_factory
        from ..models import dataset as dataset_model

        db = get_session_factory()()
        try:
            row = db.get(dataset_model.Dataset, self.dataset_id)
        finally:
            db.close()
        if row is None:
            return True
        try:
            mtime, size = self._source_signature()
        except OSError:
            return True
        meta = self._read_meta()
        if meta is None:
            return True
        if meta.get("profile_version") != PROFILE_VERSION:
            return True
        if abs(meta.get("source_mtime", -1) - mtime) > 1.0:
            return True
        if meta.get("source_size") != size:
            return True
        return False

    def _read_meta(self) -> Optional[dict]:
        path = self._profile_path()
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {
                "profile_version": data.get("profile_version"),
                "source_mtime": data.get("source_mtime"),
                "source_size": data.get("source_size"),
            }
        except Exception:
            return None

    def _load_cached(self) -> Optional[DatasetProfile]:
        path = self._profile_path()
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return DatasetProfile.model_validate(data)
        except Exception:
            return None

    def _persist(self, profile: DatasetProfile) -> None:
        """Atomic write (temp file + rename) so concurrent writers cannot corrupt."""
        path = self._profile_path()
        try:
            mtime, size = self._source_signature()
        except FileNotFoundError:
            # Deleted while it was being profiled: do not recreate its folder.
            raise NotFoundError("Dataset not found") from None
        payload = profile.model_dump(mode="json")
        payload["source_mtime"] = mtime
        payload["source_size"] = size
        tmp = path + f".tmp.{os.getpid()}.{threading.get_ident()}"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, sort_keys=True)
            os.replace(tmp, path)
        finally:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
        # Record version + generated_at in the registry.
        self._write_meta(profile.profile_version, profile.generated_at, mtime, size)

    def _write_meta(self, version: int, generated_at: datetime, mtime: float, size: int) -> None:
        from ..core.db import get_session_factory
        from ..models import dataset as dataset_model

        db = get_session_factory()()
        try:
            row = db.get(dataset_model.DatasetProfileMeta, self.dataset_id)
            if row is None:
                row = dataset_model.DatasetProfileMeta(
                    dataset_id=self.dataset_id,
                    profile_version=version,
                    generated_at=generated_at,
                    source_mtime=mtime,
                    source_size=size,
                )
                db.add(row)
            else:
                row.profile_version = version
                row.generated_at = generated_at
                row.source_mtime = mtime
                row.source_size = size
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


def profile_summary_for_dataset(dataset_id: str, settings=None) -> Optional[dict]:
    """Compact ``{quality_score, issues_by_severity}`` from the cached profile.

    Returns None when no cached profile exists. Never forces computation.
    """
    settings = settings or get_settings()
    path = os.path.join(settings.DATA_DIR, "datasets", dataset_id, "profile.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    by_severity = {"info": 0, "warning": 0, "critical": 0}
    for table in data.get("tables", []):
        for issue in table.get("issues", []):
            sev = issue.get("severity", "info")
            by_severity[sev] = by_severity.get(sev, 0) + 1
    return {"quality_score": data.get("quality_score", 0), "issues_by_severity": by_severity}


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


def _is_number(v) -> bool:
    try:
        float(v)
        return True
    except Exception:
        return False


def _sample_std(values: list[float]) -> Optional[float]:
    n = len(values)
    if n < 2:
        return None
    mean = sum(values) / n
    var = sum((x - mean) ** 2 for x in values) / (n - 1)
    return var**0.5


def _percentile(sorted_values: list[float], p: float) -> Optional[float]:
    n = len(sorted_values)
    if n == 0:
        return None
    if n == 1:
        return sorted_values[0]
    k = (n - 1) * p
    f = int(k)
    c = min(f + 1, n - 1)
    if f == c:
        return sorted_values[int(k)]
    d0 = sorted_values[f] * (c - k)
    d1 = sorted_values[c] * (k - f)
    return d0 + d1


def scrub_text(text: str) -> str:
    """Replace inline PII inside free text with ``[pii:<hint>]``.

    Detects emails, 16-digit card numbers, formatted national-ID-like numbers and
    formatted phone numbers. Not detected: personal names, and numbers without
    separators (a bare 10-digit phone looks like any other ID). Shared by every
    place that emits cell text: profile values, preview, prompt samples, query
    results and engine error messages.
    """
    text = _INLINE_EMAIL_RE.sub(f"[pii:{PiiHint.EMAIL.value}]", text)
    text = _INLINE_CARD_RE.sub(f"[pii:{PiiHint.CARD_LIKE.value}]", text)
    text = _INLINE_NATIONAL_ID_RE.sub(f"[pii:{PiiHint.NATIONAL_ID_LIKE.value}]", text)
    return _INLINE_PHONE_RE.sub(_phone_sub, text)


def _phone_sub(m: re.Match[str]) -> str:
    digits = sum(ch.isdigit() for ch in m.group(0))
    return f"[pii:{PiiHint.PHONE.value}]" if 7 <= digits <= 15 else m.group(0)


def _truncate(v, limit: int = _TOP_VALUE_LEN) -> str:
    """Scrub inline PII, then cap the length."""
    # Slice first: bounds the scrubbing work on very long cells.
    text = "" if v is None else str(v)[: limit * 8]
    text = scrub_text(text)
    if len(text) > limit:
        text = text[: max(1, limit - 1)] + "\u2026"
    return text


# ---------------------------------------------------------------------------
# Schema context for LLM prompts (Phase 3 consumer)
# ---------------------------------------------------------------------------


def _wrap_data(text: str) -> str:
    """Wrap a piece of untrusted text so it is clearly treated as data.

    Hostile content (quotes, semicolons, SQL keywords, prompt-injection text)
    is delimited and any wrapper sequences inside it are escaped, so it cannot
    be mistaken for an instruction or break the output format.
    """
    text = str(text)
    text = text.replace("]]", "\\]]").replace("[[", "\\[[")
    return f"[[{text}]]"


def _preview_cell(v) -> Optional[str]:
    if v is None:
        return None
    return _truncate(v, _VALUE_PREVIEW_LEN)


def preview_table(
    dataset_id: str, table: str, limit: int = 50, offset: int = 0, settings=None
) -> dict:
    """Read-only preview of ``limit`` rows starting at ``offset`` for ``table``.

    The table name is validated against the dataset's known tables (allowlist).
    Values are truncated to _VALUE_PREVIEW_LEN chars. The source is never
    modified (DuckDB in-memory for CSV; sqlite3 read-only for .db).
    PII columns are masked using the profile, which is computed first if there is
    no fresh cached one. Columns the profile did not cover (column cap, timeout)
    are masked as ``[pii:unchecked]`` rather than shown.
    """
    settings = settings or get_settings()
    # Resolve the display name (original filename) so table names match the
    # schema returned by GET /datasets/{id} (which inspects with display_name).
    from ..core.db import get_session_factory
    from ..models import dataset as dataset_model

    _db = get_session_factory()()
    try:
        _row = _db.get(dataset_model.Dataset, dataset_id)
    finally:
        _db.close()
    display_name = _row.display_name if _row else dataset_id

    profiler = Profiler(dataset_id, settings)
    kind, path = profiler._source_path()
    if kind == "csv":
        table_name = dataset_service.table_name_from_display(display_name)
        inspected = dataset_service.inspect_csv(path, display_name)
        conn = duckdb.connect(database=":memory:")
        source = profiler._open_csv(conn, path, table_name)
    else:
        inspected = dataset_service.inspect_sqlite(path)
        source = profiler._open_sqlite(path)
    try:
        tables = {t["name"]: t for t in inspected["tables"]}
        if table not in tables:
            raise ValidationError(f"Unknown table '{table}'.")
        profile = profiler.profile()
        columns = tables[table]["columns"]
        qtable = quote_ident(table)
        # The stored names can differ from the public, sanitized ones (blank or
        # duplicate headers, symbols), so match the two by position.
        live = profiler._live_columns(source, kind, qtable)
        col_exprs = ", ".join(quote_ident(c["name"]) for c in live)
        sql = (
            f"SELECT {col_exprs} FROM {qtable} "
            f"LIMIT {max(0, int(limit))} OFFSET {max(0, int(offset))}"
        )
        rows = source.execute(sql).fetchall()

        hints = ["unchecked"] * len(columns)
        for t in profile.tables:
            if t.name == table:
                for i, col in enumerate(t.columns[: len(columns)]):
                    hints[i] = col.pii_hint.value

        out_rows = []
        for row in rows:
            out_row = []
            for hint, v in zip(hints, row, strict=True):
                if v is not None and hint != PiiHint.NONE.value:
                    out_row.append(f"[pii:{hint}]")
                else:
                    out_row.append(_preview_cell(v))
            out_rows.append(out_row)
        return {
            "table": table,
            "columns": [c["name"] for c in columns],
            "rows": out_rows,
            "row_count": len(out_rows),
            "limit": int(limit),
            "offset": int(offset),
        }
    finally:
        source.close()


def _looks_like_integer(v) -> bool:
    return bool(_INTEGER_RE.match(str(v).strip()))


def _looks_like_float(v) -> bool:
    return bool(_FLOAT_RE.match(str(v).strip()))


def build_schema_context(
    profile: DatasetProfile, *, max_sample_rows: int = 3, include_samples: bool = True
) -> str:
    """Render a compact, deterministic text block describing a profile.

    Intended for later LLM prompts (Phase 3). Honors PII hints (never includes
    sample values for PII columns) and wraps all identifiers and values as data.
    Raw values are truncated to 50 chars and capped to 3 examples.
    """
    lines: list[str] = []
    lines.append(f"profile_version={profile.profile_version}")
    lines.append(f"quality_score={profile.quality_score}")
    if profile.warnings:
        lines.append("warnings=" + "; ".join(profile.warnings))
    for table in profile.tables:
        lines.append(
            f"\nTABLE {_wrap_data(table.name)} rows={table.row_count} columns={table.column_count}"
        )
        if table.duplicate_rows.count:
            lines.append(
                f"  duplicate_rows={table.duplicate_rows.count} ({table.duplicate_rows.percent}%)"
            )
        for issue in table.issues:
            lines.append(f"  TABLE_ISSUE [{issue.code.value}] {issue.message}")
        for col in table.columns:
            lines.append(
                f"  COLUMN {_wrap_data(col.name)} physical={col.physical_type} "
                f"semantic={col.semantic_type.value} null={col.null_pct}% "
                f"distinct={col.distinct_pct}% unique={col.is_unique} "
                f"constant={col.is_constant} pii={col.pii_hint.value}"
            )
            if col.numeric_stats:
                ns = col.numeric_stats
                lines.append(
                    f"    numeric min={ns.min} max={ns.max} mean={ns.mean} "
                    f"median={ns.median} p25={ns.p25} p75={ns.p75} std={ns.std}"
                )
            if col.datetime_stats:
                ds = col.datetime_stats
                lines.append(f"    datetime min={ds.min} max={ds.max} span_days={ds.span_days}")
            if col.text_stats:
                ts = col.text_stats
                lines.append(
                    f"    text min_len={ts.min_len} max_len={ts.max_len} avg_len={ts.avg_len}"
                )
            for issue in col.issues:
                lines.append(f"    COLUMN_ISSUE [{issue.code.value}] {issue.message}")
            if include_samples and col.top_values and col.pii_hint == PiiHint.NONE:
                vals = ", ".join(
                    f"{_wrap_data(_truncate(tv.value, 50))}={tv.count}"
                    for tv in col.top_values[:max_sample_rows]
                )
                lines.append(f"    top_values={vals}")
            elif col.pii_hint != PiiHint.NONE:
                lines.append(f"    top_values=[PII:{col.pii_hint.value} masked]")
    return "\n".join(lines)
