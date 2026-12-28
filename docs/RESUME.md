# RESUME

Continue from this file, `docs/PHASES.md` (the plan and step numbers), `docs/contract/` and
`git log`. Replace old text; keep it short and correct.

## Now
Phase 3 done (steps 1-3). Starting step 4 (Phase 4, Ask tab).

## Rules for this run
- Main folder, branch `phase-3` only. No worktrees, no push, no merge to main, no PR.
- Commit after each step; stage only changed paths, never `git add -A`. `wip:` prefix if broken.
- Never print `backend/.env`. At most 3 fix rounds per phase, then record what is left.
- `test_g28_g32_chat.py` in the repo root is a stray empty file: leave it uncommitted.

## Done, with evidence
- Phases 1 and 2 (gate passed at `cc3e741`).
- Step 0: plan in `docs/PHASES.md`.
- Steps 1-3: `check.ps1` ALL CHECKS PASSED (886 unit tests), `verification/phase3` 173 passed, OpenAPI and TS types exported.

### Tests changed in Phase 3 (all test faults, contract was right or was clarified)
- `test_truncated_when_more_rows_exist` (unit): `LIMIT 7` is no longer "truncated"; it contradicted the black-box G21 test.
- `test_failover_on_unusable_response` (unit): empty/null content moved to a new test that expects no failover; G24 counts it as a validation attempt.
- `harness.shop_sqlite` and `test_g18_dataset_still_intact_after_attacks`: `sales` has 80 rows, not 40; G21 needs more rows than the cap of 50.
- `test_g28_history_never_crosses_sessions`: the fake now answers the orders session with a query on `orders`; the old one queried `people` there, which G19 must reject.
- `test_g31_thinking_switch_follows_config`: with thinking off, expects an explicit `enable_thinking: false`; contract updated.

## Uncommitted work
None expected, except the stray `test_g28_g32_chat.py`.

## Failing tests
None known.

## Next action
Step 4: `frontend/lib/chat.ts` (stream reader), `components/ask-tab.tsx`.

## Commands
- Backend checks: `scripts\check.ps1`
- Phase 3 black-box: `cd verification; ..\backend\.venv\Scripts\python.exe -m pytest -q phase3`
- Frontend: `cd frontend; npm run check`; browser tests `npm run e2e`
- Everything: `scripts\gate.ps1` (ports 3000 and 8000 free)

## Model-switch log
| Time | Task | Old model | New model | Reason |
|---|---|---|---|---|
| 2026-12-28 15:15 | whole run | earlier agents A/B/C | Claude Opus 5.6 | new session |
