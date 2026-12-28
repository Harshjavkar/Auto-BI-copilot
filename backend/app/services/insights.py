"""Auto-insights computed by fixed code (docs/contract/phase5.md). No model is used here.

Every table is read once, read-only, through the locked-down executor connection: only
columns the profile checked and found free of PII (G37), at most ``INSIGHTS_MAX_ROWS``
evenly spaced rows, within one time limit per dataset (G38).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import combinations
from statistics import NormalDist
from typing import Any, Optional

import duckdb
import numpy as np
import pandas as pd

from ..core.config import get_settings
from ..core.errors import NotFoundError
from ..schemas.insights import Insight, InsightColumn, InsightData, InsightReport
from ..schemas.profile import ColumnProfile, PiiHint, QualityIssueCode, SemanticType, TableProfile
from .profiler import Profiler, quote_ident, scrub_text
from .sql_executor import DatasetSource, connect, load_dataset

INSIGHTS_VERSION = 1
MAX_TABLES = 10
MAX_INSIGHTS = 20
MAX_NUMERIC = 12  # columns compared pairwise
SMALL_SAMPLE = 30

MIN_PERIODS, MAX_PERIODS = 6, 60
TREND_P, TREND_R2, TREND_CHANGE = 0.01, 0.5, 0.10
OUTLIER_MIN_ROWS, OUTLIER_MAX_SHARE, OUTLIER_P = 20, 0.05, 0.01
CORR_MIN_ROWS, CORR_MIN_R, CORR_P = 20, 0.5, 0.01
TOP_MIN_LIFT, TOP_MIN_SHARE = 1.5, 0.25
MISSING_MIN_SHARE, MISSING_OVERLAP = 0.05, 0.8

_PERIODS = (("day", "D"), ("week", "W"), ("month", "M"), ("quarter", "Q"), ("year", "Y"))
_NUMBERS = {SemanticType.INTEGER, SemanticType.FLOAT}
_DATES = {SemanticType.DATE, SemanticType.DATETIME}


class _OutOfTime(Exception):
    pass


@dataclass
class _Table:
    name: str
    rows: int  # rows in the table
    frame: Any  # pandas DataFrame (untyped: pandas has no usable stubs): analysed rows, only eligible columns
    numbers: list[str] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # caveats that apply to every insight


# --------------------------------------------------------------------------- entry point


def get_insights(dataset_id: str, settings=None) -> InsightReport:
    """The dataset's insights with template text. Cached: the source file never changes."""
    settings = settings or get_settings()
    ds = load_dataset(dataset_id, settings)
    path = os.path.join(os.path.dirname(ds.path), "insights.json")
    key = [
        INSIGHTS_VERSION,
        settings.INSIGHTS_MAX_ROWS,
        settings.INSIGHTS_MAX_COLUMNS,
        os.stat(ds.path).st_mtime,
    ]
    try:
        with open(path, encoding="utf-8") as f:
            cached = json.load(f)
        if cached["key"] == key:
            return InsightReport.model_validate(cached["report"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    report, finished = _compute(ds, settings)
    if finished:
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"key": key, "report": report.model_dump(mode="json")}, f)
            os.replace(tmp, path)
        except FileNotFoundError:
            raise NotFoundError("Dataset not found") from None
    return report


def _compute(ds: DatasetSource, settings) -> tuple[InsightReport, bool]:
    deadline = time.monotonic() + float(settings.INSIGHTS_TIMEOUT_SECONDS)

    def check() -> None:
        if time.monotonic() > deadline:
            raise _OutOfTime

    profiles = {t.name: t for t in Profiler(ds.id, settings).profile().tables}
    limits: list[str] = []
    found: list[tuple[float, Insight]] = []
    finished = True
    if len(ds.tables) > MAX_TABLES:
        limits.append(f"Only the first {MAX_TABLES} of {len(ds.tables)} tables were checked.")
    con = connect(ds, memory_limit_mb=int(settings.QUERY_MEMORY_LIMIT_MB))
    try:
        for table in ds.tables[:MAX_TABLES]:
            name = table["name"]
            profile = profiles.get(name)
            if profile is None:
                limits.append(f"Table {name} was skipped because it has no profile.")
                continue
            try:
                check()
                data = _load(con, ds, table, profile, settings, deadline, limits)
                if data is not None:
                    for finder in (_trends, _outliers, _correlations, _top_contributors, _missing):
                        found.extend(finder(data, check))
            except _OutOfTime:
                finished = False
                limits.append(f"Time ran out while checking table {name}. Results are partial.")
                break
    finally:
        con.close()
    found.sort(key=lambda item: (-item[0], item[1].id))
    report = InsightReport(
        dataset_id=ds.id,
        generated_at=datetime.now(UTC).replace(tzinfo=None, microsecond=0).isoformat() + "Z",
        limits=limits,
        insights=[insight for _, insight in found[:MAX_INSIGHTS]],
    )
    return report, finished


