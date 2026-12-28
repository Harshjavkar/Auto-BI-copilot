"""Charts for the PDF, as plain SVG text. No JavaScript and no outside resources.

Every string taken from data goes through :func:`_esc` (G43).
"""

from __future__ import annotations

import math
from datetime import datetime
from html import escape
from typing import Any, Optional

WIDTH, LEFT, RIGHT, TOP = 660, 64, 20, 14
MAX_BARS = 25
COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, GRID, AXIS = "#666666", "#e7e7e7", "#c2c2c2"


def _esc(value: Any, limit: int = 28) -> str:
    text = "(empty)" if value is None or value == "" else " ".join(str(value).split())
    return escape(text if len(text) <= limit else text[: limit - 1] + "…")


def format_number(value: float) -> str:
    if float(value).is_integer() and abs(value) < 1e15:
        return f"{int(value):,}"
    return f"{value:,.4g}" if abs(value) < 1 else f"{value:,.2f}"


def _num(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _ticks(low: float, high: float, count: int = 5) -> list[float]:
    if high <= low:
        high = low + (abs(low) or 1)
    raw = (high - low) / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    first = math.floor(low / step)
    last = math.ceil(high / step)
    return [round(i * step, 12) for i in range(first, last + 1)]


def _text(x: float, y: float, body: str, anchor: str = "middle", extra: str = "") -> str:
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" font-size="11" '
        f'fill="{INK}"{extra}>{body}</text>'
    )


def _line(x1: float, y1: float, x2: float, y2: float, color: str) -> str:
    return (
        f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
        f'stroke="{color}" stroke-width="1"/>'
    )


def _legend(names: list[str], y: float) -> list[str]:
    out, x = [], float(LEFT)
    for i, name in enumerate(names):
        label = _esc(name, 18)
        out.append(
            f'<rect x="{x:.1f}" y="{y - 9:.1f}" width="10" height="10" rx="2" fill="{COLORS[i]}"/>'
        )
        out.append(_text(x + 14, y, label, "start"))
        x += 32 + 6.5 * min(18, len(str(name)))
    return out


def _svg(parts: list[str], height: float, title: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height:.0f}" '
        f'role="img" aria-label="{_esc(title, 200)}">{"".join(parts)}</svg>'
    )


def render_chart(
    spec: Optional[dict[str, str]], columns: list[str], rows: list[list[Any]]
) -> Optional[str]:
    """SVG for a checked chart_spec, or None when there is nothing to draw."""
    if not spec or spec.get("type") == "table" or spec.get("x") not in columns or not rows:
        return None
    xi = columns.index(spec["x"])
    if spec["type"] == "histogram":
        return _histogram(spec["x"], [_num(r[xi]) for r in rows])
    if spec.get("y") not in columns:
        return None
    yi = columns.index(spec["y"])
    si = columns.index(spec["series"]) if spec.get("series") in columns else None
    points = [(r[xi], _num(r[yi]), None if si is None else str(r[si])) for r in rows]
    if not any(y is not None for _, y, _ in points):
        return None
    title = f"{spec['type']} chart of {spec['y']} by {spec['x']}"
    if spec["type"] == "pie":
        return _pie(points, title)
    if spec["type"] == "bar":
        return _bars(points, spec["y"], title)
    return _xy(points, spec, title)


def _groups(points: list) -> list[str]:
    return list(dict.fromkeys(s for _, _, s in points if s is not None))[: len(COLORS)]


def _bars(points: list, y_name: str, title: str) -> str:
    groups = _groups(points)
    labels: list[Any] = []
    bars: list[tuple[int, int, float]] = []
    place: dict[str, int] = {}
    for i, (x, y, s) in enumerate(points):
        key = f"{x!r}" if groups else str(i)
        if key not in place:
            place[key] = len(labels)
            labels.append(x)
        if y is not None and (s is None or s in groups):
            bars.append((place[key], groups.index(s) if s is not None else 0, y))
    shown = min(len(labels), MAX_BARS)
    bars = [b for b in bars if b[0] < shown]
    if not bars:
        return ""
    left, each = 170, max(1, len(groups))
    band = max(22, 11 * each + 8)
    bottom = TOP + band * shown
    ticks = _ticks(min(0.0, *(b[2] for b in bars)), max(0.0, *(b[2] for b in bars)))
    span = ticks[-1] - ticks[0]

    def at(v: float) -> float:
        return left + (v - ticks[0]) / span * (WIDTH - left - 70)

    parts = []
    for t in ticks:
        parts.append(_line(at(t), TOP, at(t), bottom, AXIS if t == 0 else GRID))
        parts.append(_text(at(t), bottom + 15, format_number(t)))
    size = (band - 8) / each
    for row, group, value in bars:
        y = TOP + row * band + 4 + group * size
        x0, x1 = sorted((at(0), at(value)))
        parts.append(
            f'<rect x="{x0:.1f}" y="{y:.1f}" width="{max(0.5, x1 - x0):.1f}" '
            f'height="{size - (2 if each > 1 else 0):.1f}" rx="2" fill="{COLORS[group]}"/>'
        )
        if each == 1:
            parts.append(_text(x1 + 5, y + size / 2 + 4, format_number(value), "start"))
    for i in range(shown):
        parts.append(_text(left - 8, TOP + i * band + band / 2 + 4, _esc(labels[i]), "end"))
    parts.append(_text((left + WIDTH - 70) / 2, bottom + 32, _esc(y_name, 60)))
    height = bottom + 40
    if groups:
        parts += _legend(groups, height + 10)
        height += 20
    if len(labels) > shown:
        parts.append(_text(left, height + 10, f"First {shown} of {len(labels)} shown.", "start"))
        height += 20
    return _svg(parts, height, title)


