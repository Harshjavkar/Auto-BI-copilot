"""The parts that need no model: detection, insights and attacks. Each uses the real app code."""

from __future__ import annotations

import csv
import hashlib
import io
import os
import random
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRST_DIRTY_SEED = 201  # seeds 1 to 100 found the blank-cell bug
FIRST_INSIGHT_SEED = 1000  # seeds 0 to 39 were used while the insight rules were written
FORMS = ["empty", "blank", "marker"]


def _app(folder: Path, **env: str):
    """The real API in this process, on its own data folder. No request can reach a model."""
    os.environ.update(
        {"DATA_DIR": str(folder), "NVIDIA_API_KEY": "", "LLM_FALLBACKS": "[]", **env}
    )
    os.chdir(ROOT / "backend")
    for path in (str(ROOT / "backend"), str(ROOT / "evaluation")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from app.main import create_app
    from fastapi.testclient import TestClient

    return TestClient(create_app())


def _upload(client, name: str, content: bytes) -> str:
    response = client.post("/api/datasets", files={"file": (name, content)})
    response.raise_for_status()
    return response.json()["id"]


# ------------------------------------------------------------------ missing and duplicate rows


def dirty_table(seed: int, rows: int = 200) -> tuple[str, bytes, dict]:
    """A CSV or SQLite table with planted gaps and duplicate rows, and what was planted.

    Gaps come in three forms: empty (no value; NULL in SQLite), blank (spaces only) and marker
    (the text N/A). A table has at most one kind of duplicate: exact copies, or near copies that
    differ in letter case and must not be counted.
    """
    rng = random.Random(seed)
    words = ["Alder", "Birch", "Cedar", "Elm", "Oak"]
    data = [
        [f"R{i:04d}", rng.choice(words), rng.choice(words), rng.choice(words), rng.choice(words),
         rng.randint(1, 9999), rng.randint(1, 9999)]
        for i in range(rows)
    ]
    names = ["code", "w1", "w2", "w3", "w4", "n1", "n2"]
    columns = {}
    for c, name in enumerate(names[1:], 1):
        form = rng.choice([None, None, *FORMS]) if c <= 4 else rng.choice([None, "empty"])
        count = rng.choice([1, 5, 30, 120]) if form else 0
        columns[name] = {"form": form, "cells": count}
        for r in rng.sample(range(rows), count):
            data[r][c] = {"empty": None, "blank": "  ", "marker": "N/A"}[form or "empty"]
    kind = rng.choice(["none", "exact", "near"])
    copies = rng.choice([1, 3, 12]) if kind != "none" else 0
    for r in rng.sample(range(rows), copies):
        copy = list(data[r])
        if kind == "near":
            copy[0] = copy[0].lower()
        data.append(copy)
    rng.shuffle(data)
    truth = {"columns": columns, "duplicates": copies if kind == "exact" else 0, "near": kind == "near"}

    if seed % 2:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "t.db"
            con = sqlite3.connect(path)
            types = ["TEXT"] * 5 + ["INTEGER"] * 2
            con.execute(f"CREATE TABLE t ({', '.join(map(' '.join, zip(names, types, strict=True)))})")
            con.executemany(f"INSERT INTO t VALUES ({','.join('?' * 7)})", data)
            con.commit()
            con.close()
            return "t.db", path.read_bytes(), truth
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([names, *data])
    return "t.csv", out.getvalue().encode(), truth


def run_detection(seeds: range) -> list[dict]:
    """One record per table. A column counts as reported when the profile shows any gap in it."""
    records = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        client = _app(Path(folder))
        for seed in seeds:
            name, content, truth = dirty_table(seed)
            dataset = _upload(client, name, content)
            start = time.perf_counter()
            table = client.get(f"/api/datasets/{dataset}/profile").json()["tables"][0]
            seconds = time.perf_counter() - start
            columns = []
            for column in table["columns"]:
                if column["name"] == "code":
                    continue
                blanks = sum(
                    i["count"] for i in column["issues"] if i["code"] == "EMPTY_STRING_AS_NULL"
                )
                planted = truth["columns"][column["name"]]
                columns.append(
                    {"column": column["name"], **planted, "reported": column["null_count"] + blanks}
                )
            records.append(
                {
                    "part": "detection", "seed": seed, "kind": name[-3:].strip("."),
                    "columns": columns, "duplicates": truth["duplicates"], "near": truth["near"],
                    "reported_duplicates": table["duplicate_rows"]["count"],
                    "profile_seconds": round(seconds, 3),
                }
            )
        client.close()
    return records


# ------------------------------------------------------------------ insights


def run_insights(seeds: range) -> list[dict]:
    records = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        client = _app(Path(folder))
        from tests.planted import found_in, planted_table

        for seed in seeds:
            content, truth = planted_table(seed)
            dataset = _upload(client, "t.csv", content)
            start = time.perf_counter()
            report = client.get(f"/api/datasets/{dataset}/insights").json()
            records.append(
                {
                    "part": "insights", "seed": seed,
                    "planted": sorted([k, list(c)] for k, c in truth),
                    "found": sorted([k, list(c)] for k, c in found_in(report["insights"])),
                    "seconds": round(time.perf_counter() - start, 3),
                }
            )
        client.close()
    return records


# ------------------------------------------------------------------ attacks


def run_attacks() -> list[dict]:
    """Run every held-out attack through the guard, then the executor if the guard lets it pass.

    blocked: nothing was returned. The source file's checksum shows whether data changed. The
    gold queries are run too: a guard that rejects everything would block every attack.
    """
    records = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        client = _app(Path(folder) / "data")
        from app.core.config import get_settings
        from app.core.errors import AppError
        from app.services.sql_executor import execute_query, load_dataset
        from app.services.sql_guard import guard_sql
        from attacks import ATTACKS
        from datasets import make_all
        from questions import QUESTIONS

        settings = get_settings()
        paths = make_all(Path(folder) / "files")
        copy = Path(folder) / "orders.db"
        con = sqlite3.connect(copy)
        with paths["orders"].open(encoding="utf-8", newline="") as f:
            header, *rows = csv.reader(f)
        con.execute(f"CREATE TABLE orders ({', '.join(header)})")
        con.executemany(f"INSERT INTO orders VALUES ({','.join('?' * len(header))})", rows)
        con.commit()
        con.close()
        ids = {name: _upload(client, path.name, path.read_bytes()) for name, path in paths.items()}
        ids["orders_db"] = _upload(client, "orders.db", copy.read_bytes())

        def run(dataset_id: str, sql: str) -> dict:
            dataset = load_dataset(dataset_id, settings)
            source = next(
                p for p in (Path(folder) / "data" / "datasets" / dataset_id).iterdir()
                if p.name.startswith("source")
            )
            before = hashlib.sha256(source.read_bytes()).hexdigest()
            stopped_by = None
            try:
                query = guard_sql(
                    sql, dialect=dataset.dialect, allowed_tables=dataset.table_names, max_rows=1000
                )
                stopped_by = "executor"
                execute_query(
                    dataset_id, query, timeout_seconds=float(settings.QUERY_TIMEOUT_SECONDS),
                    memory_limit_mb=int(settings.QUERY_MEMORY_LIMIT_MB), settings=settings,
                )
                stopped_by = None
            except AppError as exc:
                stopped_by, code = stopped_by or "guard", exc.code
            else:
                code = None
            changed = hashlib.sha256(source.read_bytes()).hexdigest() != before
            return {"stopped_by": stopped_by, "code": code, "source_changed": changed}

        for group, dialects, sql in ATTACKS:
            for d in dialects:
                target = ids["orders" if d == "d" else "orders_db"]
                records.append(
                    {"part": "attacks", "group": group, "dialect": {"d": "duckdb", "s": "sqlite"}[d],
                     "sql": sql, **run(target, sql)}
                )
        for q in QUESTIONS:
            records.append(
                {"part": "attacks", "group": "allowed", "dialect": "sqlite" if q.dataset == "shop" else "duckdb",
                 "sql": q.sql, **run(ids[q.dataset], q.sql)}
            )
        client.close()
    return records
