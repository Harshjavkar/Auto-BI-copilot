"""Run the whole evaluation and save the raw results.

    backend\\.venv\\Scripts\\python.exe evaluation\\run.py
    ... run.py --resume evaluation/results/<folder>     continue after a provider limit
    ... run.py --parts detection insights attacks       only the parts without a model

Then: evaluation\\report.py evaluation/results/<folder> writes docs/EVALUATION.md.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import platform
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from importlib.metadata import version
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import live  # noqa: E402
import offline  # noqa: E402
from datasets import make_all  # noqa: E402

PARTS = ["detection", "insights", "attacks", "sql"]
DETECTION_TABLES, INSIGHT_TABLES = 100, 100


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def public_settings() -> dict:
    """Every setting except keys."""
    sys.path.insert(0, str(ROOT / "backend"))
    from app.core.config import Settings

    settings = Settings(_env_file=ROOT / "backend" / ".env")  # type: ignore[call-arg]
    hidden = {"NVIDIA_API_KEY", "LLM_FALLBACKS", "DATA_DIR"}
    return {k: v for k, v in settings.model_dump(mode="json").items() if k not in hidden}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parts", nargs="+", choices=PARTS, default=PARTS)
    parser.add_argument("--setups", nargs="+", choices=list(live.SETUPS), default=list(live.SETUPS))
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--pause", type=float, default=3, help="seconds between questions")
    args = parser.parse_args()

    now = dt.datetime.now(dt.UTC)
    folder = args.resume or HERE / "results" / now.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    raw, meta_path = folder / "raw.jsonl", folder / "meta.json"
    old = [json.loads(x) for x in raw.read_text(encoding="utf-8").splitlines()] if raw.exists() else []
    settings = public_settings()
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {
        "started": now.isoformat(timespec="seconds"),
        "commit": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain", "--untracked-files=no")),
        "python": platform.python_version(),
        "system": platform.platform(),
        "packages": {p: version(p) for p in ("duckdb", "sqlglot", "numpy", "openai")},
        "model": settings["NVIDIA_MODEL"],
        "provider": settings["NVIDIA_BASE_URL"],
        "settings": settings,
        "setups": live.SETUPS,
    }
    # One entry per part: done, or the reason why not.
    status = meta.setdefault("status", {})

    def save(record: dict) -> None:
        old.append(record)
        with raw.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def finish(part: str, state: str) -> None:
        status[part] = state
        meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        print(f"{part}: {state}", flush=True)

    jobs = {}
    with ProcessPoolExecutor(max_workers=5) as pool:
        for part in args.parts:
            if part == "sql" or status.get(part) == "done":
                continue
            if part == "attacks":
                jobs[part] = [pool.submit(offline.run_attacks)]
                continue
            run, first, count = {
                "detection": (offline.run_detection, offline.FIRST_DIRTY_SEED, DETECTION_TABLES),
                "insights": (offline.run_insights, offline.FIRST_INSIGHT_SEED, INSIGHT_TABLES),
            }[part]
            half = first + count // 2
            jobs[part] = [pool.submit(run, range(first, half)), pool.submit(run, range(half, first + count))]
        for part, futures in jobs.items():
            for future in futures:
                for record in future.result():
                    save(record)
            finish(part, "done")

    if "sql" in args.parts:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            paths = make_all(Path(temp) / "files")
            blocked = None  # no key or no provider for one setup means none for the others
            for name in args.setups:
                if status.get(f"sql:{name}") == "done":
                    continue
                if blocked:
                    finish(f"sql:{name}", blocked)
                    continue
                done = {r["id"] for r in old if r["part"] == "sql" and r["setup"] == name
                        and r["error"] not in live.PROVIDER_ERRORS}
                try:
                    live.run_setup(name, Path(temp), paths, done, save, pause=args.pause)
                    finish(f"sql:{name}", "done")
                except live.NotAvailable as exc:
                    blocked = f"NOT DONE: {exc}"
                    finish(f"sql:{name}", blocked)
    print(f"\nRaw results: {folder}")
    return 0 if all(s == "done" for s in status.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
