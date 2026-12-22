# API Contract (Phase 2)

Source of truth for frontend/verification. Captured from the running backend on branch `phase-2-contract` (`scripts/make_sample_data.py` + real HTTP calls; see `docs/contract/*.json`).

## How to regenerate

```powershell
cd backend
.venv\Scripts\python.exe ..\scripts\make_sample_data.py
# start API: .venv\Scripts\python.exe -m uvicorn app.main:app --reload
# then capture responses (see git history / scripts) or use TestClient.
powershell -ExecutionPolicy Bypass -File ..\scripts\export_openapi.ps1
```

## Error body shape (standard)

All app errors use:

```json
{"error": {"code": "<string>", "message": "<string>"}}
```

FastAPI/Pydantic request-validation errors may also use the framework default shape (`{"detail": [...]}`) for non-domain validation (e.g. missing required query/form fields). Domain/guard errors raised by the app use the standard shape above.

## Endpoints

| Method | Path | Params | Success | Error codes / notes |
|---|---|---|---:|---|
| GET | `/health` | none | 200 `{status,version}` | - |
| POST | `/api/datasets` | multipart form field `file` (`.csv`, `.db`, `.sqlite`, `.sqlite3`) | 201 dataset metadata (`id,display_name,kind,size_bytes,status`) | 400 `invalid_extension`; 413 `file_too_large` (default limit `MAX_UPLOAD_MB=50`, i.e. 50 MB); 422 `invalid_filename`/`invalid_content`/`validation_error`/`parse_error`; 500 `upload_failed`/`internal_error` (app errors use standard shape). See `error_examples.json`. |
| GET | `/api/datasets` | none | 200 `{datasets:[...]}` | - |
| GET | `/api/datasets/{dataset_id}` | path `dataset_id` (UUID expected) | 200 `{metadata, schema, profile_summary?}` | 422 `validation_error` malformed id; 404 `not_found` unknown/deleted/missing-storage. |
| DELETE | `/api/datasets/{dataset_id}` | path `dataset_id` | 204 empty | **KNOWN ISSUE:** malformed id currently returns 404 (not 422) because delete path does not use `_validate_dataset_id`. Unknown valid UUID returns 404. |
| GET | `/api/datasets/{dataset_id}/profile` | path `dataset_id` | 200 `DatasetProfile` JSON | 422 malformed id; 404 unknown; 500 `profile_error` on profiling failure (message sanitized). |
| POST | `/api/datasets/{dataset_id}/profile/refresh` | path `dataset_id` | 200 `DatasetProfile` JSON | 422 malformed id; 404 unknown; 500 `profile_error`. |
| GET | `/api/datasets/{dataset_id}/preview` | path `dataset_id`; query `table` (required), `limit` (default 50, <=200), `offset` (default 0, <=100000) | 200 `{table, columns, rows, limit, offset, total_rows}` | 422 malformed id / missing table / invalid limit-offset shape; 404 unknown dataset/table. Invalid/unknown table uses 404 `not_found`. |
| POST | `/api/llm/ping` | none | 200 `{ok,provider,model,latency_ms}` | 500 `llm_not_configured` / llm errors. |

## Real captured examples

- `sample_upload.json` - real upload response.
- `sample_dataset_detail.json` - real dataset detail (includes `profile_summary` when cached profile exists).
- `sample_profile.json` - real profile for `data/samples/orders.csv`.
- `sample_preview.json` - real preview (PII columns masked when profile marks them).
- `error_examples.json` - real error bodies for 422 malformed id, 404 unknown id, 415 bad extension, 422 empty CSV. Includes 413 example note.

## Known issues (do not silently change contract)

1. **Malformed-id handling is inconsistent across routes.** `/profile`, `/profile/refresh`, `/preview`, and detail validate UUID and return 422 `validation_error`; **DELETE** currently returns 404 `not_found` for malformed IDs. Frontend/verifier should handle both until backend is aligned (owned by Agent A).
2. **413 example capture used a lowered limit.** The real 413 body/shape was captured via real HTTP with `MAX_UPLOAD_MB=1` for capture only. The configured/default upload limit is `MAX_UPLOAD_MB=50` (50 MB) in `backend/app/core/config.py` and `backend/.env.example`; storage enforcement uses this setting (`file_too_large`).
3. **Preview `table` validation errors may surface as 404/422 depending on case.** Missing `table` is FastAPI request validation (422, framework shape). Unknown table is 404 `not_found` with standard app error shape.
4. **Upload response is the dataset metadata object (not wrapped).** Detail response wraps metadata under `metadata` and adds `schema`/`profile_summary`.

## Safety notes

- No secrets, `.env`, tokens, or raw PII values are included in contract captures.
- PII columns are masked in preview responses (`[pii:...]`) when profile indicates PII.
