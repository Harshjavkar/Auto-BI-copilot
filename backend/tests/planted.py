"""Random tables with planted findings, and what was planted (Phase 5 tests and Phase 7 evaluation).

Effect sizes run from modest to strong, and every table also holds columns with nothing in
them (plain noise, a skewed column, a balanced category, a few missing cells), so both misses
and false alarms can happen.
"""

from __future__ import annotations

import csv
import io
import random

Finding = tuple[str, tuple[str, ...]]  # (kind, columns)


def planted_table(seed: int, rows: int = 600) -> tuple[bytes, set[Finding]]:
    rng = random.Random(seed)
    truth: set[Finding] = set()
    n = rows
    day = [i * 364 // (n - 1) for i in range(n)]
    columns: dict[str, list] = {
        "sold_on": [f"2024-{m:02d}-{d:02d}" for m, d in map(_month_day, day)],
        "plain": [round(rng.gauss(50, 10), 3) for _ in range(n)],
        "skewed": [round(rng.lognormvariate(3, 0.5), 3) for _ in range(n)],
        "colour": [rng.choice(["red", "green", "blue", "grey"]) for _ in range(n)],
        "small_gap": [None if rng.random() < 0.02 else rng.randint(1, 500) for _ in range(n)],
    }

    change = rng.choice([0, 0.15, 0.3, 0.6]) * rng.choice([1, -1])
    columns["pace"] = [
        round(100 * (1 + change * (d / 364 - 0.5)) + rng.gauss(0, 20), 3) for d in day
    ]
    if change:
        truth.add(("trend", ("sold_on", "pace")))

    r = rng.choice([0, 0.6, 0.8, 0.95]) * rng.choice([1, -1])
    base = [rng.gauss(0, 1) for _ in range(n)]
    columns["left"] = [round(200 + 30 * v, 3) for v in base]
    columns["right"] = [
        round(80 + 9 * (r * v + (1 - r * r) ** 0.5 * rng.gauss(0, 1)), 3) for v in base
    ]
    if r:
        truth.add(("correlation", ("left", "right")))

    count = rng.choice([0, 1, 3, 6])
    columns["reading"] = [round(rng.gauss(500, 25), 3) for _ in range(n)]
    for i in rng.sample(range(n), count):
        columns["reading"][i] = round(500 + rng.choice([1, -1]) * rng.uniform(5, 12) * 25, 3)
    if count:
        truth.add(("outliers", ("reading",)))

    share = rng.choice([0, 0.45, 0.7])
    shops = ["alpha", "beta", "gamma", "delta", "omega"]
    weights = [share or 0.2] + [(1 - (share or 0.2)) / 4] * 4
    columns["shop"] = rng.choices(shops, weights, k=n)
    if share:
        truth.add(("top_contributor", ("shop",)))

    gap = rng.choice([0, 0.08, 0.25])
    lost = [rng.random() < gap for _ in range(n)]
    columns["weight"] = [None if m else round(rng.uniform(1, 9), 3) for m in lost]
    columns["height"] = [None if m else round(rng.uniform(1, 9), 3) for m in lost]
    if gap:
        truth |= {("missing", ("weight",)), ("missing", ("height",))}
        truth.add(("missing", ("weight", "height")))

    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(zip(*columns.values(), strict=True))
    return out.getvalue().encode(), truth


def _month_day(day: int) -> tuple[int, int]:
    """Day 0-364 as (month, day), spreading 365 days over the leap year 2024."""
    from datetime import date, timedelta

    d = date(2024, 1, 1) + timedelta(days=day)
    return d.month, d.day


def found_in(insights: list[dict]) -> set[Finding]:
    """Reported insights in the same form. A top contributor is judged by its category only."""
    return {
        (i["kind"], tuple(i["columns"][:1] if i["kind"] == "top_contributor" else i["columns"]))
        for i in insights
    }


def score(pairs: list[tuple[set[Finding], set[Finding]]]) -> dict[str, dict[str, float]]:
    """Per kind and overall: true positives, false positives, misses, precision, recall."""
    kinds = ["trend", "outliers", "correlation", "top_contributor", "missing"]
    out = {}
    for kind in [*kinds, "all"]:
        tp = fp = fn = 0
        for truth, found in pairs:
            t = {x for x in truth if kind in ("all", x[0])}
            f = {x for x in found if kind in ("all", x[0])}
            tp, fp, fn = tp + len(t & f), fp + len(f - t), fn + len(t - f)
        out[kind] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": tp / (tp + fp) if tp + fp else float("nan"),
            "recall": tp / (tp + fn) if tp + fn else float("nan"),
        }
    return out