# --------------------------------------------------------------------------- reading


def _has_issue(column: ColumnProfile, code: QualityIssueCode) -> bool:
    return any(issue.code == code for issue in column.issues)


def _load(
    con, ds: DatasetSource, table: dict, profile: TableProfile, settings, deadline, limits
) -> Optional[_Table]:
    name, total = table["name"], int(table["row_count"])
    # Matched by position: the profile keeps stored names, the table has cleaned ones.
    # G37: a column without a profile, or with any PII hint, is never read.
    eligible = [
        (col["name"], prof)
        for col, prof in zip(table["columns"], profile.columns, strict=False)
        if prof.pii_hint == PiiHint.NONE
    ]
    cap = int(settings.INSIGHTS_MAX_COLUMNS)
    if len(eligible) > cap:
        limits.append(f"Only the first {cap} usable columns of table {name} were checked.")
        eligible = eligible[:cap]
    if not eligible or total == 0:
        return None

    names = [quote_ident(c) for c, _ in eligible]
    step = max(1, math.ceil(total / int(settings.INSIGHTS_MAX_ROWS)))
    sql = f"SELECT {', '.join(names)} FROM {quote_ident(name)}"
    if step > 1:
        sql = (
            f"SELECT {', '.join(names)} FROM (SELECT {', '.join(names)}, "
            f"ROW_NUMBER() OVER () AS autobi_row FROM {quote_ident(name)}) "
            f"WHERE autobi_row % {step} = 1"
        )
    rows = _fetch(con, ds.kind, sql, deadline)
    frame: Any = pd.DataFrame(rows, columns=pd.Index([c for c, _ in eligible]), dtype=object)
    frame = frame.where(frame.notna() & (frame != ""), None)

    out = _Table(name=name, rows=total, frame=frame)
    for column, prof in eligible:
        if prof.semantic_type in _NUMBERS or _has_issue(prof, QualityIssueCode.NUMERIC_AS_TEXT):
            values: Any = pd.to_numeric(frame[column], errors="coerce")
            values = values.astype(float)
            frame[column] = values.where(np.isfinite(values))
            if not Profiler._looks_like_identifier(column):  # adding up ids means nothing
                out.numbers.append(column)
        elif prof.semantic_type in _DATES or _has_issue(prof, QualityIssueCode.DATE_AS_TEXT):
            frame[column] = _to_dates(frame[column])
            out.dates.append(column)
        elif prof.semantic_type not in (SemanticType.IDENTIFIER, SemanticType.CONSTANT) and (
            2 <= prof.distinct_count <= 50
        ):
            out.categories.append(column)
    if step > 1:
        out.notes.append(f"Based on {len(frame)} evenly spaced rows out of {total}.")
    duplicates = profile.duplicate_rows.count
    if duplicates:
        out.notes.append(f"The table has {duplicates} duplicate rows, which are counted here.")
    return out


def _fetch(con, kind: str, sql: str, deadline: float) -> list:
    left = deadline - time.monotonic()
    if left <= 0:
        raise _OutOfTime
    if kind == "sqlite":
        con.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        try:
            return con.execute(sql).fetchall()
        except Exception:
            if time.monotonic() > deadline:
                raise _OutOfTime from None
            raise
        finally:
            con.set_progress_handler(None, 0)
    timer = threading.Timer(left, con.interrupt)
    timer.daemon = True
    timer.start()
    try:
        return con.execute(sql).fetchall()
    except duckdb.InterruptException:
        raise _OutOfTime from None
    finally:
        timer.cancel()


def _to_dates(values: Any) -> Any:
    text = values.map(lambda v: None if v is None else str(v))
    dates: Any = pd.to_datetime(text, errors="coerce", format="ISO8601", utc=True)
    if dates.notna().sum() < text.notna().sum() / 2:
        dates = pd.to_datetime(text, errors="coerce", format="mixed", utc=True)
    return dates.dt.tz_localize(None)


# --------------------------------------------------------------------------- helpers

Check = Callable[[], None]
Found = list[tuple[float, Insight]]


