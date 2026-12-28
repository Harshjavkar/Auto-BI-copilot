# API Contract (Phase 3: chat, sessions, history)

Design contract written before the code (Stage 0). The JSON below is the target shape,
not a capture. Stage 2 replaces it with captures from the running backend.
Everything in `README.md` (Phase 2) still holds: error body `{"error":{"code","message"}}`,
422 for a malformed id, 404 for an unknown one.

## Endpoints

| Method | Path | Body / params | Success | Errors |
|---|---|---|---|---|
| POST | `/api/datasets/{dataset_id}/chat/sessions` | `{"privacy_mode"?: "schema_only" \| "schema_plus_samples", "sample_rows"?: int}` | 201 `Session` | 422 malformed id or bad body (`sample_rows` > `SAMPLE_ROWS_MAX`); 404 unknown dataset |
| GET | `/api/datasets/{dataset_id}/chat/sessions` | none | 200 `{"sessions":[Session]}` newest first | 422, 404 |
| GET | `/api/chat/sessions/{session_id}` | none | 200 `{"session":Session,"messages":[Message]}` oldest first | 422 malformed, 404 unknown |
| DELETE | `/api/chat/sessions/{session_id}` | none | 204 | 422, 404 |
| POST | `/api/chat/sessions/{session_id}/messages` | `{"question": str}` (1 to `CHAT_QUESTION_MAX_CHARS`=1000 chars) | 200 `text/event-stream` (below) | before the stream: 422 bad body / malformed id, 404 unknown session or its dataset deleted, 429 `rate_limited` |
| POST | `/api/llm/ping` | none (no user prompt accepted) | 200 `{"ok":true,"model":str,"latency_ms":float}` | 401 `llm_auth_error`, 503 `model_unavailable` |

A session is bound to one dataset for life (G28). `session_id` and `message_id` are UUID4.

`Session`:
```json
{"id": "3f1c...-uuid", "dataset_id": "9a2e...-uuid", "privacy_mode": "schema_only",
 "sample_rows": 0, "created_at": "2026-12-28T10:00:00Z"}
```
`privacy_mode` defaults to `PRIVACY_MODE` (`schema_only`). `sample_rows` is 0 for
`schema_only`, else 1..`SAMPLE_ROWS_MAX` (default 5, cap 10). Sample rows are PII-masked
before any prompt. Prompts leave the machine when the provider is hosted.

`Message` (history; built only from stored questions and SQL, G28):
```json
{"id": "uuid", "question": "Total revenue by category", "sql": "SELECT ... LIMIT 1000",
 "explanation": "Sums quantity * unit_price per category.", "explanation_flagged": false,
 "chart_spec": {"type": "bar", "x": "category", "y": "revenue"},
 "status": "answered", "error": null, "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
 "created_at": "2026-12-28T10:00:05Z"}
```
`status` is `answered` or `failed`; for `failed`, `sql` may be null and `error` is `{code,message}`.
Stored history never contains result rows.

## SSE stream (`POST .../messages`)

`Content-Type: text/event-stream`. Each event is `event: <name>\ndata: <one JSON line>\n\n`.
Order: one or more `status`, then exactly one of `answer` or `error`, then `done`.
Never sent: partial JSON, model text, unvalidated SQL, prompt text.

| Event | Data |
|---|---|
| `status` | `{"stage": "received" \| "generating" \| "validating" \| "retrying" \| "executing", "attempt": int, "model"?: str}`. `model` is present on `generating` and names the model being called (it changes on failover). |
| `answer` | `{"message_id", "sql", "explanation": str \| null, "explanation_flagged": bool, "chart_spec": obj \| null, "result": Result, "model": str, "attempts": int}`. `model` is the model whose output was used. |
| `error` | `{"code": str, "message": str}`. Codes below. |
| `done` | `{"message_id": str}` |

`Result`:
```json
{"columns": [{"name": "category", "type": "VARCHAR"}, {"name": "revenue", "type": "DOUBLE"}],
 "rows": [["Books", 1234.5], ["Toys", 980.0]], "row_count": 2, "truncated": false,
 "elapsed_ms": 12.3, "masked_columns": []}
```
`truncated` is true only when the app's row cap (`CHAT_MAX_ROWS`) cut the result, not when the
query's own smaller LIMIT did. Masked PII cells appear as `"[pii:<hint>]"`; their output names are listed in `masked_columns` (G30).

`chart_spec` (validated; dropped to null if it names a column not in the result):
`{"type": "bar" | "line" | "scatter" | "histogram" | "pie" | "table", "x": str?, "y": str?, "series": str?}`;
the rules are in `phase4.md`.

### Example stream
```
event: status
data: {"stage":"received","attempt":0}

event: status
data: {"stage":"generating","attempt":1,"model":"nvidia/nemotron-3.5-super-vl-120b-a12b"}

event: status
data: {"stage":"validating","attempt":1}

event: status
data: {"stage":"executing","attempt":1}

event: answer
data: {"message_id":"...","sql":"SELECT category, SUM(quantity * unit_price) AS revenue FROM orders GROUP BY category LIMIT 1000","explanation":"Adds quantity times unit price for each category.","explanation_flagged":false,"chart_spec":{"type":"bar","x":"category","y":"revenue"},"result":{...},"model":"nvidia/nemotron-3.5-super-vl-120b-a12b","attempts":1}

event: done
data: {"message_id":"..."}
```

