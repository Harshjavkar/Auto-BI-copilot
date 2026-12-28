# Auto-BI Copilot

Upload a CSV or SQLite file, check its quality, ask questions in plain language, and get answers backed by
SQL you can read, with charts, insights and reports. It runs on your own computer.

## What it does

- **Quality:** missing values, duplicate rows, mixed types, dates and numbers stored as text, and more.
- **Clean:** pick simple fixes for a CSV, see what each would change, and save a cleaned copy. Your file stays as it is.
- **Ask:** a language model writes a SQL query; the app checks it, runs it read-only and shows the rows, a chart and the SQL.
- **Insights:** trends, unusual values, correlations, largest shares and missing-data patterns, found by fixed calculations.
- **Report:** pin answers and insights, add notes, and download a PDF or Markdown file.

## Setup

You need Windows, [Python 3.11 or newer](https://www.python.org/downloads/) and [Node.js 20.9 or newer](https://nodejs.org/).
In PowerShell, from this folder:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m playwright install chromium
Copy-Item .env.example .env
cd ..\frontend
npm ci
cd ..
```

Chromium is used to make PDF files.

### The model key

Asking questions needs an NVIDIA API key. Get one at [build.nvidia.com](https://build.nvidia.com) and put it in `backend\.env`:

```
NVIDIA_API_KEY=your-key-here
```

Restart the backend after a change. Without a key, everything except Ask and "Reword with the language model" works.
Git ignores `.env`; never commit it. `.env.example` lists every setting. `LLM_FALLBACKS` can name other
OpenAI-compatible providers to use when the first one is down.

## Run

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

This starts both parts and opens http://localhost:3000. Ctrl+C stops both. Use `localhost`, not `127.0.0.1`: the
backend accepts only that address. To run the parts in two windows instead:

```powershell
cd backend; .venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
cd frontend; npm run dev
```

## Demo, about five minutes

`scripts\start.ps1` creates a sample file, `data\samples\orders.csv`: 500 orders with planted problems.

1. **Upload** `orders.csv`. The quality panel shows the score and the problems, such as five duplicate rows.
2. **Schema**, then **Preview**: customer emails are masked.
3. Under the quality panel, **Look for fixes**, tick some and **Save cleaned copy**.
4. **Ask** (needs a key): "How many orders are there per region?" Open **View SQL** under the answer.
5. Ask a follow-up: "And per month?" The chart changes to a line.
6. Press **Add to report** under an answer.
7. **Insights**: read a finding, open its supporting data, and add it to the report.
8. **Report**: write a note, move an item up, then **Download PDF**.
9. **Delete** the dataset. Its file, chats and report go with it.

## Privacy

- Files, chats and reports stay in `DATA_DIR` on your computer (`backend\data` by default).
- When you ask a question, the question and the table and column names go to the model provider. Rows do not, unless you
  tick "Also send a few sample rows"; those are masked first.
- "Reword with the language model" sends column names and calculated numbers, never rows or category names.
- Detected emails, phone, card and ID numbers and person names are masked in previews, answers and reports.
- There is no login. Anyone who can use your computer can open the app. Do not expose it to a network.

## Known limits

- Detection of personal data can miss some, for example one phone number inside a long note. A column of names is only
  recognised when most values are two or three words, and not under headers such as `product` or `city`.
- The model can misunderstand a question and still return a valid query. Read the SQL before you rely on an answer.
- Texts such as "N/A" are not counted as missing values. Only empty and blank cells are.
- Insights look at 30 columns per table and at most 100,000 evenly spaced rows. Weak trends are often missed, and a
  single extreme value can hide a trend.
- Cleaning is for CSV files and does not fill in missing values.
- CSV and SQLite only, up to 50 MB and 2 million rows. The app writes SQL only, no Python.
- Answers show at most 1,000 rows. Saved chats keep the question and SQL, not the rows.
- Tested on Windows only.

## Checks

| Command | What it runs |
|---|---|
| `scripts\check.ps1` | Backend: lint, types, unit tests |
| `cd frontend; npm run check` | Frontend: lint, types, component tests, build |
| `scripts\gate.ps1` | Everything, including browser tests. Needs ports 3000, 8000 and 8099 free |
| `cd backend; .venv\Scripts\python.exe -m pytest -m live -s` | One real call to the model provider |

If Windows refuses to run a script, put `powershell -ExecutionPolicy Bypass -File` in front of it. Before the first
browser test, run `npx playwright install chromium` in `frontend`.

## More

[Architecture](docs/ARCHITECTURE.md), [decisions](docs/DECISIONS.md), [guardrails](docs/GUARDRAILS.md),
[evaluation](docs/EVALUATION.md) and [how the paper's claims map to code](docs/PAPER_MAPPING.md).