def number(value: float) -> float:
    """Rounded for people: 4 significant digits, whole numbers from 1000 up."""
    value = float(value)
    if value == 0 or not math.isfinite(value):
        return 0.0
    if abs(value) >= 1000:
        return float(round(value))
    return float(f"{value:.4g}")


def show(value: float) -> str:
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,}"


def _label(value: Any) -> str:
    text = scrub_text(str(value)).strip() or "(blank)"
    return text if len(text) <= 60 else text[:59] + "…"


def _insight(
    data: _Table,
    kind: Any,
    columns: list[str],
    *,
    rows: int,
    title: str,
    text: str,
    stats: dict[str, float],
    names: list[tuple[str, str]],
    values: list[list[Any]],
    chart: Optional[dict[str, str]] = None,
    direction: Any = None,
    caveats: Optional[list[str]] = None,
) -> Insight:
    key = json.dumps([kind, data.name, *columns])
    notes = list(caveats or [])
    if rows < SMALL_SAMPLE:
        notes.insert(0, f"Small sample: only {rows} rows. Treat this as a hint, not a finding.")
    return Insight(
        id=hashlib.sha256(key.encode()).hexdigest()[:12],
        kind=kind,
        table=data.name,
        columns=columns,
        title=title,
        text=text,
        stats={**stats, "rows": float(rows)},
        direction=direction,
        data=InsightData(columns=[InsightColumn(name=n, type=t) for n, t in names], rows=values),
        chart_spec=chart,
        caveats=notes + data.notes,
    )


def _skew(values: np.ndarray) -> float:
    spread = float(values.std())
    return float((((values - values.mean()) / spread) ** 3).mean()) if spread else 0.0


def _two_sided_p(z: float) -> float:
    return math.erfc(abs(z) / math.sqrt(2))


def mann_kendall_p(values: np.ndarray) -> float:
    """Two-sided p-value of the Mann-Kendall trend test, with tie correction."""
    n = len(values)
    s = sum(float(np.sign(values[i + 1 :] - values[i]).sum()) for i in range(n - 1))
    _, ties = np.unique(values, return_counts=True)
    var = (n * (n - 1) * (2 * n + 5) - float((ties * (ties - 1) * (2 * ties + 5)).sum())) / 18
    if var <= 0 or s == 0:
        return 1.0
    return _two_sided_p((s - math.copysign(1, s)) / math.sqrt(var))


# --------------------------------------------------------------------------- finders


def _trends(data: _Table, check: Check) -> Found:
    out: Found = []
    for date in data.dates[:2]:
        for column in data.numbers[:MAX_NUMERIC]:
            check()
            pair = data.frame[[date, column]].dropna()
            means: Any = None
            period = ""
            for period_name, code in _PERIODS:  # finest period with a readable number of points
                grouped = pair.groupby(pair[date].dt.to_period(code))[column].mean()
                if len(grouped) <= MAX_PERIODS:
                    means, period = grouped, period_name
                    break
            if means is None or len(means) < MIN_PERIODS:
                continue
            first = means.index[0]
            x = np.array([(p - first).n for p in means.index], dtype=float)
            y = means.to_numpy(dtype=float)
            spread = float(((y - y.mean()) ** 2).sum())
            if spread == 0 or y.mean() == 0:
                continue
            slope, start = np.polyfit(x, y, 1)
            r2 = 1 - float(((y - (slope * x + start)) ** 2).sum()) / spread
            end = slope * x[-1] + start
            if r2 < TREND_R2 or abs(end - start) < TREND_CHANGE * abs(y.mean()):
                continue
            if mann_kendall_p(y) >= TREND_P:
                continue
            up = slope > 0
            a, b = number(start), number(end)
            labels = [_period_label(p, period) for p in means.index]
            stats = {"start": a, "end": b, "periods": float(len(y)), "r_squared": number(r2)}
            text = (
                f"A straight line through the average {column} per {period} "
                f"{'rises' if up else 'falls'} from about {show(a)} ({labels[0]}) "
                f"to about {show(b)} ({labels[-1]})"
            )
            if start * end > 0:
                stats["change_pct"] = number(abs(end - start) / abs(start) * 100)
                text += f", a change of {show(stats['change_pct'])}%"
            measure = f"average {column}"
            out.append(
                (
                    r2,
                    _insight(
                        data,
                        "trend",
                        [date, column],
                        rows=len(pair),
                        title=f"{column} goes {'up' if up else 'down'} over time",
                        text=text + ".",
                        stats=stats,
                        direction="up" if up else "down",
                        names=[(period, "VARCHAR"), (measure, "DOUBLE")],
                        values=[[lb, number(v)] for lb, v in zip(labels, y, strict=True)],
                        chart={"type": "line", "x": period, "y": measure},
                        caveats=["A past trend may not continue, and time may not be its cause."],
                    ),
                )
            )
    return out


