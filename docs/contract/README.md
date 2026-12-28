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

This covers framework errors too (missing parameters, unknown routes, wrong method). Rejected input is never echoed back.

## Endpoints

| Method | Path | Params | Success | Error codes / notes |
|---|---|---|---:|---|
| GET | `/health` | none | 200 `{status}` | - |
| POST | `/api/datasets` | multipart form field `file` (`.csv`, `.db`, `.sqlite`, `.sqlite3`) | 201 dataset metadata (`id,display_name,kind,size_bytes,status`) | 415 `unsupported_media_type`; 413 `file_too_large` (default limit `MAX_UPLOAD_MB=50`, i.e. 50 MB); 422 `invalid_content`/`validation_error`/`parse_error`; 500 `upload_failed`/`internal_error` (app errors use standard shape). See `error_examples.json`. |
| GET | `/api/datasets` | none | 200 `{datasets:[...]}`, newest first, deleted ones excluded | - |
| GET | `/api/datasets/{dataset_id}` | path `dataset_id` (UUID expected) | 200 `{metadata, schema, profile_summary?}` | 422 `validation_error` malformed id; 404 `not_found` unknown/deleted/missing-storage. |
| DELETE | `/api/datasets/{dataset_id}` | path `dataset_id` | 204 empty | 422 malformed id; 404 unknown or already deleted. |
| GET | `/api/datasets/{dataset_id}/profile` | path `dataset_id` | 200 `DatasetProfile` JSON | 422 malformed id; 404 unknown; 500 `profile_error` on profiling failure (message sanitized). |
| POST | `/api/datasets/{dataset_id}/profile/refresh` | path `dataset_id` | 200 `DatasetProfile` JSON | 422 malformed id; 404 unknown; 500 `profile_error`. |
| GET | `/api/datasets/{dataset_id}/preview` | path `dataset_id`; query `table` (required), `limit` (default 50, capped at 200), `offset` (default 0, capped at 10000) | 200 `{table, columns, rows, row_count, limit, offset}`; `row_count` is the rows in this page | 422 malformed id, missing or unknown table, bad limit/offset; 404 unknown dataset. Computes the profile first if there is none, so PII is always masked. |
| POST | `/api/llm/ping` | none | 200 `{ok,model,latency_ms}` | 401 `llm_auth_error`; 502 `llm_error`. |

## Real captured examples

- `sample_upload.json` - real upload response.
- `sample_dataset_detail.json` - real dataset detail (includes `profile_summary` when cached profile exists).
- `sample_profile.json` - real profile for `data/samples/orders.csv`.
- `sample_preview.json` - real preview (PII columns masked).
- `error_examples.json` - real error bodies for 422 malformed id, 404 unknown id, 415 bad extension, 422 empty CSV. Includes 413 example note.

## Things to know

1. **Join columns by position, not name.** Detail and preview use cleaned-up column names; the profile uses the names stored in the file. They differ when a header is blank, repeated or has symbols. The order always matches.
2. **The 413 example** was captured with `MAX_UPLOAD_MB=1`. The default limit is 50 MB.
3. **Upload returns the metadata object directly.** Detail nests it under `metadata`.
4. **A 500 has no CORS header**, so a browser reports it as a network failure.

## Safety notes

- No secrets, `.env`, tokens, or raw PII values are included in contract captures.
- PII columns are masked in previews (`[pii:<type>]`). Columns the profile did not cover show `[pii:unchecked]`.
