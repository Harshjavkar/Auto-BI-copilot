# RESUME (Phase 3)

A replacement model must be able to continue from this file, `docs/contract/phase3.md`
and `git log` alone. Update after every task and milestone.

## Current stage and milestone
Stage 0 (orchestrator) - contract, registry rows, worktrees.

## DONE
- Phase 2 committed on branch `phase-2` (`cc3e741`); `scripts\gate.ps1` passed (Backend, Black-box G1-G16, Frontend, Browser G17).
- Branch `phase-3` created from `phase-2`.

## IN PROGRESS
- Stage 0: contract `docs/contract/phase3.md`, interfaces `backend/app/services/sql_types.py` (+ stubs `sql_guard.py`, `sql_executor.py`), G18-G32 in `docs/GUARDRAILS.md`.

## NEXT
- Stage 1: agents A (SQL safety), B (Nemotron + chat), C (verifier), D (reviewer) in worktrees.

## Worktrees and branches
| Agent | Worktree | Branch |
|---|---|---|
| A | `..\autobi-p3-a` | `phase-3-a` |
| B | `..\autobi-p3-b` | `phase-3-b` |
| C | `..\autobi-p3-c` | `phase-3-c` |
| D | reads `phase-3` in the main worktree | none |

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