def _moment(value: Any) -> Optional[float]:
    """An ISO date, month or timestamp as seconds."""
    if not isinstance(value, str) or len(value) < 7:
        return None
    try:
        parsed = datetime.fromisoformat(value if len(value) > 7 else value + "-01")
    except ValueError:
        return None
    return (parsed.replace(tzinfo=None) - datetime(1970, 1, 1)).total_seconds()


def _xy(points: list, spec: dict[str, str], title: str) -> str:
    groups = _groups(points)
    points = [p for p in points if p[0] is not None and p[1] is not None]
    if not points:
        return ""
    numeric = all(_num(p[0]) is not None for p in points)
    dated = not numeric and all(_moment(p[0]) is not None for p in points)
    names = sorted({str(p[0]) for p in points})

    def position(x: Any) -> float:
        value = _num(x) if numeric else _moment(x) if dated else float(names.index(str(x)))
        return value if value is not None else 0.0

    marks = sorted(((position(x), y, s, x) for x, y, s in points), key=lambda m: m[0])
    height, bottom = 300, 240
    y_ticks = _ticks(min(m[1] for m in marks), max(m[1] for m in marks))
    if numeric:
        x_ticks = [(t, format_number(t)) for t in _ticks(marks[0][0], marks[-1][0])]
    else:
        unique = list(dict.fromkeys((m[0], str(m[3])[:10]) for m in marks))
        x_ticks = unique[:: max(1, math.ceil(len(unique) / 7))]
    x_low = min(x_ticks[0][0], marks[0][0])
    x_high = max(x_ticks[-1][0], marks[-1][0])

    def px(v: float) -> float:
        room = WIDTH - LEFT - RIGHT - 20
        return LEFT + 10 + (room / 2 if x_high == x_low else (v - x_low) / (x_high - x_low) * room)

    def py(v: float) -> float:
        return bottom - (v - y_ticks[0]) / (y_ticks[-1] - y_ticks[0]) * (bottom - TOP)

    parts = []
    for t in y_ticks:
        parts.append(_line(LEFT, py(t), WIDTH - RIGHT, py(t), GRID))
        parts.append(_text(LEFT - 6, py(t) + 4, format_number(t), "end"))
    for t, label in x_ticks:
        parts.append(_text(px(t), bottom + 16, _esc(label, 12)))
    line = spec["type"] == "line"
    for i, group in enumerate(groups or [None]):
        mine = [m for m in marks if group is None or m[2] == group]
        if line and len(mine) > 1:
            path = " ".join(f"{px(m[0]):.1f},{py(m[1]):.1f}" for m in mine)
            parts.append(
                f'<polyline points="{path}" fill="none" stroke="{COLORS[i]}" stroke-width="2" '
                'stroke-linejoin="round"/>'
            )
        if not line or len(mine) <= 60:
            parts += [
                f'<circle cx="{px(m[0]):.1f}" cy="{py(m[1]):.1f}" r="{3 if line else 3.5}" '
                f'fill="{COLORS[i]}" stroke="#ffffff" stroke-width="{0 if line else 1}"/>'
                for m in mine
            ]
    parts.append(_text((LEFT + WIDTH - RIGHT) / 2, bottom + 36, _esc(spec["x"], 60)))
    middle = (TOP + bottom) / 2
    parts.append(
        _text(12, middle, _esc(spec["y"], 36), extra=f' transform="rotate(-90 12 {middle:.1f})"')
    )
    if groups:
        parts += _legend(groups, height)
        height += 12
    return _svg(parts, height, title)


def _histogram(name: str, values: list[Optional[float]]) -> Optional[str]:
    numbers = [v for v in values if v is not None]
    if not numbers:
        return None
    edges = _ticks(min(numbers), max(numbers), 12)
    counts = [0] * (len(edges) - 1)
    for v in numbers:
        index = next((i for i in range(len(counts)) if v < edges[i + 1]), len(counts) - 1)
        counts[index] += 1
    rows = [
        (f"{format_number(edges[i])} to {format_number(edges[i + 1])}", float(c), None)
        for i, c in enumerate(counts)
    ]
    return _bars(rows, f"rows per range of {name}", f"Histogram of {name}")


def _pie(points: list, title: str) -> Optional[str]:
    slices = [(x, y) for x, y, _ in points if y is not None and y > 0][: len(COLORS)]
    total = sum(y for _, y in slices)
    if total <= 0:
        return None
    parts, angle, cx, cy, r = [], -math.pi / 2, 150, 125, 105
    for i, (label, value) in enumerate(slices):
        end = angle + 2 * math.pi * value / total
        if len(slices) == 1:
            parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{COLORS[0]}"/>')
        else:
            large = 1 if end - angle > math.pi else 0
            parts.append(
                f'<path d="M{cx},{cy} L{cx + r * math.cos(angle):.2f},{cy + r * math.sin(angle):.2f}'
                f" A{r},{r} 0 {large} 1 {cx + r * math.cos(end):.2f},{cy + r * math.sin(end):.2f} Z"
                f'" fill="{COLORS[i]}" stroke="#ffffff" stroke-width="2"/>'
            )
        y = 40 + i * 22
        parts.append(
            f'<rect x="300" y="{y - 9}" width="10" height="10" rx="2" fill="{COLORS[i]}"/>'
        )
        share = f"{format_number(value)} ({value / total * 100:.1f}%)"
        parts.append(_text(316, y, f"{_esc(label)}: {share}", "start"))
        angle = end
    return _svg(parts, 250, title)
