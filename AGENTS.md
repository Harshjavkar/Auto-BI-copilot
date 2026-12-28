# Auto-BI Copilot

Auto-BI Copilot is a local-only analytics tool: upload a CSV or SQLite database, ask questions in natural language, and get SQL-backed answers and charts. The backend uses FastAPI, DuckDB, Pydantic v2, SQLAlchemy, and pytest; the planned frontend will use Next.js, TypeScript, Tailwind, shadcn/ui, and Plotly. LLM features use NVIDIA Nemotron 3.5 Super (120B) through the OpenAI-compatible API, configured in `backend/.env` (never committed).

## Commands (PowerShell)

- Run API: `cd backend; .venv\Scripts\python.exe -m uvicorn app.main:app --reload`
- Run UI: `cd frontend; npm run dev`, then open http://localhost:3000
- Backend checks: `scripts\check.ps1`
- Frontend checks: `cd frontend; npm run check`
- Phase gate (everything, needs ports 3000 and 8000 free): `scripts\gate.ps1`
- Live LLM test (manual only): `pytest -m live -s`

## Working rules

1. Think before coding. State assumptions; ask if something important is ambiguous.
2. Simplicity first. Minimum code that solves the task.
3. Surgical changes. Touch only what the task needs.
4. Goal-driven. Define how each task is verified, then verify it.
5. A task is NOT done until tests exist and pass. Show real command output.
6. Fix the code to meet the spec. Never edit a test to match behavior without listing it (name, change, spec-or-code fault) in the report.
7. Never write "complete" or "all requirements met" unless every item is DONE with evidence. List unfinished items as NOT DONE.
8. Every bug fix gets a regression test.
9. All uploaded data (filenames, column names, cell values) is untrusted input.
10. Never print, log, or commit secrets or user data. No raw PII in profiles, prompts, or logs.
11. Use the Graphify graph to locate code before opening many files, when it is available.

## Docs to read before starting a phase

- `docs/PHASES.md`
- `docs/DECISIONS.md`
- `docs/ARCHITECTURE.md`
- `docs/GUARDRAILS.md`