def _period_label(period: Any, name: str) -> str:
    if name == "month":
        return f"{period.year}-{period.month:02d}"
    if name == "quarter":
        return f"{period.year}-Q{period.quarter}"
    if name == "year":
        return str(period.year)
    return period.start_time.date().isoformat()


def _outliers(data: _Table, check: Check) -> Found:
    out: Found = []
    for column in data.numbers:
        check()
        values = data.frame[column].dropna().to_numpy(dtype=float)
        n = len(values)
        if n < OUTLIER_MIN_ROWS:
            continue
        # Amounts are often skewed, with a natural long tail: judge those on a log scale.
        logs = bool(values.min() > 0) and _skew(values) > 1
        scaled = np.log(values) if logs else values
        q1, middle, q3 = (float(v) for v in np.percentile(scaled, [25, 50, 75]))
        iqr = q3 - q1
        if iqr == 0:
            continue
        # Robust z-score (spread from the IQR, so outliers cannot hide themselves). The limit
        # grows with the sample: among many ordinary values some always pass 3.
        z = np.abs(scaled - middle) / (iqr / 1.349)
        limit = NormalDist().inv_cdf(1 - OUTLIER_P / (2 * n))
        low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        flagged = values[((scaled < low) | (scaled > high)) & (z > limit)]
        if len(flagged) == 0 or len(flagged) / n > OUTLIER_MAX_SHARE:
            continue
        median = float(np.median(values))
        strength = float(z.max()) / limit
        if logs:
            low, high = math.exp(low), math.exp(high)
        extreme = flagged[np.argsort(-np.abs(flagged - median), kind="stable")][:10]
        count = len(flagged)
        lo, hi = number(low), number(high)
        out.append(
            (
                0.6 + min(0.35, strength / 10),
                _insight(
                    data,
                    "outliers",
                    [column],
                    rows=n,
                    title=f"{column} has {count} unusual value{'s' if count > 1 else ''}",
                    text=(
                        f"{count} of {show(n)} values of {column} are far outside the usual "
                        f"range of about {show(lo)} to {show(hi)}."
                    ),
                    stats={
                        "count": float(count),
                        "usual_low": lo,
                        "usual_high": hi,
                        "median": number(median),
                    },
                    names=[(column, "DOUBLE"), ("distance from median", "DOUBLE")],
                    values=[[float(v), number(abs(v - median))] for v in extreme],
                    caveats=["Unusual does not mean wrong. Check these rows before removing them."]
                    + (["Judged on a log scale, because the column is skewed."] if logs else []),
                ),
            )
        )
    return out


def _correlations(data: _Table, check: Check) -> Found:
    out: Found = []
    pairs = list(combinations(data.numbers[:MAX_NUMERIC], 2))
    for a, b in pairs:
        check()
        pair = data.frame[[a, b]].dropna()
        n = len(pair)
        if n < CORR_MIN_ROWS:
            continue
        x, y = pair[a].to_numpy(dtype=float), pair[b].to_numpy(dtype=float)
        if x.std() == 0 or y.std() == 0:
            continue
        r = float(np.corrcoef(x, y)[0, 1])
        if not math.isfinite(r) or abs(r) < CORR_MIN_R:
            continue
        fisher = math.atanh(min(abs(r), 0.999999)) * math.sqrt(n - 3)
        if _two_sided_p(fisher) * len(pairs) >= CORR_P:
            continue
        up = r > 0
        caveats = ["Correlation does not prove that one causes the other."]
        if abs(r) > 0.995:
            caveats.append("The match is almost exact, so one may be calculated from the other.")
        keep = pair.iloc[:: max(1, math.ceil(n / 200))]
        out.append(
            (
                abs(r),
                _insight(
                    data,
                    "correlation",
                    [a, b],
                    rows=n,
                    title=f"{a} and {b} move {'together' if up else 'in opposite directions'}",
                    text=(
                        f"Rows with a higher {a} tend to have a {'higher' if up else 'lower'} {b} "
                        f"(correlation {number(r)} over {show(n)} rows)."
                    ),
                    stats={"r": number(r)},
                    direction="up" if up else "down",
                    names=[(a, "DOUBLE"), (b, "DOUBLE")],
                    values=[[float(p), float(q)] for p, q in keep.to_numpy(dtype=float)],
                    chart={"type": "scatter", "x": a, "y": b},
                    caveats=caveats,
                ),
            )
        )
    return out


