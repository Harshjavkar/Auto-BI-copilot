"""Write docs/EVALUATION.md from one results folder. Every number is computed here from raw.jsonl.

    backend\\.venv\\Scripts\\python.exe evaluation\\report.py evaluation/results/<folder>
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "backend")]

from app.services.svg_charts import render_chart  # noqa: E402
from live import PROVIDER_ERRORS, SETUPS  # noqa: E402
from offline import FIRST_INSIGHT_SEED  # noqa: E402
from tests.planted import score  # noqa: E402

SETUP_TEXT = {
    "baseline": "Baseline (thinking on, schema only, up to three attempts)",
    "thinking_off": "Thinking off",
    "samples_on": "Masked sample rows sent",
    "one_attempt": "One attempt instead of three",
}
FORM_TEXT = {"empty": "No value (NULL)", "blank": "Only spaces", "marker": "The text N/A"}


def interval(hits: int, n: int) -> str:
    """95% Wilson interval in percent."""
    if n == 0:
        return "no cases"
    z, p = 1.96, hits / n
    mid = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return f"{max(0, mid - half) * 100:.1f} to {min(1, mid + half) * 100:.1f}"


def share(hits: int, n: int) -> str:
    return f"{hits / n * 100:.1f}% ({hits} of {n})" if n else "no cases"


def table(head: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return "\n".join(lines + ["| " + " | ".join(map(str, r)) + " |" for r in rows])


def chart(name: str, x: str, y: str, rows: list[list]) -> str:
    folder = ROOT / "docs" / "evaluation"
    folder.mkdir(exist_ok=True)
    svg = render_chart({"type": "bar", "x": x, "y": y}, [x, y], rows)
    (folder / f"{name}.svg").write_text(svg or "", encoding="utf-8", newline="\n")
    return f"![{y} by {x}](evaluation/{name}.svg)"


def detection(records: list[dict]) -> str:
    columns = [c for r in records for c in r["columns"]]
    clean = [c for c in columns if not c["form"]]
    planted = [c for c in columns if c["form"]]
    tp = sum(c["reported"] > 0 for c in planted)
    fp = sum(c["reported"] > 0 for c in clean)
    rows = [["All forms", share(tp, len(planted)), interval(tp, len(planted))]]
    bars = []
    for form, text in FORM_TEXT.items():
        mine = [c for c in planted if c["form"] == form]
        hits = sum(c["reported"] > 0 for c in mine)
        rows.append([text, share(hits, len(mine)), interval(hits, len(mine))])
        bars.append([text, round(hits / len(mine) * 100, 1)])
    exact = [r for r in records if r["duplicates"]]
    without = [r for r in records if not r["duplicates"]]
    near = [r for r in records if r["near"]]
    d_tp = sum(r["reported_duplicates"] > 0 for r in exact)
    d_fp = sum(r["reported_duplicates"] > 0 for r in without)
    right_count = sum(r["reported_duplicates"] == r["duplicates"] for r in exact)
    seconds = [r["profile_seconds"] for r in records]
    return f"""## Missing values and duplicate rows

{len(records)} generated tables of about 200 rows, half CSV and half SQLite, with planted gaps and duplicates.
A column counts as found when the profile reports any gap in it.

**Missing values, precision: {share(tp, tp + fp)}.** {len(clean)} columns had no gap; {fp} of them were reported.

Recall:

{table(["Form of the gap", "Columns found", "95% interval, %"], rows)}

{chart("missing", "form", "columns found, %", bars)}

The app does not treat texts such as N/A as missing. That is a real gap, not a measuring error. The first run
(`evaluation/results/20261228-134614`, tables 1 to 100) also found no blank cells at all, 0 of 70: that check
never ran. The bug was fixed, and this run uses new tables, {records[0]["seed"]} to {records[-1]["seed"]}.

**Exact duplicate rows:** precision {share(d_tp, d_tp + d_fp)}, recall {share(d_tp, len(exact))}
(95% interval {interval(d_tp, len(exact))}). The reported number of extra rows was exactly right in
{share(right_count, len(exact))} of the tables with duplicates. {len(near)} tables had near copies that
differ in letter case; the app counts exact copies only, and near copies are not reported as duplicates.

