"""When is a query result correct? Fixed before any model was measured.

strict: the same rows and the same number of columns. Column names and column order do not matter.
        Row order matters only when the question asks for an order.
contained: as strict, but extra columns are allowed.
Numbers match within 0.0051 or one part in a million, so rounding to two decimals is accepted.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from itertools import permutations
from typing import Any

MAX_COLUMNS = 7  # more columns than this are not searched for a match


def _plain(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (dt.datetime, dt.date)):
        text = value.isoformat()
        return text.removesuffix("T00:00:00")
    if isinstance(value, str):
        return value.strip().removesuffix("T00:00:00").removesuffix(" 00:00:00")
    if hasattr(value, "item"):  # numpy
        return _plain(value.item())
    return value


def same(a: Any, b: Any) -> bool:
    a, b = _plain(a), _plain(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= max(0.0051, 1e-6 * max(abs(a), abs(b)))
    return a == b


def _rows_match(gold: list[list], got: list[list], ordered: bool) -> bool:
    if ordered:
        return all(all(map(same, g, r)) for g, r in zip(gold, got, strict=True))
    left = list(got)
    for g in gold:
        hit = next((i for i, r in enumerate(left) if all(map(same, g, r))), None)
        if hit is None:
            return False
        left.pop(hit)
    return True


def compare(gold: list[list], got: list[list], ordered: bool) -> dict[str, bool]:
    if len(gold) != len(got) or not gold:
        equal = not gold and not got
        return {"strict": equal, "contained": equal}
    width, wide = len(gold[0]), len(got[0])
    if wide < width or wide > MAX_COLUMNS:
        return {"strict": False, "contained": False}
    found = any(
        _rows_match(gold, [[row[i] for i in order] for row in got], ordered)
        for order in permutations(range(wide), width)
    )
    return {"strict": found and wide == width, "contained": found}
