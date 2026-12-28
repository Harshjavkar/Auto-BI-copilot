# Guardrails

Each row is checked twice: by unit tests in `backend/tests`, and from outside by
`verification/test_api.py` (real server, HTTP only) or `frontend/e2e` (real browser).
Run all of it with `scripts/gate.ps1`. A row is VERIFIED only while that passes.

G1-G10 follow the numbering already used in `backend/tests/test_datasets.py`.
G11-G17 were numbered here, because no earlier list was in the repo.

| # | Guardrail | Outside check | Status |
|---|---|---|---|
| G1 | Only `.csv`, `.db`, `.sqlite`, `.sqlite3` are accepted | `test_g1_*` | VERIFIED |
| G2 | File content must match its extension | `test_g2_*` | VERIFIED |
| G3 | Upload size limit | `test_g3_*` | VERIFIED |
| G4 | Row and column limits | `test_g4_*` | VERIFIED |
| G5 | The uploaded filename never becomes a path | `test_g5_*` | VERIFIED |
| G6 | Malformed dataset id gives 422, unknown gives 404, on every route | `test_g6_*` | VERIFIED |
| G7 | Corrupt or empty SQLite files are rejected | `test_g7_*` | VERIFIED |
| G8 | Column names are made unique and safe | `test_g8_*` | VERIFIED |
| G9 | A failed upload leaves no files and no registry row | `test_g9_*` | VERIFIED |
| G10 | Errors share one shape and reveal no paths or traces | `test_g10_*` | VERIFIED |
| G11 | Detected PII never appears in responses, the cache or logs | `test_g11_*` | VERIFIED, see gap |
| G12 | Preview row count, offset and cell length are capped | `test_g12_*` | VERIFIED |
| G13 | Hostile table and column names are never run as SQL | `test_g13_*` | VERIFIED |
| G14 | The uploaded file is never modified | `test_g14_*` | VERIFIED |
| G15 | Profiling is time-bounded; unchecked columns are masked | `test_g15_*` | VERIFIED |
| G16 | Only `http://localhost:3000` gets CORS access | `test_g16_*` | VERIFIED |
| G17 | The UI shows data as plain text, never as markup | `workspace.spec.ts` "G17" | VERIFIED |

**G11 gap:** formatted phone numbers, national IDs, emails and card numbers are scrubbed from
every cell. A stray personal name, or a bare digit run without separators, in a free-text column
is still shown in results. Prompts are stricter: long digit runs are also masked there.

## Phase 3 (chat, SQL guard, LLM failover)

Outside checks live in `verification/phase3/` (Agent C, black-box, fake LLM servers, no network).
VERIFIED means these tests passed on branch `phase-3` (last run 2026-12-28: 173 passed).
G22's memory cap is set on the engine but has no black-box test (no query exceeds it reliably).

| # | Guardrail | Outside check | Status |
|---|---|---|---|
| G18 | Single SELECT only (CTEs and UNION allowed); DDL, DML, PRAGMA, ATTACH, COPY, SET, multi-statement blocked | `test_g18_*` | VERIFIED |
| G19 | Only the current dataset's tables; system catalogs blocked | `test_g19_*` | VERIFIED |
| G20 | File, network and extension functions blocked | `test_g20_*` | VERIFIED |
| G21 | LIMIT always enforced, including when the query already has a larger one | `test_g21_*` | VERIFIED |
| G22 | Query timeout and memory cap | `test_g22_*` | VERIFIED |
| G23 | Untrusted names and values are delimited; injected instructions are not followed | `test_g23_*` | VERIFIED |
| G24 | Model output is schema-validated before use | `test_g24_*` | VERIFIED |
| G25 | Bounded retries: max 3 validation attempts, max 6 model calls per question, one overall time limit | `test_g25_*` | VERIFIED |
| G26 | No raw PII sent to the model | `test_g26_*` | VERIFIED |
| G27 | No prompts, cell values or keys in logs | `test_g27_*` | VERIFIED |
| G28 | Sessions are isolated: bound to one dataset, history never crosses sessions | `test_g28_*` | VERIFIED |
| G29 | Number-honesty check on the explanation | `test_g29_*` | VERIFIED |
| G30 | PII masked in query results, through aliases, expressions, CTEs and subqueries; untraceable columns masked | `test_g30_*` | VERIFIED |
| G31 | Fallback only uses configured providers; privacy setting and PII masking identical on every fallback | `test_g31_*` | VERIFIED |
| G32 | Failover is bounded: cooldown on failed models, no retry storm, clean error when all are exhausted | `test_g32_*` | VERIFIED |

## Phase 4 (chat UI and charts)

| # | Guardrail | Check | Status |
|---|---|---|---|
| G33 | Backend chart rules override the model: columns exist, y numeric, ordered x for lines, no masked columns | `backend/tests/test_chart_rules.py` | VERIFIED |
| G34 | Names and values in charts are plain text; no markup or link from data reaches the page | `frontend/tests/chart.test.tsx`, `ask.spec.ts` "G34" | VERIFIED |
| G35 | The UI says what goes to the model provider before a question is asked; default is `schema_only` | `frontend/tests/ask.test.tsx`, `ask.spec.ts` | VERIFIED |
| G36 | Automated tests never reach the real model provider, even with a key in `backend/.env` | `backend/tests/test_isolation.py`; env overrides in `verification/`, `frontend/playwright.config.ts` | VERIFIED |

## Phase 5 (auto-insights)

| # | Guardrail | Check | Status |
|---|---|---|---|
| G37 | Insights never read, show or send PII or unprofiled columns | `backend/tests/test_insights.py` `test_g37_*` | VERIFIED |
| G38 | Insight computation is bounded: rows, columns, time | `test_g38_*` | VERIFIED |
| G39 | Model text with a number outside the computed stats, or the opposite direction, is rejected; template text is used instead | `test_g39_*` | VERIFIED |
| G40 | The model gets column names and aggregate numbers only, on request, never category values or cells | `test_g40_*` | VERIFIED |

## Phase 6 (reports)

| # | Guardrail | Check | Status |
|---|---|---|---|
| G41 | A report and its exports hold only pinned items; snapshots are made by the server | `backend/tests/test_reports.py` `test_g41_*` | VERIFIED |
| G42 | PII is masked in snapshots, notes, titles and exports | `test_g42_*` | VERIFIED |
| G43 | All report content is escaped in HTML, SVG and Markdown | `test_g43_*` | VERIFIED |
| G44 | PDF rendering has no JavaScript, network or file access | `test_g44_*` | VERIFIED |

## Phase 8 (cleaning, delivery)

| # | Guardrail | Check | Status |
|---|---|---|---|
| G45 | Cleaning never changes the uploaded file; the result is a new dataset | `backend/tests/test_cleaning.py` `test_g45_*` | VERIFIED |
| G46 | Cleaning responses hold column names and counts, never cell values | `test_g46_*` | VERIFIED |
| G47 | A typed copy of a large CSV holds the same table, is never stale and is deleted with the dataset | `backend/tests/test_datasets.py` `test_typed_copy_*` | VERIFIED |
| G48 | Every control has a name and the whole flow works with the keyboard | `frontend/e2e/keyboard.spec.ts` | VERIFIED |

Checked by hand on 2026-12-28, not by the gate: `npm audit` and `pip-audit` report no known vulnerabilities. A scan of
the whole git history found no key of a known format and not the configured key. Old commits do hold a `.venv` and
small test databases (`backend/data*/`, `data/app.db`), removed from later commits; read them before making the repository public.
