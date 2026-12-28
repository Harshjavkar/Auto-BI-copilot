# RESUME: Agent C (Phase 3 black-box verifier)

Worktree `C:\Users\HARSH\Desktop\autobi-p3-c`, branch `phase-3-c`.
Owns only `verification/phase3/**`, `docs/handoff/phase3-agent-c.md`, this file. Never edits app code,
never reads `backend/app` or `backend/tests`.

## State
- DONE: fake LLM server, harness, conftest, 173 tests covering G18-G32 + contract + harness self-checks.
- DONE: ran against the stub: only `test_harness_*` and `test_g31_ping_*` pass; every other test
  fails with 404 from the missing chat routes (harness proven working).
- DONE: handoff `docs/handoff/phase3-agent-c.md` (test map, not-testable list, ambiguities A1-A16).
- NEXT (orchestrator): run on the merged branch; triage each failure as app bug vs. ambiguity
  (see handoff) before touching a test. Any test change must be listed with reason.

## Run
`cd verification; ..\backend\.venv\Scripts\python.exe -m pytest -q phase3`