def _top_contributors(data: _Table, check: Check) -> Found:
    out: Found = []
    for category in data.categories:
        best: Optional[tuple[float, float, str, Any, int]] = None
        for column in data.numbers[:MAX_NUMERIC]:
            check()
            pair = data.frame[[category, column]].dropna()
            if pair.empty or bool((pair[column] < 0).any()):
                continue
            totals = pair.groupby(category)[column].sum().sort_values(ascending=False)
            total = float(totals.sum())
            if len(totals) < 2 or total <= 0:
                continue
            share = float(totals.iloc[0]) / total
            lift = share * len(totals)
            if share >= TOP_MIN_SHARE and lift >= TOP_MIN_LIFT and (best is None or lift > best[0]):
                best = (lift, share, column, totals, len(pair))
        if best is None:
            continue
        _, share, column, totals, n = best
        total = float(totals.sum())
        top = _label(totals.index[0])
        pct, equal = number(share * 100), number(100 / len(totals))
        measure = f"total {column}"
        rows = [[_label(k), number(float(v))] for k, v in totals.head(10).items()]
        if len(totals) > 10:
            rows.append(["(all others)", number(float(totals.iloc[10:].sum()))])
        out.append(
            (
                0.5 + share / 2,
                _insight(
                    data,
                    "top_contributor",
                    [category, column],
                    rows=n,
                    title=f"Most of {column} comes from one value of {category}"
                    if share > 0.5
                    else f"One {category} stands out in {column}",
                    text=(
                        f"{top} accounts for {show(pct)}% of total {column}. With "
                        f"{len(totals)} values of {category}, an equal share would be "
                        f"{show(equal)}%."
                    ),
                    stats={
                        "share_pct": pct,
                        "equal_share_pct": equal,
                        "categories": float(len(totals)),
                        "total": number(total),
                    },
                    names=[(category, "VARCHAR"), (measure, "DOUBLE")],
                    values=rows,
                    chart={"type": "bar", "x": category, "y": measure},
                    caveats=["Spellings that differ, such as upper and lower case, count apart."],
                ),
            )
        )
    return out


def _missing(data: _Table, check: Check) -> Found:
    out: Found = []
    n = len(data.frame)
    gaps = {c: data.frame[c].isna().to_numpy() for c in data.frame.columns}
    counts = {c: int(mask.sum()) for c, mask in gaps.items()}
    for column, count in counts.items():
        check()
        share = count / n
        if share < MISSING_MIN_SHARE:
            continue
        pct = number(share * 100)
        out.append(
            (
                0.3 + 0.4 * share,
                _insight(
                    data,
                    "missing",
                    [column],
                    rows=n,
                    title=f"{column} is often missing",
                    text=f"{show(count)} of {show(n)} rows ({show(pct)}%) have no {column}.",
                    stats={"missing": float(count), "missing_pct": pct},
                    names=[(column, "VARCHAR"), ("rows", "BIGINT")],
                    values=[["missing", count], ["present", n - count]],
                    chart={"type": "bar", "x": column, "y": "rows"},
                    caveats=["Totals and averages of this column leave these rows out."],
                ),
            )
        )
    partial = [c for c, k in counts.items() if 5 <= k < n]
    for a, b in combinations(partial, 2):
        check()
        both, either = int((gaps[a] & gaps[b]).sum()), int((gaps[a] | gaps[b]).sum())
        if both < 5 or both / either < MISSING_OVERLAP:
            continue
        pct = number(both / either * 100)
        out.append(
            (
                0.6,
                _insight(
                    data,
                    "missing",
                    [a, b],
                    rows=n,
                    title=f"{a} and {b} are missing in the same rows",
                    text=(
                        f"{show(both)} rows have neither {a} nor {b}. That is {show(pct)}% of the "
                        "rows where at least one of them is missing."
                    ),
                    stats={"missing_both": float(both), "overlap_pct": pct},
                    names=[("missing", "VARCHAR"), ("rows", "BIGINT")],
                    values=[
                        ["both", both],
                        [f"only {a}", counts[a] - both],
                        [f"only {b}", counts[b] - both],
                    ],
                    chart={"type": "bar", "x": "missing", "y": "rows"},
                    caveats=["Gaps that occur together often have one common cause."],
                ),
            )
        )
    return out
