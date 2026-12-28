"""Checks on model output: number honesty (G29), chart_spec, and safe retry feedback."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from typing import Any, Optional

# A number not glued to an identifier (col_2, Q3) or another number. Thousands
# separators are allowed ("1,234.5").
_NUMBER_RE = re.compile(r"(?<![A-Za-z_\d.])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")

CHART_TYPES = frozenset({"bar", "line", "scatter", "histogram", "pie", "table"})

_SINGLE_QUOTED_RE = re.compile(r"'(?:[^']|'')*'")
_QUOTED_NUMBER_RE = re.compile(r'"\s*[+-]?\d[\d.,:/\s-]*"')
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_FEEDBACK_MAX = 500


def _numbers(text: str) -> list[tuple[float, int]]:
    """(value, decimal places) for every number in ``text``."""
    out = []
    for token in _NUMBER_RE.findall(text or ""):
        plain = token.replace(",", "")
        decimals = len(plain.split(".", 1)[1]) if "." in plain else 0
        out.append((float(plain), decimals))
    return out


def _source_values(question: str, sql_texts: Iterable[str], rows: Sequence[Sequence[Any]]):
    values: list[float] = [v for v, _ in _numbers(question)]
    for sql in sql_texts:
        values.extend(v for v, _ in _numbers(sql or ""))
    for row in rows:
        for cell in row:
            if isinstance(cell, bool) or cell is None:
                continue
            if isinstance(cell, (int, float)):
                if math.isfinite(cell):
                    values.append(abs(float(cell)))
            else:
                values.extend(v for v, _ in _numbers(str(cell)))
    return values


def check_number_honesty(
    explanation: Optional[str],
    question: str,
    sql_texts: Iterable[str],
    rows: Sequence[Sequence[Any]],
) -> bool:
    """True when every number in ``explanation`` appears in the question, SQL or result.

    A result value matches when it rounds to the number as written (1234.567 -> "1,234.57").
    """
    if not explanation:
        return True
    claimed = _numbers(explanation)
    if not claimed:
        return True
    sources = _source_values(question, sql_texts, rows)
    for value, decimals in claimed:
        if not any(abs(round(s, decimals) - value) < 1e-9 for s in sources):
            return False
    return True


def validate_chart_spec(spec: Any, columns: Sequence[str]) -> Optional[dict]:
    """Return a clean chart_spec, or None if it is malformed or names a missing column."""
    if not isinstance(spec, dict):
        return None
    chart_type = spec.get("type")
    if chart_type not in CHART_TYPES:
        return None
    out: dict[str, str] = {"type": chart_type}
    names = set(columns)
    for key in ("x", "y", "series"):
        value = spec.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or value not in names:
            return None
        out[key] = value
    needed = {"table": set(), "histogram": {"x"}}.get(chart_type, {"x", "y"})
    if not needed <= set(out):
        return None
    return out


def sanitize_feedback(message: str) -> str:
    """Strip quoted literals, quoted numbers and emails from an error message.

    Applied to guard/executor messages before they are fed back to the model or shown,
    on top of Agent A's guarantee that those messages hold no cell values.
    """
    text = _SINGLE_QUOTED_RE.sub("'?'", str(message))
    text = _QUOTED_NUMBER_RE.sub('"?"', text)
    text = _EMAIL_RE.sub("?", text)
    if len(text) > _FEEDBACK_MAX:
        text = text[: _FEEDBACK_MAX - 1] + "…"
    return text
