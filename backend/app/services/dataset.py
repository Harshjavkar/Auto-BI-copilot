"""Dataset schema inspection for CSV and SQLite files.

CSV is inspected through DuckDB's ``read_csv_auto``. SQLite is opened strictly
read-only (``file:...?mode=ro``, ``uri=True``) via the standard sqlite3 module;
no user-supplied SQL is ever executed.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Optional

import duckdb

from ..core.errors import UploadError
from .storage import sanitize_sql_identifier


def _unique_columns(raw_names: list[str]) -> list[tuple[str, Optional[str]]]:
    """Rename duplicate/empty column names to safe unique identifiers.

    Returns a list of ``(safe_name, original_name)`` pairs where
    ``original_name`` is None when the safe name equals the original.
    """
    result: list[tuple[str, Optional[str]]] = []
    seen: dict[str, int] = {}
    for raw in raw_names:
        original = raw
        safe = _safe_column_name(raw)
        if safe in seen:
            seen[safe] += 1
            safe = f"{safe}_{seen[safe]}"
        else:
            seen[safe] = 0
        result.append((safe, None if safe == original else original))
    return result


def _safe_column_name(raw: str) -> str:
    safe = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in raw)
    safe = safe.strip("_")
    if not safe or safe[0].isdigit():
        safe = "col_" + safe
    return safe or "col"


def _original_header(text: str) -> list[str]:
    """Parse the first CSV record to obtain the raw (untrusted) header names."""
    import csv
    import io

    try:
        # newline=None also accepts the bare CR line endings of old Mac files.
        return next(csv.reader(io.StringIO(text, newline=None)), [])
    except csv.Error:
        return []


@contextmanager
def utf8_csv(path: str) -> Iterator[tuple[str, str]]:
    """Yield ``(sql_path, text)`` for a temporary UTF-8 copy of a CSV file.

    DuckDB only reads UTF-8, so inspection, profiling and preview must all go
    through this to handle BOM / latin-1 uploads the same way.
    """
    with open(path, "rb") as f:
        text = _decode_text(f.read())
    # newline="" preserves the source line endings; on Windows the default
    # translation would turn CRLF into CRCRLF and break CSV parsing.
    # The write is inside the try: on a full disk no part of the user's data may stay behind.
    tmp = tempfile.NamedTemporaryFile(
        "w", suffix=".csv", delete=False, encoding="utf-8", newline=""
    )
    try:
        with tmp:
            tmp.write(text)
        yield _duckdb_path(tmp.name), text
    finally:
        try:
            os.remove(tmp.name)
        except OSError:
            pass


def read_csv_sql(sql_path: str) -> str:
    """The one way CSVs are read, so every endpoint sees the same columns and types.

    ``sample_size=-1`` infers types from the whole file. With the default sample, a
    stray value further down passes upload and then breaks profiling and preview.
    """
    return f"read_csv_auto('{sql_path}', header=true, sample_size=-1)"


# Reading types from a whole 50 MB file takes seconds, and every query needs the table. So the
# first full read of a larger CSV is kept as Parquet next to the source, with the same names,
# types and row order. The source itself never changes; deleting the dataset deletes both.
TYPED_COPY_MIN_BYTES = 1_000_000


def _typed_copy(path: str) -> str:
    st = os.stat(path)  # a changed source gets a new name, so a copy is never stale
    return os.path.join(os.path.dirname(path), f"typed-{st.st_size}-{st.st_mtime_ns}.parquet")


@contextmanager
def csv_source(path: str) -> Iterator[str]:
    """Yield the SQL table expression for a CSV dataset: the typed copy if there is one."""
    copy = _typed_copy(path)
    if os.path.exists(copy):
        yield f"read_parquet('{_duckdb_path(copy)}')"
        return
    with utf8_csv(path) as (sql_path, _text):
        yield read_csv_sql(sql_path)


def save_typed_copy(con: duckdb.DuckDBPyConnection, qtable: str, path: str) -> None:
    """Keep ``qtable``, just loaded from ``path``, for later reads. Best effort."""
    copy = _typed_copy(path)
    if os.path.getsize(path) < TYPED_COPY_MIN_BYTES or os.path.exists(copy):
        return
    temporary = f"{copy}.{uuid.uuid4().hex}.tmp"
    try:
        con.execute(f"COPY {qtable} TO '{_duckdb_path(temporary)}' (FORMAT parquet)")
        describe = "DESCRIBE SELECT * FROM "
        kept = con.execute(f"{describe}read_parquet('{_duckdb_path(temporary)}')").fetchall()
        if [r[:2] for r in kept] == [r[:2] for r in con.execute(describe + qtable).fetchall()]:
            os.replace(temporary, copy)
    except (duckdb.Error, OSError):
        pass  # the CSV still works
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def inspect_csv(path: str, display_name: str) -> dict:
    """Return ``{"tables": [...]}`` for a CSV file."""
    table_name = table_name_from_display(display_name)
    with utf8_csv(path) as (sql_path, text):
        raw_header = _original_header(text)
        con = duckdb.connect(database=":memory:")
        copy = _typed_copy(path)
        if os.path.exists(copy):
            source = f"read_parquet('{_duckdb_path(copy)}')"
        else:
            source = read_csv_sql(sql_path)
        try:
            type_rows = con.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()
            # DuckDB DESCRIBE returns 6 fields per row; take name and type.
            columns = [{"name": str(row[0]), "data_type": str(row[1])} for row in type_rows]
            columns = _apply_column_names(
                columns, raw_header=raw_header or [c["name"] for c in columns]
            )
            count_row = con.execute(f"SELECT count(*) FROM {source}").fetchone()
            row_count = count_row[0] if count_row else 0
        except duckdb.Error as exc:
            # DuckDB's own message can quote cell values and paths; do not pass it on.
            raise UploadError(
                "parse_error", "The file could not be read as a CSV table.", status_code=422
            ) from exc
        finally:
            con.close()

    return {
        "tables": [
            {
                "name": table_name,
                "row_count": int(row_count),
                "columns": columns,
            }
        ]
    }


def _duckdb_path(path: str) -> str:
    """Normalize a Windows path for use inside a DuckDB SQL string literal."""
    return path.replace("\\", "/")


def _decode_text(raw: bytes) -> str:
    if b"\x00" in raw:
        raise UploadError(
            "invalid_content",
            "CSV file contains binary data (NUL bytes).",
            status_code=422,
        )
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def table_name_from_display(display_name: str) -> str:
    """Single source of truth for display-name -> SQL table identifier.

    Used by CSV inspection, profiling, and preview so all endpoints agree.
    """
    stem = display_name.rsplit(".", 1)[0] if "." in display_name else display_name
    name = sanitize_sql_identifier(stem) or "dataset"
    # Hard cap for safety/readability (SQLite/DuckDB handle long names, but keep bounded).
    return name[:128]


def _table_name_from_display(display_name: str) -> str:
    # Back-compat alias; prefer table_name_from_display.
    return table_name_from_display(display_name)


def _apply_column_names(columns, raw_header):
    # Use the true raw header for original_name metadata when available.
    header = list(raw_header or [])
    names = header if len(header) == len(columns) else [c["name"] for c in columns]
    renamed = _unique_columns(names)
    out = []
    for col, (safe, original) in zip(columns, renamed, strict=False):
        out.append(
            {
                "name": safe,
                "original_name": original,
                "data_type": col["data_type"],
            }
        )
    return out


def inspect_sqlite(path: str) -> dict:
    """Return ``{"tables": [...]}`` for a SQLite database opened read-only."""
    uri = f"file:{_duckdb_path(os.path.abspath(path))}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
    except sqlite3.DatabaseError as exc:
        raise UploadError(
            "invalid_content",
            "SQLite database is corrupt or cannot be opened read-only.",
            status_code=422,
        ) from exc

    try:
        try:
            rows = con.execute(
                "SELECT name, type FROM sqlite_master "
                "WHERE type IN ('table', 'view') "
                "AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name"
            ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise UploadError(
                "invalid_content",
                "SQLite database is corrupt or unreadable.",
                status_code=422,
            ) from exc

        if not rows:
            raise UploadError(
                "invalid_content",
                "SQLite database contains no user tables or views.",
                status_code=422,
            )

        tables = []
        for name, _kind in rows:
            safe_name = '"' + name.replace('"', '""') + '"'
            pragma = con.execute(f"PRAGMA table_info({safe_name})").fetchall()
            columns = [
                {"name": col[1], "data_type": str(col[2]) if col[2] else "UNKNOWN"}
                for col in pragma
            ]
            columns = _apply_column_names(columns, raw_header=[c["name"] for c in columns])
            try:
                row_count = con.execute(f"SELECT count(*) FROM {safe_name}").fetchone()[0]
            except sqlite3.DatabaseError:
                row_count = 0
            tables.append(
                {
                    "name": name,
                    "row_count": int(row_count),
                    "columns": columns,
                }
            )
        return {"tables": tables}
    finally:
        con.close()
