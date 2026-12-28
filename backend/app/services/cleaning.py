"""Simple, chosen fixes for CSV datasets (docs/contract/cleaning.md).

Works on the text of the cells, so everything that is not fixed keeps its exact spelling. Never
writes to the source: the caller stores the result as a new dataset (G45).
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter

import duckdb

from ..core.errors import AppError
from ..schemas.cleaning import CleaningColumn, CleaningFix, CleaningPreview, Fix
from . import dataset as dataset_service
from .chat_sessions import ready_dataset_or_404
from .reports import _db

ORDER: tuple[Fix, ...] = ("trim", "case", "numbers", "duplicates")
MAX_SPELLINGS = 100
Rows = list[list[str]]

_NUMBER = re.compile(
    r"([+-]?)([$€£₹]?) ?([+-]?)(\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3}|\d+)(\.\d+)?"
)


def _cannot_clean(why: str) -> AppError:
    return AppError("cannot_clean", why, status_code=422)


def _read(dataset_id: str, settings) -> tuple[str, list[str], list[str], Rows]:
    """(display name, header cells, public column names, rows) of a CSV dataset."""
    with _db() as db:
        row = ready_dataset_or_404(db, dataset_id)
        kind, display_name = row.kind, row.display_name
    if kind != "csv":
        raise _cannot_clean("Only CSV files can be cleaned.")
    path = f"{settings.DATA_DIR}/datasets/{dataset_id}/source.csv"
    table = dataset_service.inspect_csv(path, display_name)["tables"][0]
    names = [c["name"] for c in table["columns"]]
    unreadable = _cannot_clean("This CSV has an unusual format, so it cannot be cleaned here.")
    try:
        with dataset_service.utf8_csv(path) as (sql_path, text), duckdb.connect() as con:
            found = con.execute(
                "SELECT Delimiter, Quote, Escape, SkipRows "
                f"FROM sniff_csv('{sql_path}', header=true, sample_size=-1)"
            ).fetchone()
        delimiter, quote, escape, skipped = found or (",", '"', '"', 0)
        # DuckDB writes "(empty)" for a character that the file does not use.
        quote = quote if quote and len(quote) == 1 and quote != "\0" else '"'
        same = not escape or len(escape) != 1 or escape in ("\0", quote)
        reader = csv.reader(
            io.StringIO(text, newline=""),
            delimiter=delimiter,
            quotechar=quote,
            doublequote=same,
            escapechar=None if same else escape,
        )
        header, *rows = [r for r in reader if r]
    except (duckdb.Error, csv.Error, ValueError, TypeError):
        raise unreadable from None
    # Only go on when this reading gives the table that the rest of the app shows.
    width = len(names)
    if skipped or len(header) != width or any(len(r) != width for r in rows):
        raise unreadable
    if len(rows) != table["row_count"]:
        raise unreadable
    return display_name, header, names, rows


def _trim(rows: Rows) -> list[int]:
    counts = [0] * len(rows[0])
    for row in rows:
        for i, cell in enumerate(row):
            if cell != (stripped := cell.strip()):
                row[i] = stripped
                counts[i] += 1
    return counts


def _unify_case(rows: Rows) -> list[int]:
    counts = [0] * len(rows[0])
    for i in range(len(counts)):
        spellings = Counter(row[i] for row in rows)  # keeps the order of the file
        groups: dict[str, list[str]] = {}
        for value in spellings:
            groups.setdefault(value.lower(), []).append(value)
        if len(groups) > MAX_SPELLINGS or len(groups) == len(spellings):
            continue
        best = {v: max(g, key=lambda s: spellings[s]) for g in groups.values() for v in g}
        for row in rows:
            if best[row[i]] != row[i]:
                row[i] = best[row[i]]
                counts[i] += 1
    return counts


def _as_number(text: str) -> tuple[str, str] | None:
    """(plain number, currency sign), or None when ``text`` is not clearly a number."""
    match = _NUMBER.fullmatch(text.strip())
    if not match:
        return None
    before, sign, after, whole, decimals = match.groups()
    digits = whole.replace(",", "")
    if (before and after) or (len(digits) > 1 and digits.startswith("0")):
        return None
    return (before or after).replace("+", "") + digits + (decimals or ""), sign


def _convert_numbers(rows: Rows) -> list[int]:
    counts = [0] * len(rows[0])
    for i in range(len(counts)):
        numbers: dict[str, str] = {}
        signs = set()
        for value in {row[i] for row in rows if row[i].strip()}:
            number = _as_number(value)
            if number is None:
                numbers = {}
                break
            numbers[value], sign = number
            signs.add(sign)
        # A plain numeric column needs nothing. "$5" next to "€5" is not one quantity.
        if len(signs - {""}) > 1 or not any(re.search(r"[$€£₹,]", v) for v in numbers):
            continue
        for row in rows:
            new = numbers.get(row[i], row[i])
            if new != row[i]:
                row[i] = new
                counts[i] += 1
    return counts


def _apply(rows: Rows, fixes: set[Fix], names: list[str]) -> tuple[Rows, dict[Fix, CleaningFix]]:
    rows = [list(r) for r in rows]
    done: dict[Fix, CleaningFix] = {}
    steps = {"trim": _trim, "case": _unify_case, "numbers": _convert_numbers}
    for fix in ORDER:
        if fix not in fixes:
            continue
        if fix == "duplicates":
            kept = [list(r) for r in dict.fromkeys(map(tuple, rows))]
            done[fix] = CleaningFix(fix=fix, count=len(rows) - len(kept))
            rows = kept
            continue
        counts = steps[fix](rows) if rows else [0] * len(names)
        columns = [CleaningColumn(name=n, count=c) for n, c in zip(names, counts, strict=True) if c]
        done[fix] = CleaningFix(fix=fix, count=sum(counts), columns=columns)
    return rows, done


def preview(dataset_id: str, fixes: list[Fix], settings) -> CleaningPreview:
    _, _, names, rows = _read(dataset_id, settings)
    chosen: set[Fix] = set(fixes)
    cleaned, counts = _apply(rows, chosen, names)
    for fix in ORDER:
        if fix not in chosen:
            counts[fix] = _apply(rows, {*chosen, fix}, names)[1][fix]
    return CleaningPreview(
        rows=len(rows), rows_after=len(cleaned), fixes=[counts[f] for f in ORDER]
    )


def clean(dataset_id: str, fixes: list[Fix], settings) -> tuple[str, bytes]:
    """(file name, content) of the cleaned CSV. The source is only read."""
    display_name, header, names, rows = _read(dataset_id, settings)
    cleaned, counts = _apply(rows, set(fixes), names)
    if not any(c.count for c in counts.values()):
        raise AppError("nothing_to_clean", "These fixes change nothing.", status_code=422)
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(cleaned)
    stem = display_name.rsplit(".", 1)[0].removesuffix(" (cleaned)")
    return f"{stem} (cleaned).csv", out.getvalue().encode("utf-8")
