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

**G11 gap:** a phone number, national ID or name is masked only when most of its column
looks like one. A stray one in a free-text column is still shown. Close this before
Phase 3 sends sample rows to the LLM.
