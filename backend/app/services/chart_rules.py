"""Chart rules that override the model's suggestion (G33, docs/contract/phase4.md)."""

from __future__ import annotations

import re
from typing import Any, Optional

from .sql_types import QueryResult

MAX_PIE_SLICES = 8
MAX_SERIES = 8

_DATE_TEXT_RE = re.compile(
    r"\d{4}(?:-?(?:0[1-9]|1[0-2])(?:-?\d{2}(?:[T ]\d{2}:\d{2}.*)?)?|-?Q[1-4]|-?W\d{2})?"
)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _numeric(values: list) -> bool:
    present = [v for v in values if v is not None]
    return bool(present) and all(_is_number(v) for v in present)


def _ordered(values: list) -> bool:
    """Numbers, or text that is a year, quarter, week, month, date or timestamp."""
    present = [v for v in values if v is not None]
    if not present:
        return False
    return _numeric(values) or all(
        isinstance(v, str) and _DATE_TEXT_RE.fullmatch(v) is not None for v in present
    )


def apply_chart_rules(spec: Optional[dict], result: QueryResult) -> Optional[dict]:
    """The chart to draw for ``result``: ``spec``, a suitable replacement, or None (table)."""
    if spec is None or spec["type"] == "table":
        return spec
    names = [c.name for c in result.columns]
    masked = set(result.masked_columns)
    used = [spec[k] for k in ("x", "y") if k in spec]
    if not result.rows or any(names.count(n) != 1 or n in masked for n in used):
        return None

    def column(name: str) -> list:
        index = names.index(name)
        return [row[index] for row in result.rows]

    x = column(spec["x"])
    if spec["type"] == "histogram":
        return {"type": "histogram", "x": spec["x"]} if _numeric(x) else None
    y = column(spec["y"])
    if not _numeric(y):
        return None

    kind = spec["type"]
    if kind == "line" and (len(x) < 2 or not _ordered(x)):
        kind = "bar"
    elif kind == "scatter" and not _numeric(x):
        kind = "bar"
    elif kind == "pie":
        amounts = [v for v in y if v is not None]
        fits = 2 <= len(x) <= MAX_PIE_SLICES and len({str(v) for v in x}) == len(x)
        if not fits or len(amounts) < len(y) or min(amounts) < 0 or sum(amounts) <= 0:
            kind = "bar"
    out = {"type": kind, "x": spec["x"], "y": spec["y"]}
    series = spec.get("series")
    if (
        series is not None
        and kind != "pie"
        and series not in used
        and series not in masked
        and names.count(series) == 1
        and len({str(v) for v in column(series)}) <= MAX_SERIES
    ):
        out["series"] = series
    return out
