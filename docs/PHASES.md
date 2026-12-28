# Phases

Order of work, agreed 2026-12-28. Do the steps in order; if one is blocked, record why in
`docs/RESUME.md` and go on. A phase is done when its tests, `scripts\check.ps1` and
`npm run check` pass and it is committed. From phase 4 on, update the contract and add the
guardrails (G33 onward) before building.

- [x] Phase 1 - Upload + LLM core: dataset upload/registry (CSV/SQLite), schema inspection, safe storage, Nemotron OpenAI-compatible client, health/LLM endpoints, tests.
- [x] Phase 2 - Profiling, quality engine, Next.js frontend, `scripts/gate.ps1` for G1-G17. NOT DONE: live Nemotron ping (needs a real `NVIDIA_API_KEY` in `backend/.env`).
- [x] Step 0 - Save this plan in the repo.

## Phase 3 - Chat backend
- [x] 1. Review uncommitted work against the contract; pyright and format clean; `check.ps1` passes; commit.
- [x] 2. `verification/phase3`: fix failures by root cause. G18-G22, G26, G27, G30 must reach zero failures.
- [x] 3. `scripts\export_openapi.ps1`, then `npm run types`. Repeat whenever the API changes.

## Phase 4 - Chat UI and charts
- [x] 4. "Ask" tab: sessions, streaming, stop, plain-word progress, explanation, chart, table, View SQL, truncated/masked/flagged states, message for every error code, history with "Ask again", privacy notice, default `schema_only`.
- [x] 5. Plotly bar, line, scatter, histogram, pie. Backend rules override the model. Lazy load, table always available, names and values escaped (G17 inside charts), nulls / one row / many categories / long labels / phone width.
- [x] 6. Component tests and one Playwright test (upload, question, chart) on a fake model. Tests never call the real provider.

## Phase 5 - Auto-insights
- [x] 7. Fixed code computes trends, outliers (IQR, z-score), correlations, top contributors, missing-data patterns. Time and column limits. No PII columns.
- [x] 8. The model only words computed numbers; text with any other number is rejected; template text when no model.
- [x] 9. Insights tab: supporting data, "Add to report", caveats. Planted-data tests with precision and recall.

## Phase 6 - Reports
- [x] 10. Pin answers, charts, insights; notes; up/down reorder; masked snapshot per pin.
- [x] 11. Export PDF (Playwright Chromium) and Markdown: escaped, pinned items only, PII masked, no network or file access while rendering. Check text and pages of a real export.

## Phase 7 - Evaluation for the paper (needs a real key; never invent a result; fake-model runs are not results)
- [x] 12. 30 fixed questions over 2-3 datasets with checked gold SQL. No prompt tuning on them.
- [ ] 13. One command reruns all and saves raw results with date, model, settings: SQL execution accuracy, latency, retry rate, missing/duplicate detection P/R, insight accuracy, attacks blocked. PARTLY DONE: detection, insights and attacks measured; the model parts need a valid key.
- [ ] 14. Baseline, then one change at a time: thinking off, sample rows on, one attempt instead of three. NOT DONE: the key in `backend/.env` is rejected (401).
- [ ] 15. `docs/EVALUATION.md`, every number traced to a run. PARTLY DONE: written from run `20261228-135001`; no model numbers.

## Phase 8 - Hardening and delivery
- [x] 16. All new checks in `scripts\gate.ps1`; run the full gate.
- [x] 17. Prompt-injection tests, pip/npm audits, secrets scan of git history, large-file timing, keyboard and label checks.
- [ ] 18. Live check with a real key: `pytest -m live -s`, 5 questions on `data/samples/orders.csv`, 2 on SQLite, answers compared with own SQL. NOT DONE: the live ping returned 401 `llm_auth_error`.
- [x] 19. Full browser walk-through as a new user; fix what is broken.
- [x] 20. `scripts\start.ps1`, `README.md`; prove from a fresh clone.
- [x] 21. `docs/PAPER_MAPPING.md`.
- [x] 22. Update PHASES, GUARDRAILS, ARCHITECTURE, DECISIONS, RESUME.

## Optional, last
- [x] 23. Simple cleaning (CSV only, saved as a NEW dataset, counts shown first): trim, drop exact duplicates, unify case, number-like text to numbers. Rerun the gate.

## If time runs short
Cut in this order: cleaning, visual polish, ablations, scatter and pie, Markdown export, z-score.
Never cut the SQL guard, PII masking, result table, error states, gate or README. Do not cut basic
insights, PDF export or the baseline evaluation without telling the user.
Out of scope: login, deployment, dashboards, new file types, Python queries.
