# Claude Code prompt: finish and verify Phase 2

Paste everything below the line into Claude Code, opened in this repository.

---

Finish and verify Phase 2 of Auto-BI Copilot. Follow AGENTS.md. Read docs/PHASES.md,
docs/DECISIONS.md, docs/ARCHITECTURE.md, docs/GUARDRAILS.md and docs/contract/README.md first.

Most of Phase 2 may already be done. For each item, check the code and run it before changing
anything. Skip what already works, fix what does not.

1. Setup
   - Run `git status`. Do not discard changes you did not make.
   - If `backend\.venv\Scripts\python.exe` is missing or cannot import fastapi, recreate the
     venv with Python 3.12 and run `pip install -e ".[dev]"` in `backend`.
   - Run `npm ci` in `frontend` if `node_modules` is missing.

2. Backend must hold
   - Preview never returns raw PII, even before any profile request. Columns the profile did
     not cover are masked.
   - Every `/api/datasets/{id}` route, including DELETE: malformed id 422, unknown id 404.
   - Every error, framework errors included, is `{"error": {"code", "message"}}`.
   - Any CSV that uploads can also be profiled and previewed: blank, repeated or symbol
     headers, latin-1, BOM, CR line endings, a text value late in a numeric column.
   - Tests cover the 95% identifier boundary, CORS, and profile timing on 200k rows.

3. Frontend must hold
   - Upload, dataset list with delete, quality sidebar, Schema tab, Preview tab with paging.
   - Loading, empty, error and retry states. Data is rendered as plain text only.
   - API types come from docs/contract/openapi.json (`npm run types`), not written by hand.

4. Verify
   - Try to break G1-G17 with inputs the existing tests do not use. Turn each real failure into
     a failing test, then fix the code. Do not weaken a test to make it pass.
   - Run `scripts\gate.ps1` and show its final table. At most 3 fix rounds.

5. Live Nemotron ping: only if I say `backend\.env` has a key. Never print or read out the key.
   Run `.venv\Scripts\python.exe -m pytest -m live -s` in `backend` and report the latency.
   A skipped test is NOT a pass.

Finish with a table of every item above: DONE with evidence, or NOT DONE with the reason. If
anything is NOT DONE, say "Phase 2 NOT COMPLETE". Update docs/PHASES.md and docs/GUARDRAILS.md
to match. Do not commit, push or start Phase 3 unless I ask.
