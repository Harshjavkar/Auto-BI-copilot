# Phases

- [x] Phase 1 - Upload + LLM core: dataset upload/registry (CSV/SQLite), schema inspection, safe storage, Nemotron OpenAI-compatible client, health/LLM endpoints, tests.
- [x] Phase 2A - Data profiling + quality engine: deterministic cached profile, quality score/issues, PII-safe outputs, preview endpoints, guardrails.
- [x] Phase 2B - Next.js frontend: upload, dataset list, quality sidebar, Schema and Preview tabs, loading/empty/error states.
- [ ] Phase 2 exit: `scripts/gate.ps1` covers G1-G17. NOT DONE: live Nemotron ping (needs `NVIDIA_API_KEY` in `backend/.env`).
- [ ] Phase 3 - NL-to-SQL + charts (pending)