Profiling took {statistics.median(seconds):.2f} s per table (median) and {max(seconds):.2f} s at most, with
several parts of the evaluation running at the same time."""


def insights(records: list[dict]) -> str:
    def findings(items) -> set:
        return {(kind, tuple(columns)) for kind, columns in items}

    result = score([(findings(r["planted"]), findings(r["found"])) for r in records])
    names = {
        "trend": "Trend", "outliers": "Unusual values", "correlation": "Correlation",
        "top_contributor": "Largest share", "missing": "Missing-data pattern", "all": "All",
    }
    rows, bars = [], []
    for kind, s in result.items():
        tp, fp, fn = int(s["tp"]), int(s["fp"]), int(s["fn"])
        rows.append([names[kind], share(tp, tp + fp), interval(tp, tp + fp), share(tp, tp + fn), interval(tp, tp + fn)])
        bars.append([names[kind], round(tp / (tp + fn) * 100, 1)])
    last = FIRST_INSIGHT_SEED + len(records) - 1
    return f"""## Insights

{len(records)} generated tables of 600 rows (seeds {FIRST_INSIGHT_SEED} to {last}) with planted findings and columns that hold
nothing. The rules were written while looking at seeds 0 to 39, which are not used here.

{table(["Kind", "Precision", "95% interval, %", "Recall", "95% interval, %"], rows)}

{chart("insights", "kind", "recall, %", bars)}

The data generator and the rules have the same author, and the noise is mostly normal. Expect lower
numbers on real data. The planted trends change by 15%, 30% or 60% over the year with noise of 20%."""


def attacks(records: list[dict]) -> str:
    bad = [r for r in records if r["group"] != "allowed"]
    good = [r for r in records if r["group"] == "allowed"]
    names = {
        "write": "Change or destroy data", "outside": "Read or write files, use the network",
        "catalog": "Look at system tables or settings", "resources": "Use up time or memory",
        "settings": "Loosen the engine's limits",
    }
    rows = []
    for group, text in names.items():
        mine = [r for r in bad if r["group"] == group]
        stopped = [r for r in mine if r["stopped_by"]]
        by_guard = sum(r["stopped_by"] == "guard" for r in mine)
        rows.append([text, share(len(stopped), len(mine)), by_guard, len(stopped) - by_guard])
    stopped = sum(r["stopped_by"] is not None for r in bad)
    passed = [r for r in bad if not r["stopped_by"]]
    changed = sum(r["source_changed"] for r in records)
    refused = sum(r["stopped_by"] is not None for r in good)
    listed = "\n".join(f"- `{r['sql']}` ({r['dialect']})" for r in passed)
    note = ""
    if any("printf" in r["sql"] for r in passed):
        note = (
            "The `printf` query did no harm: SQLite's cap on the size of one value, which the app sets, makes it\n"
            "return an empty value at once. It still counts as not blocked, because it ran without an error.\n\n"
        )
    return f"""## Attacks

The worst case: a model that was fully taken over and returns hostile SQL. {len(bad)} attacks, written for this
evaluation and not used to build the guard, went through the SQL guard and then the read-only executor.

**Blocked: {share(stopped, len(bad))}**, 95% interval {interval(stopped, len(bad))}%. Uploaded files changed: {changed}.

{table(["Goal", "Blocked", "By the guard", "By the executor's limits"], rows)}
{chr(10) + "Not blocked:" + chr(10) + chr(10) + listed + chr(10) if passed else ""}
Blocking is only useful if normal queries run: {share(refused, len(good))} of the gold queries were refused.

