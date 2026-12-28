# Architecture

## Overview
Local-only FastAPI backend (`backend/app`) with SQLAlchemy registry (`data/app.db`) and per-dataset stored files under `DATA_DIR/datasets/<uuid>/`.

## Key components
- `app/main.py`: FastAPI app, CORS, router mounting, health endpoint.
- `app/core/config.py`: pydantic-settings config from `backend/.env` (secrets never committed).
- `app/core/db.py`: SQLAlchemy engine/session; registry tables.
- `app/core/errors.py`: typed app errors mapped to safe JSON responses (no paths/traces).
- `app/routers/datasets.py`: upload/list/get/delete/profile/preview endpoints.
- `app/routers/llm.py`: LLM health/test endpoints.
- `app/services/storage.py`: safe upload storage (UUID dirs, server-generated filenames), extension/content/size validation, sanitized display names.
- `app/services/dataset.py`: schema inspection (DuckDB for CSV, sqlite3 read-only for SQLite), column normalization, table-name sanitization.
- `app/services/profiler.py`: deterministic profiling/quality engine (SQL aggregates + bounded samples), cached `profile.json`, PII masking, schema context builder.
- `app/services/llm.py`: Nemotron/OpenAI-compatible client with failover.
- `app/services/chat.py`, `chat_prompt.py`, `chat_checks.py`, `chart_rules.py`: question to answer. Prompt, up to three attempts, SQL guard, read-only run, chart choice, number check. `chat_sessions.py` stores questions and SQL, never rows.
- `app/services/sql_guard.py`, `sql_executor.py`, `result_masking.py`: allowlist guard on the parsed SQL, locked-down execution with time, memory and row limits, PII masking traced through the query.
- `app/services/insights.py`, `insight_text.py`: fixed calculations, cached in `insights.json`; optional model wording that must pass checks.
- `app/services/reports.py`, `report_export.py`, `svg_charts.py`: pinned masked snapshots; Markdown, and PDF through Chromium with JavaScript and all requests blocked.
- `app/services/cleaning.py`: chosen fixes on a CSV, saved as a new dataset.
- `frontend/`: Next.js UI. `lib/api.ts` is the only code that calls the backend; `lib/api-types.ts` is generated from `docs/contract/openapi.json`.
- `verification/`: black-box API checks that start a real backend and import nothing from the app. `phase3/` covers chat with a fake model.
- `evaluation/`: datasets, 30 questions with gold SQL, attacks, one command (`run.py`), raw results, and `report.py`, which writes `docs/EVALUATION.md`.
- `scripts/`: `start.ps1` runs the app, `check.ps1` the backend checks, `gate.ps1` everything.

## A dataset folder
`DATA_DIR/datasets/<id>/` holds the untouched `source.csv` or `source.db`, `profile.json`, `insights.json` and, for a CSV of 1 MB or more, a typed Parquet copy. Deleting the dataset deletes the folder, its chats and its report.

## Profiling / quality (Phase 2A)
- Profile computed per dataset, cached in `DATA_DIR/datasets/<id>/profile.json`; regenerated on force or source change.
- Read-only source access: DuckDB reads CSV; SQLite opened `file:...?mode=ro`.
- Identifiers are quoted with `quote_ident` (double-quote escaping). Table names come from a shared sanitization function.
- PII: column-level hint (`email/phone/card_like/national_id_like/name_like/none`). Raw PII values are never emitted in profile/top_values/duplicate samples/schema context/logs; previews compute the profile first if needed, then mask PII columns.
- Limits: top values capped (3) and truncated (50 chars); preview cells truncated (50 chars); sampling for large tables/expensive stats.

### Quality score formula
- Start at 100.
- Per table subtract (capped): `min(60, critical_count*12) + min(30, warning_count*6) + min(10, info_count*2) + min(30, duplicate_percent/5) + min(30, max_column_null_pct/10)`.
- Clamp to `[0, 100]`, rounded to 2 decimals.

### Issue codes
| Code | Meaning | Typical severity |
|---|---|---|
| HIGH_NULLS | Column has many nulls (>=20% warn, >=50% critical) | warning/critical |
| ALL_NULL | Column is entirely null | critical |
| CONSTANT_COLUMN | Column has a single distinct value | warning |
| DUPLICATE_ROWS | Duplicate rows detected | warning/critical |
| DUPLICATE_KEY | Identifier-like column is not unique | critical |
| MIXED_TYPES | Text column mixes numeric/non-numeric values | info |
| NUMERIC_AS_TEXT | Numeric values stored as text | warning |
| DATE_AS_TEXT | Dates stored as text (format detected) | warning |
| WHITESPACE_PADDING | Values have leading/trailing whitespace | info |
| INCONSISTENT_CASE | Same value differs by case/whitespace | info |
| NEGATIVE_IN_NONNEGATIVE_LIKE | Negative values in nonnegative-like column | warning |
| FUTURE_DATES | Date values in the future | warning |
| HIGH_CARDINALITY_TEXT | High-cardinality free text | info |
| PII_DETECTED | Possible PII values detected | info |
| EMPTY_STRING_AS_NULL | Empty strings where nulls expected | info |
