# RESUME (Phase 3)

A replacement model must be able to continue from this file, `docs/contract/phase3.md`
and `git log` alone. Update after every task and milestone.

## Current stage and milestone
Stage 1 - agents A and B resumed in the MAIN folder on branch phase-3 (single workspace, user's preference). C finished.

## DONE
- Phase 2 committed on branch `phase-2` (`cc3e741`); `scripts\gate.ps1` passed (Backend, Black-box G1-G16, Frontend, Browser G17).
- Branch `phase-3` created from `phase-2`.
- Stage 0 committed: `4037b01` (contract, interfaces + stubs, G18-G32 rows, RESUME), `6a3d031` (contract: prompt delimiters, model JSON shape). Worktrees a/b/c created with their own py3.12 venvs.

- C finished: `verification/phase3` black-box suite, 173 tests (`5792e23`); ambiguities A1-A16 in `docs/handoff/phase3-agent-c.md`.
- A M1 guard done (`e4cc679`). B M1 client hardening done (`0932dde`).
- 2026-12-28: worktrees removed; WIP of A and B committed (`c758d3d`, `40471fb`) and merged; egg-info untracked (`d7eba00`). check.ps1 after merge: 605 passed, 148 errors (A's unfinished test_sql_executor.py).

## IN PROGRESS
- A: M2 executor, M3 result masking. B: M2 question-to-SQL, M3 SSE chat/sessions.
- A (SQL guard/executor/masking), B (Nemotron client + chat), C (black-box verifier). Each keeps `docs/resume/agent-<x>.md` in its worktree; read those to resume an agent.
- Deviation (time): A and B run M1-M3 back to back with a commit per milestone; C and D check the merged result in Stage 2, with up to 3 fix rounds.

## NEXT
- Stage 2: merge phase-3-a and phase-3-b into phase-3, run C's `verification/phase3` suite and D's review on the merge, fix rounds, extend gate.ps1, live test (only if a key is set), docs.

## Workspace
Everything runs in the main folder `C:\Users\HARSH\Desktop\Auto-BI copilot` on branch `phase-3`. No worktrees. A and B own disjoint files, stage only their own paths, never `git add -A`.
Agent branches (kept for history): `phase-3-a` (`c758d3d`), `phase-3-b` (`40471fb`), `phase-3-c` (`5792e23`), all merged into `phase-3` (`d1b9c4c`).

## Commands to re-run tests
- Backend checks: `scripts\check.ps1` (from a worktree root)
- Unit tests only: `cd backend; .venv\Scripts\python.exe -m pytest -m "not live" -q`
- Phase 3 black-box: `cd verification; ..\backend\.venv\Scripts\python.exe -m pytest -q phase3`
- Everything: `scripts\gate.ps1`

## Agent milestone log
| Time | Agent | Milestone | Commit | Result |
|---|---|---|---|---|

## Model-switch log
| Time | Agent | Old model | New model | Reason |
|---|---|---|---|---|
| - | - | - | - | none so far |