## Error codes (JSON body, or SSE `error` data)

| Code | HTTP (when not streaming) | Meaning |
|---|---|---|
| `validation_error` | 422 | Bad body, malformed id, question empty/too long |
| `not_found` | 404 | Unknown dataset/session |
| `rate_limited` | 429 | Per-session limit (`CHAT_RATE_LIMIT_PER_MINUTE`, default 10) hit; checked before any model call |
| `model_unavailable` | 503 | Every configured model failed (quota, 5xx, timeouts, cooldown). Upload, profile, preview keep working. Message: "No language model is available right now. Try again later." |
| `llm_auth_error` | 401 | A provider rejected its key (401/403). Never silently failed over. |
| `llm_output_error` | 502 | No valid `{sql, explanation, chart_spec}` after 3 validation attempts |
| `llm_truncated` | 502 | Model output cut off (`finish_reason=length`) and retries exhausted |
| `llm_content_filtered` | 502 | Provider filtered the output |
| `sql_rejected` | 422 | Guard refused the SQL on the last attempt |
| `query_timeout` | 408 | Query exceeded `QUERY_TIMEOUT_SECONDS` |
| `query_error` | 422 | Database failed the query on the last attempt |
| `question_timeout` | 504 | Whole question exceeded `CHAT_TOTAL_TIMEOUT_SECONDS` (G25) |

Messages never contain prompt text, cell values, keys, or paths.

## Limits (settings, defaults)
`CHAT_MAX_ROWS=1000` (G21 limit), `QUERY_TIMEOUT_SECONDS=10`, `QUERY_MEMORY_LIMIT_MB=512`,
`CHAT_RATE_LIMIT_PER_MINUTE=10`, `CHAT_QUESTION_MAX_CHARS=1000`, `CHAT_TOTAL_TIMEOUT_SECONDS=120`,
`LLM_MAX_VALIDATION_ATTEMPTS=3`, `LLM_MAX_CALLS_PER_QUESTION=6`, `PRIVACY_MODE=schema_only`,
`SAMPLE_ROWS_MAX=10`, `LLM_COOLDOWN_SECONDS=60`, `LLM_FALLBACKS=[]`.

`LLM_FALLBACKS` is a JSON list of `{"name","base_url","model","api_key_env"}`. `api_key_env`
names an env var holding that provider's key (may be empty for local Ollama). Only these
entries and the primary are ever contacted (G31).

An entry may also set `"supports_thinking": true`; otherwise the thinking switch
(`chat_template_kwargs`) is not sent to it. The primary NVIDIA Nemotron model always gets
`{"enable_thinking": <LLM_THINKING>}`: "off" is sent explicitly, because these models reason
unless told not to.

## What the model receives and returns (observable at the provider)

Requests go to `{base_url}/chat/completions` (OpenAI-compatible). Message order: one
`system` message (stable instructions), then one `user` message with the dataset schema,
then prior turns of the same session (question and SQL only), then the question last.

- Untrusted dataset text (table and column names, masked sample cells) appears only between
  the lines `<<<DATASET_SCHEMA` and `DATASET_SCHEMA>>>`. The question appears only between
  `<<<QUESTION` and `QUESTION>>>`. Any `<<<` or `>>>` inside untrusted text or the question
  is escaped (rendered as `\<<<` / `\>>>`), so it cannot close a block (G23).
- Column names in the schema block are the cleaned names from dataset detail.
- `schema_only`: no cell values at all, and no top values or min/max for PII columns.
  `schema_plus_samples`: up to `sample_rows` rows per table, PII cells shown as `[pii:<hint>]`,
  and inline emails, card numbers and phone numbers in any cell scrubbed (G26).
- The model must return one JSON object:
  `{"sql": str, "explanation": str, "chart_spec": {...} | null}`. `<think>` blocks,
  `reasoning_content`, and markdown fences are tolerated and stripped. Anything else that
  fails validation counts as one validation attempt (G24, G25).
- The same messages go to a fallback as to the primary (G31).

## Python interfaces (A <-> B)

Defined in `backend/app/services/sql_types.py`, `sql_guard.py`, `sql_executor.py`.

```python
guard_sql(sql: str, *, dialect: Dialect, allowed_tables: Collection[str], max_rows: int) -> GuardedQuery
    # raises SqlRejected(reason, message)
execute_query(dataset_id: str, query: GuardedQuery, *, timeout_seconds: float,
              memory_limit_mb: int, settings=None) -> QueryResult
    # blocking; call via asyncio.to_thread; result already PII-masked (G30)
    # raises QueryTimeout, QueryError
```
- Dialect: CSV dataset -> `Dialect.DUCKDB`, SQLite -> `Dialect.SQLITE` (from dataset `kind`).
- `allowed_tables` = table names from `GET /api/datasets/{id}` `schema.tables[].name`.
- Columns are queried by their cleaned names (`schema.tables[].columns[].name`); the
  executor maps them onto the stored names.
- B feeds `SqlRejected.message` / `QueryError.message` back to the model on retry; A
  guarantees those messages hold no cell values. B strips quoted literals anyway.