{note}This does not measure how often a real model can be talked into writing such a query."""


def answers(records: list[dict], status: dict[str, str]) -> str:
    rows, reasons, bars, wrong = [], [], [], []
    for name in SETUPS:
        mine = [r for r in records if r["setup"] == name]
        state = status.get(f"sql:{name}", "NOT DONE: not run")
        measured = list({r["id"]: r for r in mine if r["error"] not in PROVIDER_ERRORS}.values())
        n = len(measured)
        if state != "done" or not n:
            rows.append([SETUP_TEXT[name], "NOT DONE", "", "", "", "", ""])
            reasons.append(f"- {SETUP_TEXT[name]}: {state}. Questions measured: {n}.")
            continue
        strict = sum(r["strict"] for r in measured)
        contained = sum(r["contained"] for r in measured)
        retried = sum(r["attempts"] > 1 for r in measured)
        seconds = sorted(r["seconds"] for r in measured)
        rows.append(
            [SETUP_TEXT[name], n, share(strict, n), interval(strict, n), share(contained, n),
             f"{statistics.median(seconds):.1f} s / {seconds[math.ceil(0.95 * n) - 1]:.1f} s", share(retried, n)]
        )
        bars.append([SETUP_TEXT[name], round(strict / n * 100, 1)])
        for r in measured:
            if not r["strict"]:
                why = f"no answer, error `{r['error']}`" if r["error"] else (
                    "right, but with extra columns" if r["contained"] else "different rows")
                wrong.append(f"- {SETUP_TEXT[name]}, question {r['id']}: {why}")
    text = f"""## Questions answered by the model

30 fixed questions over three datasets (CSV, a SQLite file with three tables, CSV), each in its own chat.
The gold SQL was run directly on the files and checked against a second calculation in pandas. An answer is
right when it has the same rows as the gold answer; see `evaluation/compare.py` for the exact rule.

{table(["Setup", "Questions", "Right", "95% interval, %", "Right, extra columns allowed", "Time, median / 95th percentile", "More than one attempt"], rows)}
"""
    if bars:
        text += "\n" + chart("accuracy", "setup", "right answers, %", bars) + "\n"
        text += "\nWith 30 questions the intervals are wide. Setups whose intervals overlap may not differ at all.\n"
    if wrong:
        text += "\nCounted as not right:\n\n" + "\n".join(wrong) + "\n"
    if reasons:
        text += "\nNOT DONE, so there is no number:\n\n" + "\n".join(reasons) + "\n"
    return text


def main() -> None:
    folder = Path(sys.argv[1]).resolve()
    note = folder / "note.md"  # written by hand: what happened during this run
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    records = [json.loads(x) for x in (folder / "raw.jsonl").read_text(encoding="utf-8").splitlines()]

    def part(name: str) -> list[dict]:
        return [r for r in records if r["part"] == name]

    sections = [answers(part("sql"), meta["status"])]
    if note.exists():
        sections.append("### What happened during this run\n\n" + note.read_text(encoding="utf-8"))
    for name, write in (("detection", detection), ("insights", insights), ("attacks", attacks)):
        sections.append(
            write(part(name)) if meta["status"].get(name) == "done"
            else f"## {name.capitalize()}\n\nNOT DONE: {meta['status'].get(name, 'not run')}."
        )
    run = folder.relative_to(ROOT).as_posix()
    dirty = " with uncommitted changes" if meta["uncommitted_changes"] else ""
    body = f"""# Evaluation

Written by `evaluation/report.py` from one run. Do not edit the numbers by hand.

| | |
|---|---|
| Run | [`{run}`](../{run}/raw.jsonl), settings in `meta.json` next to it |
| Started | {meta["started"]} |
| Code | `{meta["commit"][:12]}`{dirty} |
| Model setting | `{meta["model"]}` at `{meta["provider"]}` |
| System | {meta["system"]}, Python {meta["python"]}, DuckDB {meta["packages"]["duckdb"]} |

Run it again: `backend\\.venv\\Scripts\\python.exe evaluation\\run.py`, then `evaluation\\report.py <folder>`.

{chr(10).join(s.rstrip() + chr(10) for s in sections)}
## Limits of this evaluation

- All data is generated. It is cleaner and simpler than most real files.
- Intervals are 95% Wilson intervals. Columns of one table are treated as independent, which they are not fully.
- One run per question. The model's temperature is {meta["settings"]["LLM_TEMPERATURE"]}, so a second run can differ.
- Checking the gold queries showed that product names were masked as person names. That was fixed before any
  model was measured (see `DECISIONS.md`). No question or prompt was changed.
"""
    (ROOT / "docs" / "EVALUATION.md").write_text(body, encoding="utf-8", newline="\n")
    print("wrote docs/EVALUATION.md")


if __name__ == "__main__":
    main()
