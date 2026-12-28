# RESUME

Continue from this file, `docs/PHASES.md` (the plan and step numbers), `docs/contract/` and
`git log`. Replace old text; keep it short and correct.

## Now
Step 1 (Phase 3): reviewing uncommitted chat routes, sessions, rate limit, result masking.

## Rules for this run
- Main folder, branch `phase-3` only. No worktrees, no push, no merge to main, no PR.
- Commit after each step; stage only changed paths, never `git add -A`. `wip:` prefix if broken.
- Never print `backend/.env`. At most 3 fix rounds per phase, then record what is left.
- `test_g28_g32_chat.py` in the repo root is a stray empty file: leave it uncommitted.

## Done, with evidence
- Phases 1 and 2 (gate passed at `cc3e741`).
- Step 0: plan in `docs/PHASES.md`.

## Uncommitted work (do not discard)
Chat routes, sessions, rate limit, result masking and tests; plotly in `frontend/package.json`.

## Failing tests
`verification/phase3` baseline 2026-12-28: 155 passed, 18 failed (grouping in step 2).

## Next action
Finish step 1, then step 2.

## Commands
- Backend checks: `scripts\check.ps1`
- Phase 3 black-box: `cd verification; ..\backend\.venv\Scripts\python.exe -m pytest -q phase3`
- Frontend: `cd frontend; npm run check`; browser tests `npm run e2e`
- Everything: `scripts\gate.ps1` (ports 3000 and 8000 free)

## Model-switch log
| Time | Task | Old model | New model | Reason |
|---|---|---|---|---|
| 2026-12-28 15:15 | whole run | earlier agents A/B/C | Claude Opus 5.6 | new session |
