# Agent B resume (Phase 3: Nemotron client + chat)

Worktree `C:\Users\HARSH\Desktop\autobi-p3-b`, branch `phase-3-b`. Contract: `docs/contract/phase3.md`.

## Status
- M1 (client hardening, failover, cooldown, ping): DONE, commit: see `git log --oneline` ("feat(phase-3-b): M1 ...")
- M2 (question -> validated SQL loop): NEXT
- M3 (SSE chat endpoint, sessions, history, rate limit): NOT STARTED

## Design notes (for a replacement)
- `app/services/llm.py`: `NvidiaLLMClient(settings, http_client=, cooldowns=, environ=)`. Providers = primary
  (skipped if `NVIDIA_API_KEY` empty) + `LLM_FALLBACKS`. `complete_observed(..., on_model=cb)` awaits
  `cb(model)` before each provider call (chat uses it for `generating` events and the call budget).
  Process-wide `COOLDOWNS` registry. SDK retries only (`LLM_SDK_MAX_RETRIES`, default 1). No time.sleep.
- Errors in `app/core/errors.py`: `ModelUnavailable`, `LLMTruncated`, `LLMContentFiltered`,
  `LLMProviderFailure` subclasses (internal, trigger failover), `RateLimited`, `QuestionTimeout`.
- Tests: `tests/test_llm_failover.py` (httpx2.MockTransport), `tests/test_llm.py`.

## Commands
- Single tests: `cd backend; .venv\Scripts\python.exe -m pytest tests/test_llm.py tests/test_llm_failover.py -q -m "not live"`
- Full: `scripts\check.ps1` (must end ALL CHECKS PASSED)
- Live (manual, needs key): `cd backend; .venv\Scripts\python.exe -m pytest -m live -s tests/test_llm.py`
