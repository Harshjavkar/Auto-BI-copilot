"""Question answering with the configured model, over HTTP, against a backend of its own."""

from __future__ import annotations

import os
import sqlite3
import sys
import time
from collections.abc import Callable
from pathlib import Path

import duckdb

from compare import compare
from questions import QUESTIONS, Question

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "verification" / "phase3"))

# The baseline is the app's default setup. Every other setup changes exactly one thing.
SETUPS: dict[str, dict] = {
    "baseline": {"env": {}, "privacy_mode": "schema_only"},
    "thinking_off": {"env": {"LLM_THINKING": "false"}, "privacy_mode": "schema_only"},
    "samples_on": {"env": {}, "privacy_mode": "schema_plus_samples"},
    "one_attempt": {"env": {"LLM_MAX_VALIDATION_ATTEMPTS": "1"}, "privacy_mode": "schema_only"},
}
PROVIDER_ERRORS = {"model_unavailable", "rate_limited"}  # not the model's answer: ask again
WAIT_SECONDS = 65  # longer than the app's cooldown after a provider failure


class NotAvailable(Exception):
    """The model cannot be measured. The message says why and holds no secret."""


def gold_rows(question: Question, paths: dict[str, Path]) -> list[list]:
    """Run the gold SQL directly on the file, without the app."""
    path = paths[question.dataset]
    if path.suffix == ".db":
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            return [list(r) for r in con.execute(question.sql).fetchall()]
        finally:
            con.close()
    with duckdb.connect() as con:
        con.execute(f"CREATE TABLE {question.dataset} AS SELECT * FROM read_csv_auto(?)", [str(path)])
        return [list(r) for r in con.execute(question.sql).fetchall()]


def key_problem(env: dict[str, str]) -> str | None:
    """Why there is no usable key, without showing anything of it."""
    sys.path.insert(0, str(ROOT / "backend"))
    from app.core.config import Settings

    if "NVIDIA_API_KEY" in env:
        key = env["NVIDIA_API_KEY"]
    else:
        secret = Settings(_env_file=ROOT / "backend" / ".env").NVIDIA_API_KEY  # type: ignore[call-arg]
        key = secret.get_secret_value() if secret else ""
    if not key.strip():
        return "NVIDIA_API_KEY is not set in backend/.env"
    if "*" in key:
        return "NVIDIA_API_KEY in backend/.env is a placeholder"
    return None


def run_setup(
    name: str,
    folder: Path,
    paths: dict[str, Path],
    done: set[str],
    save: Callable[[dict], None],
    *,
    pause: float,
    limit: int | None = None,
    env: dict[str, str] | None = None,
) -> None:
    """Ask every question in its own chat and save each record at once. Raises NotAvailable."""
    from harness import Backend

    env = env or {}
    if problem := key_problem(env):
        raise NotAvailable(problem)
    setup = SETUPS[name]
    # One model only: a fallback answer would be counted for the wrong model.
    backend_env = {"LLM_FALLBACKS": "[]", "CHAT_RATE_LIMIT_PER_MINUTE": "1000", **setup["env"], **env}
    inherited = {k: v for k, v in os.environ.items() if k in ("NVIDIA_API_KEY",) and k not in env}
    backend = Backend(folder / name, {**inherited, **backend_env})
    try:
        ping = backend.http.post("/api/llm/ping", timeout=120)
        if ping.status_code != 200:
            raise NotAvailable(f"The live ping failed with {ping.json()['error']['code']}")
        ids = {n: backend.upload(p.name, p.read_bytes()) for n, p in paths.items()}
        questions = [q for q in QUESTIONS[:limit] if q.id not in done]
        failures = 0
        for q in questions:
            provider_errors = 0
            while True:
                session = backend.session_id(ids[q.dataset], privacy_mode=setup["privacy_mode"])
                stream = backend.ask(session, q.text, timeout=180)
                error = stream.error
                if not error or error["code"] not in PROVIDER_ERRORS or provider_errors == 2:
                    break
                provider_errors += 1
                time.sleep(WAIT_SECONDS if not env else 0)
            answer = stream.answer
            attempts = max((s.get("attempt", 0) for s in stream.of("status")), default=0)
            record = {
                "part": "sql", "setup": name, "id": q.id, "dataset": q.dataset, "level": q.level,
                "seconds": round(stream.elapsed, 2), "attempts": attempts,
                "provider_errors": provider_errors, "error": error["code"] if error else None,
                "strict": False, "contained": False,
            }
            if answer:
                rows = answer["result"]["rows"]
                record |= compare(gold_rows(q, paths), rows, q.ordered)
                record |= {
                    "model": answer["model"], "sql": answer["sql"], "rows": rows[:50],
                    "row_count": len(rows), "explanation_withheld": answer["explanation_flagged"],
                }
            save(record)
            print(f"  {name} {q.id}: {'right' if record['strict'] else error['code'] if error else 'wrong'}"
                  f" ({record['seconds']} s)", flush=True)
            failures = failures + 1 if error and error["code"] in PROVIDER_ERRORS else 0
            if failures == 3:
                raise NotAvailable("The provider failed on three questions in a row. Run again with --resume")
            time.sleep(pause)
    finally:
        backend.stop()
