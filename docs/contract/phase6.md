# API contract: Phase 6 (reports)

One report per dataset. It holds only what the user pins.

| Method | Path | Body | Success |
|---|---|---|---|
| GET | `/api/datasets/{id}/report` | none | 200 `Report` (empty when nothing is pinned) |
| PATCH | `/api/datasets/{id}/report` | `{"title": str}` (1 to 200 chars) | 200 `Report` |
| POST | `/api/datasets/{id}/report/items` | `{"kind": "answer" \| "chart", "message_id": uuid}` or `{"kind": "insight", "insight_id": str}` | 201 `ReportItem` |
| PATCH | `/api/report/items/{item_id}` | `{"note": str}` (at most 2000 chars) | 200 `ReportItem` |
| POST | `/api/report/items/{item_id}/move` | `{"direction": "up" \| "down"}` | 200 `Report` (no change at either end) |
| DELETE | `/api/report/items/{item_id}` | none | 204 |
| GET | `/api/datasets/{id}/report/export.md` | none | 200 `text/markdown` attachment |
| GET | `/api/datasets/{id}/report/export.pdf` | none | 200 `application/pdf` attachment |

Errors: 422 `validation_error`, 404 `not_found`, 409 `report_full` (at most 50 items), 422 `report_empty`
(export with nothing pinned), 422 `cannot_pin` (a failed question, or `chart` for an answer without one),
503 `pdf_unavailable` (Chromium is not installed or failed). Pinning an answer can also return the query errors of `phase3.md`.

```json
{"dataset_id": "uuid", "title": "Report on orders.csv", "items": [
  {"id": "uuid", "kind": "answer", "title": "Orders per region?", "text": "Counts orders.",
   "note": "", "sql": "SELECT ...", "source": "Query written by <model>", "caveats": [],
   "chart_spec": {"type": "bar", "x": "region", "y": "n"},
   "columns": [{"name": "region", "type": "VARCHAR"}], "rows": [["North", 12]],
   "row_count": 4, "truncated": false, "created_at": "2026-12-28T10:00:00Z"}]}
```

- **The snapshot is made by the server, not the browser.** Chat history keeps no rows, so pinning an answer
  runs its stored SQL again through the guard, the read-only executor and PII masking, and stores the masked
  rows. The uploaded file never changes, so the result is the same. Insights are looked up by id and stored with
  their template text.
- All result rows are stored (at most `CHAT_MAX_ROWS`), so charts are complete. Exports print the first 50 rows of a
  table and say so. `truncated` means the chat row cap cut the result.
- Titles, notes and questions are typed by people: detected emails, card, phone and ID numbers in them are
  masked in the report and both exports (G42).
- Exports hold only pinned items (G41). Every name, value, note and question is escaped (G43). Chromium renders
  the PDF from one HTML string with JavaScript off and every request blocked (G44). Charts are SVG drawn by the backend.
- Deleting a dataset deletes its report.
